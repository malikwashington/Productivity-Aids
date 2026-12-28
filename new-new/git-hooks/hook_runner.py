#!/usr/bin/env python3
"""hook_runner.py - native git hooks (core.hooksPath), no pre-commit framework, no downloads.

Answers "is what I am about to commit or push safe and well-formed?" from the STAGED content, the
bytes git will actually record (`git show :path`), not the working tree. Checks: secrets, conflict
markers, large / binary files, CRLF / BOM policy, trailing whitespace (added lines), JSON validity,
forbidden paths (.env, *.pem, id_rsa ...), conventional-commit messages and branch names.
The same checks run in CI with --all-files, so a bypassed hook (--no-verify) is still caught.

Secrets: the secrets-scan module (found by registry name, or "secrets_scan_path" in config, which
wins) owns the patterns; its scan_text() is used. A scanner that cannot be loaded is exit 2, never a
silent pass. Known false positives are listed by (path, kind) in .githooks/secrets-baseline.json.
Commit subjects are parsed with release-version's HEADER; this file keeps the policy (types, length, scope).

Usage:
    python hook_runner.py pre-commit  [--config FILE]           (called by hooks/pre-commit)
    python hook_runner.py commit-msg  <msg-file> [--config FILE] (called by hooks/commit-msg)
    python hook_runner.py pre-push    [--config FILE]           (stdin: git pre-push ref lines)
    python hook_runner.py --all-files [--config FILE] [--branch NAME] [--range BASE..HEAD]   (CI)

Inputs:
    --config   git-hooks.json (see git-hooks.example.json). Default: $GIT_HOOKS_CONFIG, else
               <repo>/.githooks.json, else git-hooks.json beside this file, else built-in defaults.
    --branch   (all-files) branch name to check; default the current branch (skipped if detached)
    --range    (all-files) also check every commit message in BASE..HEAD

Outputs:
    One line per finding:  path:line  check-id  message   (secret values are never printed)

Exit codes: 0 clean, 1 findings (the commit/push is blocked), 2 bad config / not a git repo.
"""
from __future__ import annotations

import argparse
import fnmatch
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402

DEFAULTS = {
    "checks": {
        "secrets": True,
        "conflict_markers": True,
        "large_files": {"max_kb": 512},
        "binary": {"allow": ["*.png", "*.jpg", "*.jpeg", "*.gif", "*.ico", "*.pdf", "*.woff", "*.woff2"]},
        "line_endings": {"crlf": "deny", "bom": "deny", "exempt": ["*.bat", "*.cmd", "*.ps1", "*.sln"]},
        "trailing_whitespace": {"exempt": ["*.md", "*.diff", "*.patch"]},
        "json": {"exempt": ["*.jsonc", "**/tsconfig*.json", ".vscode/*.json"]},
        "forbidden_paths": [".env", ".env.*", "**/.env", "**/.env.*", "*.pem", "**/*.pem", "*.key", "**/*.key",
                            "*.pfx", "**/*.pfx", "*.p12", "**/*.p12", "id_rsa", "**/id_rsa", "id_ed25519",
                            "**/id_ed25519", "*.tfstate", "**/*.tfstate", "**/*.tfstate.*"],
        "forbidden_allow": [".env.example", "**/.env.example", ".env.sample", "**/.env.sample"],
    },
    "commit_msg": {
        "types": ["feat", "fix", "docs", "style", "refactor", "perf", "test", "build", "ci", "chore", "revert"],
        "max_subject": 72,
        "require_scope": False,
        "scope_pattern": r"[a-z0-9._/-]+",
        "allow_prefixes": ["Merge ", "Revert ", "fixup! ", "squash! ", "amend! "],
    },
    "branch": {
        "pattern": r"^(main|master|develop|release/[0-9][\w.-]*|(feat|fix|docs|chore|refactor|perf|test|ci|build|hotfix)/[a-z0-9][a-z0-9._-]*)$",
        "skip": ["HEAD"],
    },
    "secrets_scan_path": None,
}
BASELINE = ".githooks/secrets-baseline.json"

CONFLICT = re.compile(r"^(<{7}|={7}|>{7}|\|{7})(?: |$)")


class ConfigError(Exception):
    pass


# ----------------------------------------------------------------------------- git

