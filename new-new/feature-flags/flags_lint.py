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
import importlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set

# fromisoformat reads far more on 3.11+ (20270101, week dates, ...) than on 3.9, the kit's
# minimum; only these shapes are parsed, so a value means the same on every interpreter.
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def iso_date(raw) -> dt.date:
    text = str(raw)
    if not ISO_DATE.fullmatch(text):
        raise ValueError(f"{text!r} is not YYYY-MM-DD")
    return dt.date.fromisoformat(text)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from flags import validate  # noqa: E402  (sibling file in this module)
from _kitpath import resolve  # noqa: E402  (registry bootstrap, copied; see README)

HERE = Path(__file__).resolve().parent
_LIB: Dict[str, object] = {}


def _lifecycle():
    """temporaries' temporary_lifecycle, found by registry name and imported on first use.
    A missing temporaries raises LookupError."""
    if "lifecycle" not in _LIB:
        folder = str(resolve("temporaries", start=HERE))
        if folder not in sys.path:
            sys.path.insert(0, folder)
        _LIB["lifecycle"] = importlib.import_module("temporaries.temporary_lifecycle")
    return _LIB["lifecycle"]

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


def _judge(doc: dict, refs: Dict[str, List[str]], today: dt.date, warn_days: int = 14,
           require_expiry: bool = True):
    """(result, lifecycle findings shown). `temporary_lifecycle` decides owner, expiry, overdue, expiring
    and undefined; this function only turns its findings into this tool's lines and adds `unreferenced`."""
    errs = validate(doc)
    if errs:
        return {"findings": [{"kind": "invalid", "flag": "-", "detail": e} for e in errs], "warnings": []}, []
    tl = _lifecycle()
    flags = doc["flags"]
    defined = {}
    for name, spec in flags.items():
        raw = spec.get("expires")
        defined[name] = tl.Temporary(owner=str(spec.get("owner", "")), expires=str(raw) if raw else None)
    # warn_days below zero never warned here; the lib refuses it, so ask for 0 and drop the warnings.
    audited = tl.audit(defined, today=today, configured={n: True for n in refs}, warn_days=max(warn_days, 0))
    by_key: Dict[str, list] = {}
    undefined = []
    for f in audited:
        (undefined if f.kind == tl.UNDEFINED else by_key.setdefault(f.key, [])).append(f)

    findings: List[dict] = []
    warnings: List[dict] = []
    shown: list = []
    for name in sorted(flags):
        raw = flags[name].get("expires")
        # The lib trims a date before parsing; this tool never did, so a padded one stays malformed here.
        padded = bool(raw) and str(raw) != str(raw).strip()
        if padded:
            owner_only = [f for f in by_key.get(name, []) if f.kind == tl.NO_OWNER]
            findings_for = owner_only + [None]
        else:
            findings_for = by_key.get(name, [])
        for f in findings_for:
            if f is None:
                findings.append({"kind": "no-expiry", "flag": name, "detail": f"expires '{raw}' is not YYYY-MM-DD"})
                continue
            if f.kind == tl.NO_OWNER:
                findings.append({"kind": "no-owner", "flag": name, "detail": "set owner to a team or role"})
            elif f.kind in (tl.NO_EXPIRY, tl.BAD_EXPIRY):
                if raw:
                    findings.append({"kind": "no-expiry", "flag": name, "detail": f"expires '{raw}' is not YYYY-MM-DD"})
                elif require_expiry:
                    findings.append({"kind": "no-expiry", "flag": name, "detail": "set expires: YYYY-MM-DD"})
                else:
                    continue
            elif f.kind == tl.EXPIRED:
                exp = iso_date(raw)
                findings.append({"kind": "expired", "flag": name,
                                 "detail": f"expired {exp.isoformat()} ({(today - exp).days}d ago); remove flag and dead branch"})
            elif f.kind == tl.EXPIRING:
                if warn_days < 0:
                    continue
                exp = iso_date(raw)
                warnings.append({"kind": "expiring", "flag": name,
                                 "detail": f"expires {exp.isoformat()} (in {(exp - today).days}d)"})
            shown.append(f)
        if name not in refs:
            findings.append({"kind": "unreferenced", "flag": name, "detail": "defined but never referenced in scanned code"})
    for f in undefined:
        where = ", ".join(refs[f.key][:3]) + (" ..." if len(refs[f.key]) > 3 else "")
        findings.append({"kind": "undefined", "flag": f.key, "detail": f"referenced at {where}; evaluates off"})
        shown.append(f)
    return {"findings": findings, "warnings": warnings}, shown


def lint(doc: dict, refs: Dict[str, List[str]], today: dt.date, warn_days: int = 14,
         require_expiry: bool = True) -> Dict[str, List[dict]]:
    return _judge(doc, refs, today, warn_days, require_expiry)[0]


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
    try:
        result, shown = _judge(doc, refs, today, args.warn_days, not args.no_require_expiry)
        defined_n = len(doc["flags"]) if isinstance(doc, dict) and isinstance(doc.get("flags"), dict) else 0
        outcome = _lifecycle().verdict(shown, checked=defined_n + len(refs))
    except (LookupError, ValueError) as exc:
        print(f"flags_lint: {exc}", file=sys.stderr)
        return 2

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
    if outcome == "inconclusive":
        # An empty flags file with nothing referenced has always exited 0; it is no longer silent about it.
        print("flags_lint: nothing to lint (0 flags, 0 references); exit 0 is not a clean audit", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
