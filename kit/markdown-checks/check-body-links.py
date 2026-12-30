#!/usr/bin/env python3
"""
check-body-links.py - find broken relative links in markdown.

Checks every .md under the given roots:
  - inline links   [txt](target)          -> target must exist relative to the file (after #-strip)
  - backticked     `../path/like/this.md` -> same (only tokens that look like relative paths:
                     start ./ or ../, end .md or /, no spaces)
  - MANGLED-LINK   a bold-wrapped bracket whose label starts as a *.md filename and never closes
                   (`**[notes.md ...**` with no `]`) - what a botched link rewrite leaves behind,
                   invisible to plain broken-link counting.
Matching is case-sensitive on the basename even on case-insensitive filesystems, so a wrong-case
link that works on Windows/macOS but breaks on Linux/GitHub is reported.
Skipped: URLs with any scheme (https:, mailto:, tel:, ...), #anchors, {{placeholders}}, absolute paths, *.template files,
and anything inside a fenced code block (``` or ~~~).
Files under any directory named in --warn-only-dir (e.g. append-only history) report WARN, not BROKEN.

Usage: check-body-links.py [--warn-only-dir NAME ...] <root> [<root> ...]
Exit 1 on any broken link, else 0.
"""
from __future__ import annotations
import argparse
import os
import re
import sys
from urllib.parse import unquote

MD_LINK = re.compile(r"\]\(([^)\s]+)\)")
TICK_PATH = re.compile(r"`((?:\.\./|\./)[A-Za-z0-9_./-]+\.md|(?:\.\./|\./)[A-Za-z0-9_./-]+/)`")
MANGLED = re.compile(r"\*\*\[[A-Za-z0-9_.-]+\.md[^\]\n]*\*\*")

FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")

_LISTDIR_CACHE: dict = {}


def without_fenced_code(text: str) -> str:
    """The text with every line inside a fenced code block blanked, so line numbers hold."""
    out, fence = [], None
    for line in text.split("\n"):
        m = FENCE.match(line)
        if fence is None and m:
            fence = m.group(1)
            out.append("")
        elif fence is not None:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) \
                    and not line.strip().strip(fence[0]):
                fence = None
            out.append("")
        else:
            out.append(line)
    return "\n".join(out)


def exists_case_sensitive(base: str, rel: str) -> bool:
    full = os.path.join(base, rel)
    if not os.path.exists(full):
        return False
    # normalize before splitting: '..' segments and trailing '/' otherwise mis-split the basename
    stripped = os.path.normpath(full)
    d = os.path.dirname(stripped) or "."
    name = os.path.basename(stripped)
    if not name or name == "..":
        return True
    if d not in _LISTDIR_CACHE:
        try:
            _LISTDIR_CACHE[d] = set(os.listdir(d))
        except OSError:
            _LISTDIR_CACHE[d] = None
    entries = _LISTDIR_CACHE[d]
    return True if entries is None else name in entries


def main() -> int:
    ap = argparse.ArgumentParser(description="Find broken relative links in markdown files.")
    ap.add_argument("roots", nargs="*", default=["."])
    ap.add_argument("--warn-only-dir", action="append", default=[],
                    help="directory name whose files only WARN (repeatable)")
    args = ap.parse_args()

    broken = warns = checked = 0
    for root in args.roots:
        for dirpath, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d not in (".git", "node_modules")]
            for n in sorted(names):
                if not n.endswith(".md"):
                    continue
                fp = os.path.join(dirpath, n)
                parts = fp.replace("\\", "/").split("/")
                warn_only = any(w in parts[:-1] for w in args.warn_only_dir)
                with open(fp, encoding="utf-8", errors="ignore") as fh:
                    text = without_fenced_code(fh.read())

                if not warn_only:
                    for i, line in enumerate(text.split("\n"), 1):
                        for m in MANGLED.finditer(line):
                            print(f"MANGLED-LINK: {fp}:{i}: {m.group(0)[:100]}", file=sys.stderr)
                            broken += 1

                targets = [m.group(1) for m in MD_LINK.finditer(text)]
                targets += [m.group(1) for m in TICK_PATH.finditer(text)]
                for raw in targets:
                    t = unquote(raw.split("#", 1)[0].strip())   # lineage%20graph/ is a real path
                    if (not t or t.startswith("#") or "{{" in t
                            or re.match(r"^[A-Za-z][A-Za-z0-9+.-]+:", t)):   # any URL scheme
                        continue
                    if t.startswith("/") or re.match(r"^[A-Za-z]:", t):
                        continue
                    checked += 1
                    if not exists_case_sensitive(dirpath, t):
                        if warn_only:
                            print(f"[warn] does not resolve: {fp} -> {t}", file=sys.stderr)
                            warns += 1
                        else:
                            print(f"BROKEN: {fp} -> {t}", file=sys.stderr)
                            broken += 1
    print(f"check-body-links: {checked} link(s) checked, {broken} broken, {warns} warning(s).")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
