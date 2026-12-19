#!/usr/bin/env python3
"""golden_run.py - zero-dependency snapshot (golden-file) test runner for command-line tools.

Answers "does this CLI still produce exactly what we signed off?": each case runs a command with a
fixed cwd / env / stdin, normalizes the volatile parts of its output (timestamps, absolute paths,
UUIDs, hex hashes), and compares stdout, stderr, the exit code and any files it writes against
blessed copies under golden/<case>/. A mismatch prints a unified diff and fails the run.

The `drift` subcommand answers the sibling question "are the copies of this shared helper still
identical?": named groups of files that are meant to be byte-identical copies (line endings
normalized) are hashed and compared, so a helper copied into several modules cannot quietly fork.

Usage:
    python golden_run.py run   [--config golden.json] [--filter SUBSTR] [--bless] [--junit out.xml]
    python golden_run.py drift [--config golden.json] [--group NAME] [--apply]
    python golden_run.py list  [--config golden.json]

Inputs:
    --config   golden.json (see golden-run.example.json). Paths in it are relative to its folder.
               cases[]: name, cmd (argv list; "{python}" -> this interpreter, "{root}" -> config dir),
                        cwd, env (overlay), env_clear (start from a minimal env), stdin, timeout,
                        expect_exit (default 0), compare (["stdout","stderr"]), files ([paths the
                        command writes, relative to cwd]), normalize (per-case override)
               normalize: {timestamps, paths, uuids, hex, hex_min_len, replace: [[regex, repl]]}
               drift.groups[]: {name, files: [path, ...], canonical: path (default: first)}
    --filter   run only cases whose name contains SUBSTR (repeatable)
    --bless    write the current (normalized) output as the new golden copy
    --junit    write a JUnit XML report
    --apply    (drift) copy the canonical file over every drifted copy

Outputs:
    One line per case: PASS / FAIL / BLESSED / ERROR, with a unified diff under each FAIL.
    golden/<case>/stdout.txt, stderr.txt, exit_code.txt, files/<path>  (written by --bless)

Exit codes: 0 all pass (or blessed / no drift), 1 any mismatch or drift, 2 bad config.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

DEFAULT_NORMALIZE = {"timestamps": True, "paths": True, "uuids": True, "hex": True, "hex_min_len": 12}
TS_PATTERNS = [
    re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"),
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    re.compile(r"\b\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\b"),
    re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s)\b(?= |$|\)|,)"),  # durations: "took 1.23s"
]
UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
MINIMAL_ENV_KEYS = ("PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE")


class ConfigError(Exception):
    pass


# ----------------------------------------------------------------------------- config

def load_config(path: Path) -> dict:
    if not path.is_file():
        raise ConfigError(f"config not found: {path}")
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ConfigError(f"{path}: invalid JSON ({e})")
    if not isinstance(cfg, dict):
        raise ConfigError(f"{path}: top level must be an object")
    names = set()
    for i, case in enumerate(cfg.get("cases", [])):
        if not isinstance(case, dict) or not case.get("name"):
            raise ConfigError(f"cases[{i}]: needs a name")
        if not re.fullmatch(r"[A-Za-z0-9._-]+", case["name"]):
            raise ConfigError(f"cases[{i}]: name {case['name']!r} must be [A-Za-z0-9._-]+ (it is a folder name)")
        if case["name"] in names:
            raise ConfigError(f"duplicate case name {case['name']!r}")
        names.add(case["name"])
        cmd = case.get("cmd")
        if not isinstance(cmd, list) or not cmd or not all(isinstance(a, str) for a in cmd):
            raise ConfigError(f"case {case['name']}: cmd must be a non-empty list of strings (argv, no shell)")
        for key in ("compare", "files"):
            if key in case and not isinstance(case[key], list):
                raise ConfigError(f"case {case['name']}: {key} must be a list")
        bad = set(case.get("compare", [])) - {"stdout", "stderr", "exit_code"}
        if bad:
            raise ConfigError(f"case {case['name']}: unknown compare target(s) {sorted(bad)}")
    return cfg


def subst(arg: str, root: Path) -> str:
    return arg.replace("{python}", sys.executable).replace("{root}", str(root))


# ----------------------------------------------------------------------------- normalize

def make_normalizer(opts: dict, roots: list):
    """Return text -> text. Order matters: paths first (they may contain hex), then UUIDs, then hex."""
    o = dict(DEFAULT_NORMALIZE)
    o.update(opts or {})
    custom = []
    for pair in o.get("replace", []) or []:
        if not (isinstance(pair, list) and len(pair) == 2):
            raise ConfigError("normalize.replace entries must be [regex, replacement]")
        try:
            custom.append((re.compile(pair[0]), pair[1]))
        except re.error as e:
            raise ConfigError(f"normalize.replace {pair[0]!r}: {e}")
    path_subs = []
    if o.get("paths"):
        seen = set()
        for label, p in roots:
            if not p:
                continue
            for variant in {str(p), str(p).replace("\\", "/"), str(p).replace("/", "\\")}:
                if len(variant) > 3 and variant not in seen:
                    seen.add(variant)
                    path_subs.append((variant, label))
        path_subs.sort(key=lambda t: -len(t[0]))  # longest first, so a nested root wins
    hex_re = re.compile(r"\b(?=[0-9a-f]*[a-f])[0-9a-f]{%d,}\b" % int(o.get("hex_min_len", 12))) if o.get("hex") else None

    def norm(text: str) -> str:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        for variant, label in path_subs:
            if os.name == "nt":
                text = re.sub(re.escape(variant), lambda _m, lb=label: lb, text, flags=re.IGNORECASE)
            else:
                text = text.replace(variant, label)
        if o.get("paths"):
            text = re.sub(r"<(ROOT|CWD|TMP|HOME)>\\", r"<\1>/", text)
            # after a masked root, normalise the remaining separators on that token
            text = re.sub(r"(<(?:ROOT|CWD|TMP|HOME)>)((?:[\\/][\w.\- ]+)+)",
                          lambda m: m.group(1) + m.group(2).replace("\\", "/"), text)
        if o.get("uuids"):
            text = UUID_RE.sub("<UUID>", text)
        if hex_re is not None:
            text = hex_re.sub("<HEX>", text)
        if o.get("timestamps"):
            for pat in TS_PATTERNS:
                text = pat.sub("<TS>", text)
        for pat, repl in custom:
            text = pat.sub(repl, text)
        return text
    return norm


# ----------------------------------------------------------------------------- run

def build_env(case: dict, root: Path) -> dict:
    if case.get("env_clear"):
        env = {k: os.environ[k] for k in MINIMAL_ENV_KEYS if k in os.environ}
    else:
        env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    for k, v in (case.get("env") or {}).items():
        if v is None:
            env.pop(k, None)
        else:
            env[str(k)] = subst(str(v), root)
    return env


def run_case(case: dict, root: Path) -> dict:
    cwd = (root / case.get("cwd", ".")).resolve()
    if not cwd.is_dir():
        return {"error": f"cwd does not exist: {cwd}"}
    argv = [subst(a, root) for a in case["cmd"]]
    exe = shutil.which(argv[0], path=build_env(case, root).get("PATH")) or argv[0]
    argv[0] = exe
    for rel in case.get("files", []):  # stale outputs from a previous run must not pass for new ones
        target = cwd / rel
        if target.is_file():
            target.unlink()
    started = time.time()
    try:
        proc = subprocess.run(argv, cwd=str(cwd), env=build_env(case, root),
                              input=(case.get("stdin") or "").encode("utf-8"),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=float(case.get("timeout", 60)))
    except FileNotFoundError:
        return {"error": f"command not found: {case['cmd'][0]}"}
    except subprocess.TimeoutExpired:
        return {"error": f"timed out after {case.get('timeout', 60)}s"}
    files = {}
    for rel in case.get("files", []):
        target = cwd / rel
        files[rel] = target.read_bytes().decode("utf-8", errors="replace") if target.is_file() else None
    return {"exit_code": proc.returncode, "stdout": proc.stdout.decode("utf-8", errors="replace"),
            "stderr": proc.stderr.decode("utf-8", errors="replace"), "files": files,
            "cwd": cwd, "seconds": round(time.time() - started, 3)}


def golden_paths(gdir: Path, case: dict) -> dict:
    base = gdir / case["name"]
    out = {"stdout": base / "stdout.txt", "stderr": base / "stderr.txt", "exit_code": base / "exit_code.txt"}
    for rel in case.get("files", []):
        out["file:" + rel] = base / "files" / rel
    return out


def actual_texts(case: dict, result: dict, norm) -> dict:
    compare = case.get("compare", ["stdout"])
    out = {}
    for key in ("stdout", "stderr"):
        if key in compare:
            out[key] = norm(result[key])
    out["exit_code"] = f"{result['exit_code']}\n"
    for rel, content in result["files"].items():
        out["file:" + rel] = "<MISSING FILE>\n" if content is None else norm(content)
    return out


def diff_text(expected: str, actual: str, label: str) -> str:
    return "".join(difflib.unified_diff(expected.splitlines(True), actual.splitlines(True),
                                        fromfile=f"golden/{label}", tofile=f"actual/{label}"))


def evaluate(case: dict, root: Path, gdir: Path, cfg_norm: dict, bless: bool) -> dict:
    result = run_case(case, root)
    if "error" in result:
        return {"name": case["name"], "status": "ERROR", "detail": result["error"], "seconds": 0}
    norm_opts = dict(cfg_norm or {})
    norm_opts.update(case.get("normalize") or {})
    roots = [("<CWD>", result["cwd"]), ("<ROOT>", root.resolve()), ("<TMP>", Path(tempfile.gettempdir()).resolve()),
             ("<HOME>", Path.home())]
    norm = make_normalizer(norm_opts, roots)
    actual = actual_texts(case, result, norm)
    paths = golden_paths(gdir, case)
    problems = []
    expect_exit = case.get("expect_exit", 0)
    if expect_exit is not None and result["exit_code"] != int(expect_exit):
        problems.append(f"exit code {result['exit_code']}, expected {expect_exit}")
    if bless:
        for key, text in actual.items():
            p = paths[key]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(text.encode("utf-8"))
        status = "FAIL" if problems else "BLESSED"
        return {"name": case["name"], "status": status, "detail": "; ".join(problems), "seconds": result["seconds"]}
    diffs = []
    for key, text in actual.items():
        if key == "exit_code" and "exit_code" not in case.get("compare", []):
            continue
        p = paths[key]
        if not p.is_file():
            problems.append(f"no golden for {key} (run with --bless)")
            continue
        expected = p.read_bytes().decode("utf-8").replace("\r\n", "\n")
        if expected != text:
            problems.append(f"{key} differs")
            diffs.append(diff_text(expected, text, f"{case['name']}/{key.replace('file:', 'files/')}"))
    return {"name": case["name"], "status": "FAIL" if problems else "PASS",
            "detail": "; ".join(problems), "diff": "\n".join(diffs), "seconds": result["seconds"]}


# ----------------------------------------------------------------------------- junit (copied helper)

def write_junit(path: Path, suite: str, results: list) -> None:
    fails = sum(1 for r in results if r["status"] == "FAIL")
    errors = sum(1 for r in results if r["status"] == "ERROR")
    total = sum(float(r.get("seconds") or 0) for r in results)
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<testsuite name={quoteattr(suite)} tests="{len(results)}" failures="{fails}" '
             f'errors="{errors}" time="{total:.3f}">']
    for r in results:
        lines.append(f'  <testcase classname={quoteattr(suite)} name={quoteattr(r["name"])} '
                     f'time="{float(r.get("seconds") or 0):.3f}">')
        body = escape((r.get("detail") or "") + ("\n" + r["diff"] if r.get("diff") else ""))
        if r["status"] == "FAIL":
            lines.append(f'    <failure message={quoteattr(r.get("detail") or "")}>{body}</failure>')
        elif r["status"] == "ERROR":
            lines.append(f'    <error message={quoteattr(r.get("detail") or "")}>{body}</error>')
        lines.append("  </testcase>")
    lines.append("</testsuite>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ----------------------------------------------------------------------------- drift

def norm_bytes(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def check_drift(cfg: dict, root: Path, only: list, apply: bool) -> int:
    groups = (cfg.get("drift") or {}).get("groups", [])
    if not groups:
        raise ConfigError("no drift.groups in config")
    drifted = 0
    for g in groups:
        if not isinstance(g, dict) or not g.get("name") or not isinstance(g.get("files"), list) or len(g["files"]) < 2:
            raise ConfigError("each drift group needs a name and at least two files")
        if only and g["name"] not in only:
            continue
        canonical_rel = g.get("canonical", g["files"][0])
        canon = root / canonical_rel
        if not canon.is_file():
            print(f"MISSING  {g['name']}  canonical {canonical_rel}")
            drifted += 1
            continue
        canon_bytes = norm_bytes(canon.read_bytes())
        canon_hash = hashlib.sha256(canon_bytes).hexdigest()
        bad = []
        for rel in g["files"]:
            if rel == canonical_rel:
                continue
            p = root / rel
            if not p.is_file():
                bad.append((rel, "missing"))
                continue
            h = hashlib.sha256(norm_bytes(p.read_bytes())).hexdigest()
            if h != canon_hash:
                bad.append((rel, h[:12]))
        if not bad:
            print(f"OK       {g['name']}  {len(g['files'])} copies  {canon_hash[:12]}")
            continue
        drifted += 1
        print(f"DRIFT    {g['name']}  canonical {canonical_rel} {canon_hash[:12]}")
        for rel, h in bad:
            print(f"           {rel}  {h}")
            p = root / rel
            if p.is_file():
                other = norm_bytes(p.read_bytes()).decode("utf-8", errors="replace")
                d = diff_text(canon_bytes.decode("utf-8", errors="replace"), other, rel)
                print("\n".join("           " + ln for ln in d.splitlines()[:40]))
            if apply:
                p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(canon, p)
                print(f"           -> copied canonical over {rel}")
    if drifted and apply:
        print(f"drift: {drifted} group(s) repaired from canonical")
        return 0
    if drifted:
        print(f"drift: {drifted} group(s) drifted (preview; --apply copies the canonical file over the copies)")
        return 1
    return 0


# ----------------------------------------------------------------------------- main

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Snapshot test runner for CLIs, plus helper-copy drift check.")
    sub = ap.add_subparsers(dest="command")
    for name in ("run", "drift", "list"):
        p = sub.add_parser(name)
        p.add_argument("--config", default="golden.json")
        if name == "run":
            p.add_argument("--filter", action="append", default=[])
            p.add_argument("--bless", action="store_true")
            p.add_argument("--junit")
        if name == "drift":
            p.add_argument("--group", action="append", default=[])
            p.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    if not args.command:
        ap.print_help()
        return 2
    cfg_path = Path(args.config).resolve()
    try:
        cfg = load_config(cfg_path)
        root = cfg_path.parent
        if args.command == "drift":
            return check_drift(cfg, root, args.group, args.apply)
        cases = cfg.get("cases", [])
        if args.command == "list":
            for c in cases:
                print(f"{c['name']:<28} {' '.join(c['cmd'])}")
            return 0
        if args.filter:
            cases = [c for c in cases if any(f in c["name"] for f in args.filter)]
        if not cases:
            raise ConfigError("no cases to run (check --filter)")
        gdir = root / cfg.get("golden_dir", "golden")
        results = []
        for case in cases:
            r = evaluate(case, root, gdir, cfg.get("normalize"), args.bless)
            results.append(r)
            line = f"{r['status']:<8} {r['name']}"
            if r.get("detail"):
                line += f"  ({r['detail']})"
            print(line)
            if r.get("diff"):
                print(r["diff"])
        if args.junit:
            write_junit(Path(args.junit), "golden-run", results)
        bad = [r for r in results if r["status"] in ("FAIL", "ERROR")]
        print(f"golden-run: {len(results) - len(bad)}/{len(results)} ok")
        return 1 if bad else 0
    except ConfigError as e:
        print(f"golden-run: config error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
