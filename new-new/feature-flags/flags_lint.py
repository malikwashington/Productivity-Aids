#!/usr/bin/env python3
"""flags_lint.py - keep the flags file and the code that reads it honest with each other.

Answers "which flags are dead, ownerless, overdue for removal, or referenced but never defined?".
Flags are cheap to add and expensive to forget: every stale flag is a branch nobody tests. This
lint runs in CI and fails the build until each flag has an owner and an expiry, is still in date,
and is both defined and used.

Findings (each one exits 1):
    invalid       the flags file fails schema validation (same rules as flags.py)
    expired       expires < today                     -> remove the flag and its dead branch
    no-owner      owner missing or blank              -> every flag needs someone to remove it
    no-expiry     expires missing or not YYYY-MM-DD   (only with --require-expiry, the default)
    undefined     referenced in code, not in the file -> evaluates "off" silently; a typo is a bug
    unreferenced  defined, never referenced in code   -> delete it, or it is already dead
Warnings (exit 0 unless --strict):
    expiring      expires within --warn-days (default 14)

References are found by regex over source files. The default pattern matches calls such as
    flag("name")   flags.enabled('name', ...)   isEnabled("name")   ff.evaluate("name")
and can be replaced with --pattern; group 1 (or the group named "name") must capture the flag name.

Usage:
    python flags_lint.py --flags flags.json --src ./src [--src ./web] [--ext .py --ext .ts]
                         [--pattern REGEX] [--today YYYY-MM-DD] [--warn-days 14] [--json]
                         [--no-require-expiry] [--strict] [--exclude REGEX]

Inputs:
    --flags    flags JSON (see feature-flags.example.json)
    --src      folder or file to scan for references; repeatable
    --ext      file extensions to scan (default: common source extensions)
    --pattern  reference regex; group "name" or group 1 is the flag name
    --today    pin the date for deterministic CI / tests (default: today, UTC)

Outputs:
    one line per finding: "<kind>  <flag>  <detail>"; --json prints {"findings": [...], "warnings": [...]}

Exit codes: 0 clean, 1 findings, 2 bad input (unreadable flags file, bad regex, missing --src).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set

sys.path.insert(0, str(Path(__file__).resolve().parent))
from flags import validate  # noqa: E402  (sibling file in this module)

DEFAULT_PATTERN = (r"""\b(?:flag|is_?enabled|isEnabled|enabled|evaluate|feature)\s*\(\s*['"]"""
                   r"""(?P<name>[a-z0-9][a-z0-9._-]{0,63})['"]""")
DEFAULT_EXT = [".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".java", ".kt", ".cs", ".go",
               ".rb", ".php", ".scala", ".sql", ".ps1", ".sh", ".html", ".vue", ".svelte"]
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".tox", "target"}


def scan_refs(paths: List[str], pattern: re.Pattern, exts: Set[str],
              exclude: Optional[re.Pattern] = None) -> Dict[str, List[str]]:
    refs: Dict[str, List[str]] = {}
    files: List[Path] = []
    for p in paths:
        root = Path(p)
        if root.is_file():
            files.append(root)
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for fn in sorted(filenames):
                if Path(fn).suffix.lower() in exts:
                    files.append(Path(dirpath) / fn)
    group = "name" if "name" in pattern.groupindex else 1
    for f in files:
        if exclude and exclude.search(f.as_posix()):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for m in pattern.finditer(line):
                refs.setdefault(m.group(group), []).append(f"{f.as_posix()}:{lineno}")
    return refs


def lint(doc: dict, refs: Dict[str, List[str]], today: dt.date, warn_days: int = 14,
         require_expiry: bool = True) -> Dict[str, List[dict]]:
    findings: List[dict] = []
    warnings: List[dict] = []
    errs = validate(doc)
    if errs:
        return {"findings": [{"kind": "invalid", "flag": "-", "detail": e} for e in errs], "warnings": []}
    flags = doc["flags"]
    for name in sorted(flags):
        spec = flags[name]
        if not str(spec.get("owner", "")).strip():
            findings.append({"kind": "no-owner", "flag": name, "detail": "set owner to a team or role"})
        exp_raw = spec.get("expires")
        exp = None
        if exp_raw:
            try:
                exp = dt.date.fromisoformat(str(exp_raw))
            except ValueError:
                findings.append({"kind": "no-expiry", "flag": name, "detail": f"expires '{exp_raw}' is not YYYY-MM-DD"})
        elif require_expiry:
            findings.append({"kind": "no-expiry", "flag": name, "detail": "set expires: YYYY-MM-DD"})
        if exp is not None:
            if exp < today:
                findings.append({"kind": "expired", "flag": name,
                                 "detail": f"expired {exp.isoformat()} ({(today - exp).days}d ago); remove flag and dead branch"})
            elif (exp - today).days <= warn_days:
                warnings.append({"kind": "expiring", "flag": name,
                                 "detail": f"expires {exp.isoformat()} (in {(exp - today).days}d)"})
        if name not in refs:
            findings.append({"kind": "unreferenced", "flag": name, "detail": "defined but never referenced in scanned code"})
    for name in sorted(set(refs) - set(flags)):
        where = ", ".join(refs[name][:3]) + (" ..." if len(refs[name]) > 3 else "")
        findings.append({"kind": "undefined", "flag": name, "detail": f"referenced at {where}; evaluates off"})
    return {"findings": findings, "warnings": warnings}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Lint feature flags against the code that uses them.")
    ap.add_argument("--flags", required=True)
    ap.add_argument("--src", action="append", required=True)
    ap.add_argument("--ext", action="append")
    ap.add_argument("--pattern", default=DEFAULT_PATTERN)
    ap.add_argument("--exclude")
    ap.add_argument("--today")
    ap.add_argument("--warn-days", type=int, default=14)
    ap.add_argument("--no-require-expiry", action="store_true")
    ap.add_argument("--strict", action="store_true", help="warnings also exit 1")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    try:
        doc = json.loads(Path(args.flags).read_text(encoding="utf-8"))
        pattern = re.compile(args.pattern)
        exclude = re.compile(args.exclude) if args.exclude else None
        today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(dt.timezone.utc).date()
    except (OSError, json.JSONDecodeError, re.error, ValueError) as exc:
        print(f"flags_lint: {exc}", file=sys.stderr)
        return 2
    if pattern.groups < 1:
        print("flags_lint: --pattern needs a capture group for the flag name", file=sys.stderr)
        return 2
    missing = [s for s in args.src if not Path(s).exists()]
    if missing:
        print(f"flags_lint: --src not found: {missing}", file=sys.stderr)
        return 2
    exts = {e if e.startswith(".") else "." + e for e in (args.ext or DEFAULT_EXT)}
    refs = scan_refs(args.src, pattern, {e.lower() for e in exts}, exclude)
    result = lint(doc, refs, today, args.warn_days, not args.no_require_expiry)

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for f in result["findings"]:
            print(f"{f['kind']:<13} {f['flag']:<32} {f['detail']}")
        for w in result["warnings"]:
            print(f"{'warn:' + w['kind']:<13} {w['flag']:<32} {w['detail']}")
        n_flags = len(doc.get("flags", {})) if isinstance(doc, dict) else 0
        print(f"flags_lint: {n_flags} flag(s), {len(refs)} referenced name(s), "
              f"{len(result['findings'])} finding(s), {len(result['warnings'])} warning(s)")
    if result["findings"] or (args.strict and result["warnings"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
