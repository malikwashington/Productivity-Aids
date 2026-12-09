#!/usr/bin/env python3
"""
check-freshness.py - list markdown files whose last-updated date is older than N days.

Reads the date from YAML frontmatter (`last_updated: 2026-01-31`), falling back to the first
YYYY-MM-DD on any body line that mentions the key. Files with no date are skipped. A date that is
YYYY-MM-DD shaped but not a real calendar date (2025-02-30) is reported, not dropped.
Read-only and advisory: always exits 0.

Usage: check-freshness.py <root> [max-age-days=90] [--key last_updated] [--exclude-dir NAME ...]
"""
import argparse
import datetime
import os
import re
import sys

SP = r"[ \t\r\v\f]"
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def frontmatter(lines):
    if not lines or lines[0].rstrip("\r") != "---":
        return []
    fm = []
    for line in lines[1:]:
        if line.rstrip("\r") == "---":
            break
        fm.append(line)
    return fm


def get_date(lines, key):
    for line in frontmatter(lines):
        if re.match("^" + re.escape(key) + SP + "*:", line):
            v = re.sub("^" + re.escape(key) + SP + "*:" + SP + "*", "", line)
            v = v.replace('"', "").replace("'", "").replace(" ", "").strip()
            if v:
                return v
            break
    for line in lines:
        if key.lower() in line.lower():
            m = DATE.search(line)
            if m:
                return m.group(0)
    return ""


def main():
    ap = argparse.ArgumentParser(description="List stale markdown files by last-updated date.")
    ap.add_argument("root", nargs="?", default=".")
    ap.add_argument("max_age", nargs="?", type=int, default=90)
    ap.add_argument("--key", default="last_updated")
    ap.add_argument("--exclude-dir", action="append", default=[])
    args = ap.parse_args()

    if not os.path.isdir(args.root):
        print(f"check-freshness: root not found: {args.root}", file=sys.stderr)
        sys.exit(0)

    today = datetime.date.today()
    stale = total = 0
    skip = {".git", "node_modules", *args.exclude_dir}
    for dirpath, dirs, names in os.walk(args.root):
        dirs[:] = [d for d in dirs if d not in skip]
        for n in sorted(names):
            if not n.endswith(".md"):
                continue
            f = os.path.join(dirpath, n).replace("\\", "/")
            with open(f, encoding="utf-8", errors="ignore") as fh:
                lines = fh.read().split("\n")
            v = get_date(lines, args.key)
            if not v:
                continue
            m = re.fullmatch(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", v)
            if not m:
                continue
            total += 1
            try:
                d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                print(f"STALE (invalid date '{v}'): {f}")
                stale += 1
                continue
            age = (today - d).days
            if age > args.max_age:
                print(f"STALE ({age}d): {f} ({args.key}: {v})")
                stale += 1

    print(f"check-freshness: {stale} of {total} dated file(s) older than {args.max_age} days.")
    sys.exit(0)


if __name__ == "__main__":
    main()
