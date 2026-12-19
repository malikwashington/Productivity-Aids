#!/usr/bin/env python3
"""release.py - semantic versions, changelogs and tags from conventional commits, with no plugins.

Answers "what is the next version, what goes in the release notes, and is every commit in this range
releasable?" - deterministically, from git alone. Removes the release-day debate ("is this a minor?")
and the hand-written changelog nobody trusts.

Usage:
    python release.py next      [--pre rc] [--from-tag vX.Y.Z] [--commits-file f.json]
    python release.py changelog --version X.Y.Z [--file CHANGELOG.md] [--date YYYY-MM-DD] [--dry-run]
    python release.py tag       --version X.Y.Z [--message "..."] [--apply]
    python release.py bump      --version X.Y.Z --version-file pyproject.toml|package.json|VERSION|*.py [--dry-run]
    python release.py check     [--from-tag vX.Y.Z] [--commits-file f.json]
    common: [--repo .] [--config release-version.json]

Inputs:
    git history of --repo: commits since the newest vX.Y.Z tag merged into HEAD (pre-release tags
    are not a base), or --from-tag.
    --commits-file  JSON instead of git (tests / offline): either a list of
                    {"sha", "subject", "body"} or {"last_tag": "v1.2.0", "tags": [...], "commits": [...]}
    --config        JSON: tag_prefix (default "v"), types (allowed commit types), zero_major_minor
                    (default false; true = a breaking change on 0.x bumps minor), allow_merge_commits (true)

Rules:
    feat -> minor; fix / perf -> patch; "type!:" or a "BREAKING CHANGE:" footer -> major.
    Other valid types (docs, chore, refactor, test, ci, build, style, revert) release nothing.
    --pre rc  -> X.Y.Z-rc.N with N one past the highest existing vX.Y.Z-rc.* tag.

Outputs:
    next       the version on stdout (and the reason on stderr)
    changelog  a grouped section prepended to CHANGELOG.md (Breaking, Features, Fixes, Performance, Reverts)
    tag        preview of `git tag -a`; --apply creates it (pushing is left to the pipeline)
    bump       rewrites the version string in the file (preserving formatting)
    check      one line per non-conventional commit

Exit codes: 0 ok, 1 check failed / nothing to release with --require-release, 2 bad input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys

DEFAULT_TYPES = ["feat", "fix", "perf", "docs", "chore", "refactor", "test", "ci", "build", "style", "revert"]
HEADER = re.compile(r"^(?P<type>[A-Za-z]+)(?:\((?P<scope>[^()\r\n]+)\))?(?P<bang>!)?: (?P<desc>\S.*)$")
BREAKING_FOOTER = re.compile(r"(?m)^BREAKING[ -]CHANGE: ?(.*)$")
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
SECTIONS = [("breaking", "Breaking Changes"), ("feat", "Features"), ("fix", "Bug Fixes"),
            ("perf", "Performance"), ("revert", "Reverts")]
LEVEL = {"major": 3, "minor": 2, "patch": 1, None: 0}


# --------------------------------------------------------------------------- versions
def parse_version(v):
    m = SEMVER.match(v)
    if not m:
        raise ValueError("not a semantic version: %r" % v)
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)


def bump(base, level, zero_major_minor=False):
    ma, mi, pa, _ = parse_version(base)
    if level == "major" and ma == 0 and zero_major_minor:
        level = "minor"
    if level == "major":
        return "%d.0.0" % (ma + 1)
    if level == "minor":
        return "%d.%d.0" % (ma, mi + 1)
    if level == "patch":
        return "%d.%d.%d" % (ma, mi, pa + 1)
    return base


def version_key(v):
    ma, mi, pa, pre = parse_version(v)
    return (ma, mi, pa, 0 if pre else 1, _pre_key(pre))


def _pre_key(pre):
    if not pre:
        return ()
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))


# --------------------------------------------------------------------------- commits
def parse_commit(c, types):
    subject = (c.get("subject") or "").strip()
    body = c.get("body") or ""
    m = HEADER.match(subject)
    out = {"sha": c.get("sha", "")[:40], "subject": subject, "valid": False, "type": None, "scope": None,
           "desc": subject, "breaking": False, "breaking_note": None}
    if m and m.group("type").lower() in types:
        out.update(valid=True, type=m.group("type").lower(), scope=m.group("scope"), desc=m.group("desc"))
        bm = BREAKING_FOOTER.search(body)
        if m.group("bang") or bm:
            out["breaking"] = True
            out["breaking_note"] = (bm.group(1).strip() if bm and bm.group(1).strip() else m.group("desc"))
    return out


def commit_level(c):
    if not c["valid"]:
        return None
    if c["breaking"]:
        return "major"
    if c["type"] == "feat":
        return "minor"
    if c["type"] in ("fix", "perf"):
        return "patch"
    return None


def is_merge_or_revert_auto(subject):
    return subject.startswith("Merge ") or subject.startswith('Revert "')


# --------------------------------------------------------------------------- git / input
def git(repo, *args, check=True):
    try:
        r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, timeout=60,
                           encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ValueError("git not available: %s" % exc)
    if check and r.returncode != 0:
        raise ValueError("git %s failed: %s" % (" ".join(args[:2]), r.stderr.strip()))
    return r.stdout if r.returncode == 0 else None


def load_history(args, prefix):
    """-> (last_stable_tag or None, all_version_tags, commits)."""
    if args.commits_file:
        with open(args.commits_file, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return args.from_tag, [], data
        tags = data.get("tags", [])
        last = args.from_tag or data.get("last_tag") or newest_stable(tags, prefix)
        return last, tags, data.get("commits", [])
    if not git(args.repo, "rev-parse", "--verify", "-q", "HEAD", check=False):
        return args.from_tag, [], []  # repository without commits
    tags = [t.strip() for t in (git(args.repo, "tag", "--list", prefix + "*", "--merged", "HEAD") or "").splitlines()]
    all_tags = [t.strip() for t in (git(args.repo, "tag", "--list", prefix + "*") or "").splitlines()]
    last = args.from_tag or newest_stable(tags, prefix)
    rng = ["%s..HEAD" % last] if last else ["HEAD"]
    raw = git(args.repo, "log", "--format=%H%x1f%s%x1f%b%x1e", "--no-color", *rng)
    commits = []
    for rec in raw.split("\x1e"):
        rec = rec.strip("\n")
        if not rec.strip():
            continue
        sha, subject, body = (rec.split("\x1f") + ["", ""])[:3]
        commits.append({"sha": sha.strip(), "subject": subject, "body": body})
    return last, all_tags, commits


def newest_stable(tags, prefix):
    best = None
    for t in tags:
        if not t.startswith(prefix):
            continue
        v = t[len(prefix):]
        try:
            if parse_version(v)[3]:
                continue
        except ValueError:
            continue
        if best is None or version_key(v) > version_key(best[len(prefix):]):
            best = t
    return best


def load_config(path):
    cfg = {"tag_prefix": "v", "types": DEFAULT_TYPES, "zero_major_minor": False, "allow_merge_commits": True}
    if path:
        with open(path, encoding="utf-8") as fh:
            user = json.load(fh)
        if not isinstance(user, dict):
            raise ValueError("config must be a JSON object")
        cfg.update(user)
    cfg["types"] = [t.lower() for t in cfg["types"]]
    return cfg


# --------------------------------------------------------------------------- commands
def compute_next(last_tag, tags, commits, cfg, pre=None):
    prefix = cfg["tag_prefix"]
    base = last_tag[len(prefix):] if last_tag else "0.0.0"
    parsed = [parse_commit(c, cfg["types"]) for c in commits]
    level = None
    for c in parsed:
        l = commit_level(c)
        if LEVEL[l] > LEVEL[level]:
            level = l
    nxt = bump(base, level, cfg["zero_major_minor"])
    if level is None:
        return base, None, parsed
    if pre:
        if not re.match(r"^[0-9A-Za-z-]+$", pre):
            raise ValueError("--pre must be an identifier like rc, beta, alpha")
        n = 0
        for t in tags:
            m = re.match(r"^%s%s-%s\.(\d+)$" % (re.escape(prefix), re.escape(nxt), re.escape(pre)), t)
            if m:
                n = max(n, int(m.group(1)))
        nxt = "%s-%s.%d" % (nxt, pre, n + 1)
    return nxt, level, parsed


def render_changelog(version, parsed, date, compare_url=None):
    groups = {k: [] for k, _ in SECTIONS}
    for c in parsed:
        if not c["valid"]:
            continue
        line = "- %s%s (%s)" % ("**%s:** " % c["scope"] if c["scope"] else "", c["desc"], c["sha"][:7] or "-")
        if c["breaking"]:
            groups["breaking"].append("- %s%s (%s)" % ("**%s:** " % c["scope"] if c["scope"] else "",
                                                      c["breaking_note"], c["sha"][:7] or "-"))
        if c["type"] in groups:
            groups[c["type"]].append(line)
    out = ["## [%s] - %s" % (version, date), ""]
    for key, title in SECTIONS:
        if groups[key]:
            out += ["### %s" % title, ""] + groups[key] + [""]
    if len(out) == 2:
        out += ["_No user-facing changes._", ""]
    return "\n".join(out)


def prepend_changelog(path, section):
    title = "# Changelog\n\nAll notable changes to this project are documented here " \
            "(generated from conventional commits).\n\n"
    existing = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            existing = fh.read()
    m = re.search(r"^## ", existing, re.M)
    if m:
        head, rest = existing[:m.start()], existing[m.start():]
    else:
        head, rest = (existing if existing.strip() else title), ""
    if not head.endswith("\n\n"):
        head = head.rstrip("\n") + "\n\n"
    return head + section.rstrip("\n") + "\n\n" + rest


VERSION_PATTERNS = {
    "pyproject.toml": [r'(?ms)^(\[(?:project|tool\.poetry)\][^\[]*?^version\s*=\s*")([^"]+)(")'],
    "package.json": [r'(?s)^(\{.*?"version"\s*:\s*")([^"]+)(")'],
    ".py": [r'(?m)^(__version__\s*=\s*["\'])([^"\']+)(["\'])'],
    "VERSION": [r"(?s)^(\s*)(\S+)(\s*)$"],
}


def bump_file(path, version):
    base = os.path.basename(path)
    key = base if base in VERSION_PATTERNS else (".py" if base.endswith(".py") else
                                                 ("VERSION" if base.upper() == "VERSION" or base.endswith(".txt")
                                                  else None))
    if key is None:
        raise ValueError("unsupported version file %s (pyproject.toml, package.json, VERSION, *.py)" % base)
    with open(path, encoding="utf-8", newline="") as fh:
        text = fh.read()
    for pat in VERSION_PATTERNS[key]:
        m = re.search(pat, text)
        if m:
            old = m.group(2)
            new_text = text[:m.start(2)] + version + text[m.end(2):]
            return old, new_text
    raise ValueError("no version string found in %s" % path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Conventional-commit releases.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", default=".")
    common.add_argument("--config")
    common.add_argument("--commits-file")
    common.add_argument("--from-tag")
    n = sub.add_parser("next", parents=[common])
    n.add_argument("--pre")
    n.add_argument("--require-release", action="store_true", help="exit 1 when nothing is releasable")
    c = sub.add_parser("changelog", parents=[common])
    c.add_argument("--version", required=True)
    c.add_argument("--file", default="CHANGELOG.md")
    c.add_argument("--date")
    c.add_argument("--dry-run", action="store_true")
    t = sub.add_parser("tag", parents=[common])
    t.add_argument("--version", required=True)
    t.add_argument("--message")
    t.add_argument("--apply", action="store_true")
    b = sub.add_parser("bump", parents=[common])
    b.add_argument("--version", required=True)
    b.add_argument("--version-file", required=True, action="append")
    b.add_argument("--dry-run", action="store_true")
    k = sub.add_parser("check", parents=[common])
    a = ap.parse_args(argv)

    try:
        cfg = load_config(a.config)
        prefix = cfg["tag_prefix"]
        if a.cmd in ("changelog", "tag", "bump"):
            parse_version(a.version)
        if a.cmd == "bump":
            for f in a.version_file:
                old, new_text = bump_file(f, a.version)
                print("%s: %s -> %s%s" % (f, old, a.version, " (dry run)" if a.dry_run else ""))
                if not a.dry_run:
                    with open(f, "w", encoding="utf-8", newline="") as fh:
                        fh.write(new_text)
            return 0
        if a.cmd == "tag":
            tag = prefix + a.version
            msg = a.message or "Release %s" % tag
            if not a.commits_file and git(a.repo, "rev-parse", "-q", "--verify", "refs/tags/" + tag, check=False):
                print("error: tag %s already exists" % tag, file=sys.stderr)
                return 2
            cmd = ["git", "-C", a.repo, "tag", "-a", tag, "-m", msg]
            if not a.apply:
                print("PREVIEW (add --apply): " + " ".join(cmd))
                return 0
            git(a.repo, "tag", "-a", tag, "-m", msg)
            print("created annotated tag %s (push with: git push origin %s)" % (tag, tag))
            return 0

        last, tags, commits = load_history(a, prefix)
        if a.cmd == "check":
            bad = []
            for raw in commits:
                pc = parse_commit(raw, cfg["types"])
                if pc["valid"] or (cfg["allow_merge_commits"] and is_merge_or_revert_auto(pc["subject"])):
                    continue
                bad.append(pc)
            for pc in bad:
                print("NOT CONVENTIONAL  %s  %s" % (pc["sha"][:7] or "-------", pc["subject"]))
            print("%d commit(s) since %s, %d not conventional" % (len(commits), last or "start", len(bad)),
                  file=sys.stderr)
            return 1 if bad else 0
        nxt, level, parsed = compute_next(last, tags, commits, cfg, getattr(a, "pre", None))
        if a.cmd == "next":
            print(nxt)
            print("base %s, %d commit(s), bump: %s" % (last or "none (0.0.0)", len(commits), level or "none"),
                  file=sys.stderr)
            return 1 if (level is None and a.require_release) else 0
        if a.cmd == "changelog":
            date = a.date or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
            section = render_changelog(a.version, parsed, date)
            if a.dry_run:
                print(section)
                return 0
            text = prepend_changelog(a.file, section)
            with open(a.file, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            print("prepended %s to %s" % (a.version, a.file))
            return 0
    except (ValueError, OSError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
