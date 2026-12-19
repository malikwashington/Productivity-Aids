#!/usr/bin/env python3
"""change_detect.py - map changed files to the modules that must be rebuilt and retested.

Answers "what does this change actually affect?" so a monorepo pipeline builds and tests only that,
and nothing that depends on it is skipped: changed files (git diff base...head, or an explicit list)
are matched to modules by glob, every module that depends on a changed module (transitively) is
added, and a change to a global trigger (the CI config, a lockfile) marks everything changed.

Usage:
    python change_detect.py --config change-detect.json --base origin/main [--head HEAD]
    python change_detect.py --config change-detect.json --files a/b.py c/d.sql [--format matrix]
    python change_detect.py --config change-detect.json --all --format matrix
    git diff --name-only A...B | python change_detect.py --config change-detect.json --files-from -

Inputs:
    --config      change-detect.json (see change-detect.example.json):
                  modules.<name>: {paths: [globs], depends_on: [module names], ...any extra fields}
                  global_triggers: [globs]  - a match marks every module changed
                  ignore: [globs]           - files that never trigger anything (docs, *.md)
    --base/--head git refs; uses the merge base (base...head), so commits on base are not counted
    --files / --files-from   explicit changed files (repo-relative, "/" separators); "-" = stdin
    --all         every module (nightly / release builds)
    --format      list (JSON list of names, default) | matrix ({"include": [{module, ...extra}]}) |
                  ado-matrix (Azure: {name: {module: name}}) | gitlab-child (child pipeline YAML) |
                  github-output (writes modules=, matrix=, any= to $GITHUB_OUTPUT, else stdout)
    --explain     print why each module was selected (stderr)

Globs: "*" stays in one path segment, "**" crosses segments, "**/" also matches zero segments.

Exit codes: 0 ok (including "nothing changed"), 2 bad config / unknown module / git failure.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path


class ConfigError(Exception):
    pass


def glob_to_re(pattern: str):
    i, out = 0, []
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def load_config(path: str) -> dict:
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config not found: {p}")
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ConfigError(f"{p}: invalid JSON ({e})")
    mods = cfg.get("modules")
    if not isinstance(mods, dict) or not mods:
        raise ConfigError("config needs a non-empty modules object")
    for name, m in mods.items():
        if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
            raise ConfigError(f"module name {name!r} must be [A-Za-z0-9._-]+ (it becomes a job name)")
        if not isinstance(m, dict) or not isinstance(m.get("paths"), list) or not m["paths"]:
            raise ConfigError(f"module {name!r} needs a non-empty paths list")
        for dep in m.get("depends_on", []):
            if dep not in mods:
                raise ConfigError(f"module {name!r} depends_on unknown module {dep!r}")
            if dep == name:
                raise ConfigError(f"module {name!r} depends on itself")
    cfg["_mod_re"] = {n: [glob_to_re(g) for g in m["paths"]] for n, m in mods.items()}
    cfg["_global_re"] = [(g, glob_to_re(g)) for g in cfg.get("global_triggers", [])]
    cfg["_ignore_re"] = [glob_to_re(g) for g in cfg.get("ignore", [])]
    return cfg


def git_changed(base: str, head: str) -> list:
    for ref in (base, head):
        if not re.fullmatch(r"[\w./@^~{}-]+", ref) or ref.startswith("-"):
            raise ConfigError(f"refusing suspicious git ref {ref!r}")
    proc = subprocess.run(["git", "diff", "--name-only", "-z", "--no-renames", f"{base}...{head}"],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise ConfigError(f"git diff failed: {proc.stderr.decode(errors='replace').strip()} "
                          "(shallow clone? fetch the base with enough depth)")
    return [p for p in proc.stdout.decode("utf-8", errors="replace").split("\0") if p]


def dependents_graph(cfg: dict) -> dict:
    rev = {n: set() for n in cfg["modules"]}
    for n, m in cfg["modules"].items():
        for d in m.get("depends_on", []):
            rev[d].add(n)
    return rev


def detect(cfg: dict, files: list, everything: bool = False) -> tuple:
    """Return (sorted module names, reasons {module: why}, unmatched files)."""
    mods = cfg["modules"]
    reasons, unmatched = {}, []
    if everything:
        return sorted(mods), {n: "--all" for n in mods}, []
    for raw in files:
        f = raw.replace("\\", "/")
        while f.startswith("./"):
            f = f[2:]
        if any(r.match(f) for r in cfg["_ignore_re"]):
            continue
        for g, r in cfg["_global_re"]:
            if r.match(f):
                return sorted(mods), {n: f"global trigger {g} ({f})" for n in mods}, []
        hit = False
        for n, regs in cfg["_mod_re"].items():
            if any(r.match(f) for r in regs):
                reasons.setdefault(n, f"changed {f}")
                hit = True
        if not hit:
            unmatched.append(f)
    rev = dependents_graph(cfg)
    queue = list(reasons)
    while queue:
        n = queue.pop(0)
        for dep in sorted(rev[n]):
            if dep not in reasons:
                reasons[dep] = f"depends on {n}"
                queue.append(dep)
    return sorted(reasons), reasons, unmatched


def extras(cfg: dict, name: str) -> dict:
    m = cfg["modules"][name]
    item = {"module": name}
    item.update({k: v for k, v in m.items() if k not in ("paths", "depends_on")})
    return item


def gitlab_child(cfg: dict, names: list) -> str:
    gl = cfg.get("gitlab", {})
    include = gl.get("job_template", "ci/gitlab/module-job.yml")
    extends = gl.get("extends", ".module-job")
    lines = ["# generated by change_detect.py - do not edit", "include:", f"  - local: {include}", ""]
    if not names:
        lines += ["nothing-changed:", "  script:", "    - echo \"no module changed\""]
    for n in names:
        lines += [f"{n}:", f"  extends: {extends}", "  variables:", f"    MODULE: \"{n}\""]
        for k, v in extras(cfg, n).items():
            if k != "module" and isinstance(v, (str, int, float)):
                var = re.sub(r"[^A-Z0-9_]", "_", "MODULE_" + k.upper())
                lines.append(f"    {var}: {json.dumps(str(v))}")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def render(cfg: dict, names: list, fmt: str) -> str:
    matrix = {"include": [extras(cfg, n) for n in names]}
    if fmt == "list":
        return json.dumps(names)
    if fmt == "matrix":
        return json.dumps(matrix)
    if fmt == "ado-matrix":
        return json.dumps({n: {k: str(v) for k, v in extras(cfg, n).items()} for n in names})
    if fmt == "gitlab-child":
        return gitlab_child(cfg, names)
    if fmt == "github-output":
        return "\n".join([f"modules={json.dumps(names)}", f"matrix={json.dumps(matrix)}",
                          f"any={'true' if names else 'false'}"])
    raise ConfigError(f"unknown format {fmt}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Map changed files to affected modules.")
    ap.add_argument("--config", default="change-detect.json")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--files", nargs="*")
    ap.add_argument("--files-from")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--format", default="list", choices=["list", "matrix", "ado-matrix", "gitlab-child", "github-output"])
    ap.add_argument("--explain", action="store_true")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
        sources = sum(x is not None and x is not False for x in (args.base, args.files, args.files_from, args.all or None))
        if sources != 1:
            raise ConfigError("give exactly one of --base, --files, --files-from, --all")
        files = []
        if args.base:
            files = git_changed(args.base, args.head)
        elif args.files is not None:
            files = list(args.files)
        elif args.files_from:
            text = sys.stdin.read() if args.files_from == "-" else Path(args.files_from).read_text(encoding="utf-8")
            files = [ln.strip() for ln in text.splitlines() if ln.strip()]
        names, reasons, unmatched = detect(cfg, files, args.all)
        if args.explain:
            for n in names:
                print(f"  {n:<24} {reasons[n]}", file=sys.stderr)
            for f in unmatched:
                print(f"  (no module)               {f}", file=sys.stderr)
        out = render(cfg, names, args.format)
        gh_out = os.environ.get("GITHUB_OUTPUT")
        if args.format == "github-output" and gh_out:
            with open(gh_out, "a", encoding="utf-8") as fh:
                fh.write(out + "\n")
        print(out)
        return 0
    except ConfigError as e:
        print(f"change-detect: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