def git(args, cwd=None, input_bytes=None, check=True) -> bytes:
    proc = subprocess.run(["git"] + list(args), cwd=cwd, input=input_bytes,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and proc.returncode != 0:
        raise ConfigError(f"git {' '.join(args)}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout


def repo_root() -> Path:
    return Path(git(["rev-parse", "--show-toplevel"]).decode().strip())


def staged_paths() -> list:
    out = git(["diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"])
    return [p for p in out.decode("utf-8", errors="replace").split("\0") if p]


def staged_blobs(paths: list) -> dict:
    """{path: staged bytes} in ONE git call (git cat-file --batch over ":<path>" index entries)."""
    if not paths:
        return {}
    out = git(["cat-file", "--batch"], input_bytes="".join(f":{p}\n" for p in paths).encode("utf-8"))
    blobs, pos = {}, 0
    for p in paths:
        nl = out.index(b"\n", pos)
        header = out[pos:nl].split()
        if len(header) == 2 and header[1] == b"missing":
            pos = nl + 1
            continue
        size = int(header[2])
        blobs[p] = out[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
    return blobs


def staged_added_lines() -> dict:
    """{path: [(line_number, text)]} for lines the staged diff adds, from ONE git diff call."""
    out = git(["-c", "core.quotePath=false", "diff", "--cached", "-U0", "--no-color", "--no-ext-diff",
               "--diff-filter=ACMR"]).decode("utf-8", errors="replace")
    result, current, line_no = {}, None, 0
    for line in out.splitlines():
        if line.startswith("+++ "):
            target = line[4:]
            current = target[2:] if target.startswith("b/") else None
            if current is not None:
                result.setdefault(current, [])
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            line_no = int(m.group(1)) if m else 0
        elif line.startswith("+") and current is not None:
            result[current].append((line_no, line[1:]))
            line_no += 1
    return result


# ----------------------------------------------------------------------------- config

def deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = deep_merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def load_config(explicit, root) -> dict:
    candidates = [explicit, os.environ.get("GIT_HOOKS_CONFIG")]
    if root is not None:
        candidates.append(str(root / ".githooks.json"))
    candidates.append(str(HERE / "git-hooks.json"))
    for c in candidates:
        if not c:
            continue
        p = Path(c)
        if p.is_file():
            try:
                user = json.loads(p.read_text(encoding="utf-8"))
            except ValueError as e:
                raise ConfigError(f"{p}: invalid JSON ({e})")
            cfg = deep_merge(DEFAULTS, user)
            try:
                re.compile(cfg["branch"]["pattern"])
            except re.error as e:
                raise ConfigError(f"branch.pattern: {e}")
            return cfg
        if c == explicit:
            raise ConfigError(f"config not found: {c}")
    return DEFAULTS


def matches(path: str, patterns) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(path, p) or ("/" not in p and fnmatch.fnmatchcase(name, p)) for p in patterns or [])


def enabled(cfg: dict, key: str):
    v = cfg["checks"].get(key)
    return v not in (None, False)


# ----------------------------------------------------------------------------- secrets

_SCANNER = {}
_BASELINE = {}
_RELEASE = {}


def load_baseline(root: Path) -> set:
    """{(path, kind)} the repo has reviewed as false positives (BASELINE under the repo root)."""
    p = root / BASELINE
    if not p.is_file():
        return set()
    try:
        allow = json.loads(p.read_text(encoding="utf-8"))["allow"]
        return {(a["path"], a["kind"]) for a in allow if isinstance(a["path"], str) and isinstance(a["kind"], str)}
    except (ValueError, KeyError, TypeError) as e:
        raise ConfigError(f"{BASELINE} must be {{\"allow\": [{{\"path\", \"kind\", \"reason\"}}]}}: {e!r}")


def release_module():
    """release-version's release.py, loaded once through the registry (its HEADER parses subjects)."""
    if "mod" not in _RELEASE:
        try:
            path = resolve("release-version", "release", start=HERE)
            spec = importlib.util.spec_from_file_location("toolkit_release", str(path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except (LookupError, OSError, SyntaxError) as e:
            raise ConfigError(f"cannot load release-version: {e}")
        _RELEASE["mod"] = mod
    return _RELEASE["mod"]


def secrets_scanner(cfg: dict):
    """Return (label, fn(text, path) -> [(line, kind)]). ConfigError when no scanner can be loaded."""
    if "fn" in _SCANNER:
        return _SCANNER["fn"]
    try:
        if cfg.get("secrets_scan_path"):
            path = Path(cfg["secrets_scan_path"])
            if not path.is_absolute():
                path = (HERE / path).resolve()
            if not path.is_file():
                raise LookupError(f"secrets_scan_path {path} not found")
        else:
            path = resolve("secrets-scan", "secrets_scan", start=HERE)
        spec = importlib.util.spec_from_file_location("toolkit_secrets_scan", str(path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        scan_text = mod.scan_text
    except (LookupError, OSError, SyntaxError, AttributeError, ImportError) as e:
        raise ConfigError(f"secrets scanner unavailable, so the secrets check cannot run: {e}")

    def fn(text, label, _scan=scan_text, _self=path.resolve()):
        # the scanner's own source matches its own patterns, and a generated project carries a copy of it
        if Path(label).resolve() == _self:
            return []
        found = []
        for f in _scan(text, label):
            m = re.match(r".*:(\d+): secret \[(.*)\]$", f)
            found.append((int(m.group(1)), m.group(2)) if m else (0, "secret"))
        return found
    _SCANNER["fn"] = (f"secrets-scan ({path.name})", fn)
    return _SCANNER["fn"]


# ----------------------------------------------------------------------------- content checks

def check_content(path: str, data: bytes, cfg: dict, added=None) -> list:
    """Findings for one file. `added` = [(line, text)] limits whitespace checks to new lines."""
    c = cfg["checks"]
    f = []
    if matches(path, c.get("forbidden_paths")) and not matches(path, c.get("forbidden_allow")):
        f.append((path, 0, "forbidden-path", "this path must never be committed (secrets / state / keys)"))
    if enabled(cfg, "large_files"):
        max_kb = float(c["large_files"].get("max_kb", 512))
        if len(data) > max_kb * 1024 and not matches(path, c["large_files"].get("allow")):
            f.append((path, 0, "large-file", f"{len(data) // 1024} KB exceeds {max_kb:g} KB (use an artifact store)"))
    is_binary = b"\0" in data[:8000]
    if is_binary:
        if enabled(cfg, "binary") and not matches(path, c["binary"].get("allow")):
            f.append((path, 0, "binary-file", "binary file not on the binary allowlist"))
        return f
    text = data.decode("utf-8", errors="replace")
    le = c.get("line_endings") or {}
    if le and not matches(path, le.get("exempt")):
        if le.get("bom") == "deny" and data.startswith(b"\xef\xbb\xbf"):
            f.append((path, 1, "bom", "UTF-8 byte order mark"))
        if le.get("crlf") == "deny" and b"\r\n" in data:
            line = data[:data.index(b"\r\n")].count(b"\n") + 1
            f.append((path, line, "crlf", "CRLF line endings (policy: LF; see .gitattributes)"))
    if enabled(cfg, "conflict_markers"):
        for i, line in enumerate(text.splitlines(), 1):
            if CONFLICT.match(line):
                f.append((path, i, "conflict-marker", "unresolved merge conflict marker"))
                break
    tw = c.get("trailing_whitespace")
    if tw not in (None, False) and not matches(path, (tw or {}).get("exempt") if isinstance(tw, dict) else []):
        lines = added if added is not None else list(enumerate(text.splitlines(), 1))
        bad = [n for n, line in lines if line.rstrip("\r") != line.rstrip("\r").rstrip(" \t")]
        if bad:
            more = f" (+{len(bad) - 1} more)" if len(bad) > 1 else ""
            f.append((path, bad[0], "trailing-whitespace", f"trailing whitespace{more}"))
    js = c.get("json")
    if js not in (None, False) and path.lower().endswith(".json") and not matches(path, (js or {}).get("exempt") if isinstance(js, dict) else []):
        try:
            json.loads(text.lstrip("\ufeff"))
        except ValueError as e:
            f.append((path, getattr(e, "lineno", 0), "invalid-json", str(e).split(":")[0]))
    if enabled(cfg, "secrets"):
        _, scan = secrets_scanner(cfg)
        for line, kind in scan(text, path):
            if (path, kind) in _BASELINE.get("allow", ()):
                continue
            f.append((path, line, "secret", f"possible secret [{kind}] (value not shown)"))
    return f


# ----------------------------------------------------------------------------- message / branch

def check_commit_msg(text: str, cfg: dict, label="commit-msg") -> list:
    mc = cfg["commit_msg"]
    lines = [ln for ln in text.replace("\r\n", "\n").split("\n") if not ln.startswith("#")]
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return [(label, 1, "commit-msg", "empty commit message")]
    subject = lines[0].rstrip()
    if any(subject.startswith(p) for p in mc.get("allow_prefixes", [])):
        return []
    m = release_module().HEADER.match(subject)
    f = []
    scope = m.group("scope") if m else None
    ok = (bool(m) and m.group("type") in mc["types"] and (bool(scope) or not mc.get("require_scope"))
          and (scope is None or re.fullmatch(mc.get("scope_pattern", DEFAULTS["commit_msg"]["scope_pattern"]), scope) is not None))
    if not ok:
        f.append((label, 1, "commit-msg",
                  f"subject must be '<type>(<scope>)?: <summary>' with type in {', '.join(mc['types'])}"))
    if len(subject) > int(mc.get("max_subject", 72)):
        f.append((label, 1, "commit-msg", f"subject is {len(subject)} chars (max {mc.get('max_subject', 72)})"))
    if len(lines) > 1 and lines[1].strip():
        f.append((label, 2, "commit-msg", "leave a blank line between subject and body"))
    return f


def check_branch(name: str, cfg: dict) -> list:
    bc = cfg["branch"]
    if not name or name in bc.get("skip", []):
        return []
    if not re.match(bc["pattern"], name):
        return [(f"branch:{name}", 0, "branch-name", f"does not match {bc['pattern']}")]
    return []


# ----------------------------------------------------------------------------- modes

def mode_pre_commit(cfg: dict) -> list:
    paths = staged_paths()
    blobs = staged_blobs(paths)
    added = staged_added_lines()
    findings = []
    for path in paths:
        if path in blobs:  # a quoted/odd path the diff could not attribute falls back to whole-file checks
            findings += check_content(path, blobs[path], cfg, added.get(path))
    return findings


def mode_pre_push(cfg: dict, stdin_text: str) -> list:
    findings = []
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        local_ref, local_sha, _remote_ref, remote_sha = parts
        if set(local_sha) == {"0"}:  # deleting a remote branch
            continue
        if local_ref.startswith("refs/heads/"):
            findings += check_branch(local_ref[len("refs/heads/"):], cfg)
        rng = local_sha if set(remote_sha) == {"0"} else f"{remote_sha}..{local_sha}"
        args = ["log", "--format=%H%x00%B%x1e", rng] + ([] if set(remote_sha) != {"0"} else ["--not", "--remotes"])
        findings += messages_in(args)(cfg)
    return findings


def messages_in(log_args):
    def run(cfg):
        out = git(log_args, check=False).decode("utf-8", errors="replace")
        f = []
        for rec in out.split("\x1e"):
            rec = rec.strip("\n")
            if not rec:
                continue
            sha, _, body = rec.partition("\0")
            f += check_commit_msg(body, cfg, label=f"commit:{sha[:10]}")
        return f
    return run


def mode_all_files(cfg: dict, branch, rng) -> list:
    """Every tracked file, as recorded in the index (not the working tree, so core.autocrlf
    checkouts on Windows do not produce false CRLF findings)."""
    root = repo_root()
    paths = [p for p in git(["ls-files", "-z"], cwd=str(root)).decode("utf-8", errors="replace").split("\0") if p]
    blobs = staged_blobs(paths)
    findings = []
    for path in paths:
        if path in blobs:
            findings += check_content(path, blobs[path], cfg)
    if branch is None:
        branch = git(["rev-parse", "--abbrev-ref", "HEAD"], check=False).decode().strip()
    findings += check_branch(branch, cfg)
    if rng:
        findings += messages_in(["log", "--format=%H%x00%B%x1e", rng])(cfg)
    return findings


def report(findings: list, what: str) -> int:
    for path, line, check, msg in findings:
        loc = f"{path}:{line}" if line else path
        print(f"{loc}  {check}  {msg}")
    if findings:
        print(f"git-hooks: {what} blocked, {len(findings)} finding(s). Fix them; do not --no-verify.", file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description="Native git hook checks on staged content.")
    ap.add_argument("mode", nargs="?", choices=["pre-commit", "commit-msg", "pre-push"])
    ap.add_argument("msg_file", nargs="?")
    ap.add_argument("--config")
    ap.add_argument("--all-files", action="store_true")
    ap.add_argument("--branch")
    ap.add_argument("--range")
    args = ap.parse_args(argv)
    try:
        try:
            root = repo_root()
        except ConfigError:
            raise ConfigError("not inside a git repository")
        cfg = load_config(args.config, root)
        _SCANNER.clear()
        _BASELINE["allow"] = load_baseline(root)
        if args.all_files:
            return report(mode_all_files(cfg, args.branch, args.range), "check")
        if args.mode == "pre-commit":
            return report(mode_pre_commit(cfg), "commit")
        if args.mode == "commit-msg":
            if not args.msg_file:
                raise ConfigError("commit-msg needs the message file path")
            text = Path(args.msg_file).read_text(encoding="utf-8", errors="replace")
            return report(check_commit_msg(text, cfg), "commit")
        if args.mode == "pre-push":
            return report(mode_pre_push(cfg, sys.stdin.read()), "push")
        ap.print_help()
        return 2
    except ConfigError as e:
        print(f"git-hooks: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
