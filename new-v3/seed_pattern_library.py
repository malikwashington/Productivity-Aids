"""Answers: what would seeding the pattern library from the seed document write, and is every entry well formed?

Splits `pattern-library-seed.md` into one Markdown file per entry under a pattern library's
`patterns/` and `anti-patterns/` folders, so `devtools/library_checklist.py` can read it.

Entries are delimited in the seed by:

    <!-- ENTRY path=anti-patterns/some-slug.md -->
    ---
    id: some-slug
    ...
    ---

    > one-line summary

    ## Counter
    the fix
    <!-- END ENTRY -->

Everything outside those markers is prose and is never written.

Each entry is checked against what `library_checklist.py` actually parses: front matter that opens
with `---` and closes on a `---` line, an `id` and a `title`, a `> ` summary line, a `## Counter`
(or `## Copy this`) section with a non-empty first line, and a `path=` under `patterns/` or
`anti-patterns/` whose filename is the entry id. A malformed entry is a finding, not a crash, so one
bad entry does not stop the report.

Usage:
    python3 new-v3/seed_pattern_library.py [--seed FILE] [--library DIR] [--apply] [--force] [--json]

Inputs:
    --seed      the seed document (default: the pattern-library-seed.md beside this script)
    --library   the pattern library root (default: $PATTERN_LIBRARY, else
                ~/Documents/Projects/pattern library, matching library_checklist.py)
    --apply     write the files; without it nothing is written and the plan is printed
    --force     overwrite an existing entry file; without it an existing file is left alone
    --json      emit the plan as JSON instead of text

Outputs:
    A plan line per entry (write / skip-exists / overwrite / INVALID), then a summary.
    With --apply, the entry files themselves.

Exit codes:
    0  every entry is well formed (and, with --apply, written or deliberately skipped)
    1  at least one entry is malformed, or an existing file was skipped without --force
    2  bad arguments, or the seed cannot be read
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

DEFAULT_LIBRARY = Path.home() / "Documents" / "Projects" / "pattern library"
KINDS = ("patterns", "anti-patterns")

_BLOCK = re.compile(
    r"<!--\s*ENTRY\s+path=(?P<path>[^\s>]+)\s*-->\n(?P<body>.*?)\n<!--\s*END ENTRY\s*-->",
    re.S,
)


def _front_matter_ok(text: str) -> tuple[dict, str] | None:
    """Parse front matter the way library_checklist.py does, or return None if it would not."""
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---", 4)
    if end < 0:
        return None
    meta: dict = {}
    current = None
    for line in text[4:end].splitlines():
        if not line.strip():
            continue
        if line.startswith((" ", "\t")) and current is not None:
            item = line.strip()
            if item.startswith("- "):
                meta.setdefault(current, [])
                if isinstance(meta[current], list):
                    meta[current].append(item[2:].strip())
            continue
        key, _, rest = line.partition(":")
        current = key.strip()
        rest = rest.strip()
        if rest.startswith("[") and rest.endswith("]"):
            meta[current] = [v.strip().strip("'\"") for v in rest[1:-1].split(",") if v.strip()]
        elif rest:
            meta[current] = rest.strip("'\"")
        else:
            meta[current] = []
    return meta, text[end + 4:]


def _section(body: str, heading: str) -> str:
    m = re.search(rf"^## {re.escape(heading)}\s*\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    return m.group(1).strip() if m else ""


def check(rel: str, content: str) -> list[str]:
    """Return the reasons this entry would not parse as a library entry. Empty means well formed."""
    problems = []

    parts = rel.split("/")
    if len(parts) != 2 or parts[0] not in KINDS:
        problems.append(f"path must be <{'|'.join(KINDS)}>/<slug>.md, got {rel!r}")
    elif not parts[1].endswith(".md"):
        problems.append(f"path must end in .md, got {rel!r}")
    elif parts[1].lower() == "readme.md":
        problems.append("readme.md is skipped by the library loader")

    parsed = _front_matter_ok(content)
    if parsed is None:
        problems.append("front matter must open with '---' on line 1 and close on a '---' line")
        return problems

    meta, body = parsed
    for field in ("id", "title"):
        if not str(meta.get(field, "")).strip():
            problems.append(f"front matter is missing {field}")

    entry_id = str(meta.get("id", "")).strip()
    if len(parts) == 2 and parts[1].endswith(".md") and entry_id:
        if parts[1][:-3] != entry_id:
            problems.append(f"filename {parts[1][:-3]!r} does not match id {entry_id!r}")

    if not re.search(r"^> (.+)$", body, re.M):
        problems.append("body has no '> ' summary line")

    counter = _section(body, "Counter") or _section(body, "Copy this")
    if not counter:
        problems.append("body has no '## Counter' (or '## Copy this') section")
    elif not next((ln.strip(" -*") for ln in counter.splitlines() if ln.strip(" -*")), ""):
        problems.append("the Counter section is empty")

    sources = meta.get("sources")
    if sources and isinstance(sources, list):
        for src in sources:
            if "|" not in src:
                problems.append(f"sources entry has no '|' so it cites no path: {src[:60]!r}")

    kind = parts[0] if len(parts) == 2 else ""
    if kind == "patterns" and meta.get("countered_by"):
        problems.append("a pattern carries 'countered_by'; patterns use 'counters'")
    if kind == "anti-patterns" and meta.get("counters"):
        problems.append("an anti-pattern carries 'counters'; anti-patterns use 'countered_by'")

    return problems


def _links(meta: Dict[str, Any], field: str) -> List[str]:
    value = meta.get(field)
    if isinstance(value, list):
        return [v.strip() for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def check_pairing(entries: List[Dict[str, Any]]) -> Tuple[List[str], int]:
    """Check that every counters/countered_by reference resolves, and count paired entries.

    The library's model is anti-patterns paired with the patterns that solve them, so a dangling
    reference is a finding. An entry with no pairing at all is not an error -- its counter may still
    be inline in its own Counter section -- but it is counted, because the pairing coverage is a fair
    measure of how far the library has actually been built.
    """
    by_id: Dict[str, str] = {}
    for e in entries:
        meta = e.get("_meta") or {}
        entry_id = str(meta.get("id", "")).strip()
        if entry_id:
            by_id[entry_id] = "patterns" if e["path"].startswith("patterns/") else "anti-patterns"

    problems: List[str] = []
    paired = 0
    for e in entries:
        meta = e.get("_meta") or {}
        entry_id = str(meta.get("id", "")).strip()
        refs = _links(meta, "counters") + _links(meta, "countered_by")
        if refs:
            paired += 1
        want = "anti-patterns" if _links(meta, "counters") else "patterns"
        for ref in refs:
            if ref not in by_id:
                problems.append(f"{e['path']}: links to {ref!r}, which is not an entry in this seed")
            elif by_id[ref] != want:
                problems.append(
                    f"{e['path']}: links to {ref!r}, which is a {by_id[ref][:-1]}; "
                    f"a pattern counters an anti-pattern and vice versa"
                )
    return problems, paired


def plan(seed_text: str, library: Path, force: bool) -> list[dict]:
    out = []
    for m in _BLOCK.finditer(seed_text):
        rel = m.group("path").strip()
        content = m.group("body")
        if not content.endswith("\n"):
            content += "\n"
        problems = check(rel, content)
        target = library / rel
        if problems:
            action = "INVALID"
        elif target.exists():
            action = "overwrite" if force else "skip-exists"
        else:
            action = "write"
        parsed = _front_matter_ok(content)
        out.append({
            "path": rel,
            "action": action,
            "bytes": len(content.encode("utf-8")),
            "problems": problems,
            "_content": content,
            "_target": target,
            "_meta": parsed[0] if parsed else {},
        })
    return out


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(add_help=True, description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=Path, default=here / "pattern-library-seed.md")
    ap.add_argument("--library", type=Path, default=None)
    ap.add_argument("--apply", action="store_true", help="write the files")
    ap.add_argument("--force", action="store_true", help="overwrite existing entry files")
    ap.add_argument("--json", action="store_true", help="emit the plan as JSON")
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        return 2

    if args.library is not None:
        library = args.library
    elif os.environ.get("PATTERN_LIBRARY"):
        library = Path(os.environ["PATTERN_LIBRARY"])
    else:
        library = DEFAULT_LIBRARY

    try:
        seed_text = args.seed.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"cannot read seed {args.seed}: {exc}", file=sys.stderr)
        return 2

    entries = plan(seed_text, library, args.force)
    if not entries:
        print(f"no ENTRY blocks found in {args.seed}", file=sys.stderr)
        return 2

    ids = {}
    for e in entries:
        ids.setdefault(e["path"], 0)
        ids[e["path"]] += 1
    for path, n in ids.items():
        if n > 1:
            for e in entries:
                if e["path"] == path:
                    e["action"] = "INVALID"
                    e["problems"].append(f"path appears {n} times in the seed")

    link_problems, paired = check_pairing(entries)
    for lp in link_problems:
        path = lp.split(":", 1)[0]
        for e in entries:
            if e["path"] == path:
                e["action"] = "INVALID"
                e["problems"].append(lp.split(": ", 1)[1])

    invalid = [e for e in entries if e["action"] == "INVALID"]
    skipped = [e for e in entries if e["action"] == "skip-exists"]

    written = 0
    if args.apply and not invalid:
        for kind in KINDS:
            (library / kind).mkdir(parents=True, exist_ok=True)
        for e in entries:
            if e["action"] in ("write", "overwrite"):
                e["_target"].write_text(e["_content"], encoding="utf-8")
                written += 1

    if args.json:
        payload = {
            "library": str(library),
            "seed": str(args.seed),
            "applied": bool(args.apply and not invalid),
            "written": written,
            "entries": [{k: v for k, v in e.items() if not k.startswith("_")} for e in entries],
        }
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"seed:    {args.seed}")
        print(f"library: {library}")
        print(f"mode:    {'apply' if args.apply else 'preview (pass --apply to write)'}")
        print()
        for e in entries:
            print(f"  {e['action']:12} {e['path']}  ({e['bytes']} bytes)")
            for p in e["problems"]:
                print(f"               - {p}")
        print()
        by_kind = {k: sum(1 for e in entries if e["path"].startswith(k + "/")) for k in KINDS}
        print(f"{len(entries)} entries: " + ", ".join(f"{v} {k}" for k, v in by_kind.items()))
        unpaired = len(entries) - paired
        print(
            f"pairing: {paired} linked to a counterpart, {unpaired} with the counter inline only"
            + ("" if unpaired == 0 else " -- promote the reusable ones to linked pattern entries")
        )
        if invalid:
            print(f"{len(invalid)} malformed; nothing written")
        elif args.apply:
            print(f"{written} written" + (f", {len(skipped)} left alone (pass --force)" if skipped else ""))
        else:
            print("well formed; re-run with --apply to write")

    if invalid:
        return 1
    if skipped and not args.force:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
