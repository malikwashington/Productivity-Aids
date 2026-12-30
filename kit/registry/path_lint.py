"""Flag cross-module and old-layout paths that should resolve by name instead.

Usage: python path_lint.py [--root DIR]

Exit codes: 0 clean, 1 findings, 2 bad input. Checks .py, .sh, .ps1 and .js
files inside registered modules (a file belongs to the deepest module that
contains it):
  a) a string literal climbing with parent-folder steps that lands outside the file's own module;
  b) KIT / ROOT / HERE.parent / .parent / parents[N] joined with the name of
     another module or a top-level folder;
  c) literal old-layout folder names.
Files under a `templates/` folder are skipped.
A line ending in a comment `path-lint: allow <reason>` is exempt; the reason
is required.
"""
import argparse
import json
import os
import posixpath
import re
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional

EXTENSIONS = (".py", ".sh", ".ps1", ".js")
SKIP_DIRS = {".git", "out", "node_modules", "__pycache__"}
IGNORE_MARKER = ".registry-ignore"
SKIP_FILES = {"_kitpath.py", "registry.json"}
OLD_NAMES = ("Gates and Hooks", "Lineage/", "Reports/", "Utilities/", "Investigation Tools")  # path-lint: allow the patterns themselves

_STRING = re.compile(r"\"([^\"\n]*)\"|'([^'\n]*)'")
_ANCHOR = re.compile(r"\bKIT\s*/|\bROOT\s*/|\bHERE\.parent\s*/|\.parent\b|\bparents\[\s*\d+\s*\]")
_ALLOW = re.compile(r"(?:#|//)\s*path-lint:\s*allow\b(.*)$")
_JOINED = re.compile(r"/\s*(?:\"([^\"\n]*)\"|'([^'\n]*)')")


class Finding(NamedTuple):
    path: str
    line: int
    text: str
    reason: str


def _owner(rel: str, paths: Dict[str, str]) -> Optional[str]:
    best = None
    for name, mpath in paths.items():
        if rel.startswith(mpath + "/") and (best is None or len(mpath) > len(paths[best])):
            best = name
    return best


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + "/")


def _check_line(text, file_dir, own, paths, other_names):
    reasons = []
    allow = _ALLOW.search(text)
    if allow:
        if allow.group(1).strip():
            return reasons
        return ["allow marker needs a reason"]
    own_path = paths[own]
    for match in _STRING.finditer(text):
        literal = match.group(1) if match.group(1) is not None else match.group(2)
        if "../" not in literal:  # path-lint: allow the pattern itself
            continue
        joined = posixpath.normpath(posixpath.join(file_dir, literal))
        if not _inside(joined, own_path):
            reasons.append("path climbs out of module '%s': %s" % (own, literal))
        elif any(_inside(joined, p) and p != own_path and _inside(p, own_path) for p in paths.values()):
            reasons.append("path enters a module nested inside '%s': %s" % (own, literal))
    if _ANCHOR.search(text):
        anchor_at = _ANCHOR.search(text).start()
        for match in _JOINED.finditer(text, anchor_at):
            literal = match.group(1) if match.group(1) is not None else match.group(2)
            first = literal.split("/")[0]
            if first and first in other_names:
                reasons.append("joins '%s', which is another module or top-level folder" % first)
    for old in OLD_NAMES:
        if old in text:
            reasons.append("old-layout name '%s'" % old)
    return reasons


def lint(root: Path, registry: dict) -> List[Finding]:
    root = Path(root)
    paths = {n: m["path"] for n, m in registry["modules"].items()}
    top_level = set()
    for entry in os.listdir(str(root)):
        if (root / entry).is_dir() and not entry.startswith(".") and entry not in SKIP_DIRS:
            top_level.add(entry)
    findings = []
    for dirpath, dirnames, filenames in os.walk(str(root)):
        if IGNORE_MARKER in filenames:
            dirnames[:] = []
            continue
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for filename in sorted(filenames):
            if filename in SKIP_FILES or not filename.endswith(EXTENSIONS):
                continue
            full = Path(dirpath) / filename
            rel = full.relative_to(root).as_posix()
            if "templates" in rel.split("/")[:-1]:  # forge templates resolve inside generated projects
                continue
            own = _owner(rel, paths)
            if own is None:
                continue
            others = {posixpath.basename(p) for n, p in paths.items() if n != own} | top_level
            others.discard(posixpath.basename(paths[own]))
            file_dir = posixpath.dirname(rel)
            try:
                lines = full.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for number, text in enumerate(lines, 1):
                for reason in _check_line(text, file_dir, own, paths, others):
                    findings.append(Finding(rel, number, text.strip(), reason))
    return findings


def _find_root(start: Path) -> Optional[Path]:
    for folder in [start] + list(start.parents):
        if (folder / "registry.json").is_file():
            return folder
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Lint cross-module and old-layout paths.")
    parser.add_argument("--root", default=None)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    root = Path(args.root).resolve() if args.root else _find_root(Path.cwd().resolve())
    if root is None or not (root / "registry.json").is_file():
        print("no registry.json under %s" % (root or "the current folder or above"), file=sys.stderr)
        return 2
    try:
        registry = json.loads((root / "registry.json").read_text(encoding="utf-8"))
        findings = lint(root, registry)
    except (ValueError, KeyError, OSError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    for f in findings:
        print("%s:%d: %s: %s" % (f.path, f.line, f.reason, f.text))
    print("%d finding(s)" % len(findings), file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
