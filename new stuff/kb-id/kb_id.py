#!/usr/bin/env python3
"""kb_id.py - give every business definition a stable, content-addressed id, then find the
duplicates and the contradictions.

Answers "how many distinct definitions are there really, and where does one field get defined two
different ways?". In a catalog of thousands of columns the same sentence is written out hundreds of
times, with and without a full stop. Hashing the normalised text turns each distinct definition into
one id:

    KB-6fa5b3800e05  "Primary contact email address for the customer."

The id is derived from the text, so it is the same in every file, every run and every repo, with no
registry to keep. Reference a definition by id and you can prove two columns share one, rather than
hoping they do.

Three things it finds:
    duplicates   one definition used by many columns      -> the definition is the unit, not the column
    conflicts    one column name defined differently in   -> the thing this tool exists for: pick one
                 different objects
    variants     one wording differing only in punctuation -> the same sentence, two ids; merge them
                 or case

Usage:
    python kb_id.py id "Primary contact email address for the customer."
    python kb_id.py assign --csv columns.csv --text-column business_definition \\
                           [--out columns_with_kb_id.csv] [--id-column kb_id]
    python kb_id.py report --csv columns.csv --text-column business_definition \\
                           [--name-column column] [--object-column view] [--out-dir .]

Inputs:
    --csv            UTF-8 CSV with headers (a BOM is tolerated)
    --text-column    the column holding the definition text
    --name-column    the column holding the field name (report: needed for conflicts)
    --object-column  the column holding the object/table name (report: shown in conflicts)

Outputs:
    assign  the same CSV with an id column added (refuses to overwrite an existing one unless
            --force), and a count of distinct definitions
    report  stdout summary, and with --out-dir:
              kb_definitions.csv  kb_id, definition, uses, fields, objects
              kb_conflicts.csv    field, kb_id, definition, objects       (one row per rival reading)
              kb_variants.csv     bucket, kb_id, definition, uses        (same words, different id)

Exit codes: 0 clean, 1 conflicts found (report), 2 bad input.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

PREFIX = "KB"
LENGTH = 12
WS = re.compile(r"\s+")
TRAILING = re.compile(r"[\s.;,:]+$")
WRAPPING = re.compile(r"^[\s\"'`*_(\[]+|[\s\"'`*_)\]]+$")
TOKEN = re.compile(r"[a-z0-9]+")
STOPWORDS = {"a", "an", "the", "of", "for", "to", "in", "on", "at", "by", "and", "or", "is", "are",
             "was", "were", "be", "been", "as", "that", "this", "it", "its", "which", "with",
             "from", "has", "have", "had", "will", "may", "can", "s"}


def normalize(text: str) -> str:
    """The form the id is taken from: case, wrapping punctuation and trailing stops do not count."""
    out = WS.sub(" ", str(text or "").replace(" ", " ")).strip()
    out = WRAPPING.sub("", out)
    out = TRAILING.sub("", out)
    return out.casefold()


def kb_id(text: str, prefix: str = PREFIX, length: int = LENGTH) -> str:
    """A content-addressed id for a definition. Empty text has no id."""
    core = normalize(text)
    if not core:
        return ""
    return f"{prefix}-{hashlib.sha256(core.encode('utf-8')).hexdigest()[:length]}"


def fingerprint(text: str) -> str:
    """The bag of meaningful words, order-insensitive: two wordings with the same one are variants."""
    tokens = sorted(set(TOKEN.findall(normalize(text))) - STOPWORDS)
    return " ".join(tokens)


def read_csv(path: Path) -> tuple:
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            return [dict(r) for r in reader], list(reader.fieldnames or [])
    except OSError as e:
        raise SystemExit(f"--csv {path} could not be read ({e}).")


def need_column(rows: list, fields: list, name: str, flag: str) -> None:
    if not name:
        raise SystemExit(f"{flag} is required for this command.")
    if name not in fields:
        raise SystemExit(f"--csv has no \"{name}\" header (it has: {', '.join(fields)}).")


def cmd_id(args) -> int:
    for text in args.text:
        print(f"{kb_id(text, args.prefix, args.length) or '(no text)'}  {normalize(text)}")
    return 0


def cmd_assign(args) -> int:
    path = Path(args.csv)
    rows, fields = read_csv(path)
    need_column(rows, fields, args.text_column, "--text-column")
    if args.id_column in fields and not args.force:
        raise SystemExit(f"--csv already has a \"{args.id_column}\" column; "
                         f"pass --force to recompute it, or --id-column to write another.")
    ids = set()
    blank = 0
    for row in rows:
        value = kb_id(row.get(args.text_column, ""), args.prefix, args.length)
        row[args.id_column] = value
        if value:
            ids.add(value)
        else:
            blank += 1
    out_fields = fields + ([args.id_column] if args.id_column not in fields else [])
    out_path = Path(args.out) if args.out else path.with_name(path.stem + "_kb_id" + path.suffix)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=out_fields)
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} row(s): {len(ids)} distinct definition(s)"
          f"{f', {blank} with no text' if blank else ''} -> {out_path}")
    if rows:
        print(f"reuse: {len(rows) - blank} definition slot(s) over {len(ids)} distinct text(s) "
              f"({(len(rows) - blank) / len(ids):.1f} uses each)" if ids else "")
    return 0


def cmd_report(args) -> int:
    path = Path(args.csv)
    rows, fields = read_csv(path)
    need_column(rows, fields, args.text_column, "--text-column")
    if args.name_column:
        need_column(rows, fields, args.name_column, "--name-column")
    if args.object_column:
        need_column(rows, fields, args.object_column, "--object-column")

    definitions: dict = {}
    blank = 0
    for row in rows:
        text = row.get(args.text_column, "")
        key = kb_id(text, args.prefix, args.length)
        if not key:
            blank += 1
            continue
        entry = definitions.setdefault(key, {"definition": str(text).strip(), "uses": 0,
                                             "fields": set(), "objects": set()})
        entry["uses"] += 1
        if args.name_column:
            entry["fields"].add(str(row.get(args.name_column, "")).strip())
        if args.object_column:
            entry["objects"].add(str(row.get(args.object_column, "")).strip())

    conflicts: dict = {}
    if args.name_column:
        by_field: dict = {}
        for row in rows:
            key = kb_id(row.get(args.text_column, ""), args.prefix, args.length)
            if not key:
                continue
            field = str(row.get(args.name_column, "")).strip()
            if not field:
                continue
            by_field.setdefault(field.lower(), {}).setdefault(key, set()).add(
                str(row.get(args.object_column, "")).strip() if args.object_column else "")
        conflicts = {f: ids for f, ids in by_field.items() if len(ids) > 1}

    variants: dict = {}
    by_print: dict = {}
    for key, entry in definitions.items():
        by_print.setdefault(fingerprint(entry["definition"]), set()).add(key)
    variants = {p: ids for p, ids in by_print.items() if len(ids) > 1 and p}

    total = len(rows)
    print(f"{total} row(s), {len(definitions)} distinct definition(s)"
          f"{f', {blank} with no text' if blank else ''}")
    if definitions:
        used = total - blank
        print(f"reuse: {used} slot(s) over {len(definitions)} text(s) "
              f"({used / len(definitions):.1f} uses each)")
        top = sorted(definitions.items(), key=lambda kv: -kv[1]["uses"])[:10]
        print("\nmost reused definitions")
        for key, entry in top:
            if entry["uses"] < 2:
                break
            text = entry["definition"][:76] + ("..." if len(entry["definition"]) > 76 else "")
            print(f"  {key}  {entry['uses']:>5} uses  {text}")

    if args.name_column:
        print(f"\nconflicts: {len(conflicts)} field name(s) with more than one definition")
        for field, ids in sorted(conflicts.items(), key=lambda kv: -len(kv[1]))[:20]:
            print(f"  {field}  ({len(ids)} readings)")
            for key, objects in sorted(ids.items()):
                text = definitions[key]["definition"][:68]
                where = ", ".join(sorted(o for o in objects if o))[:60]
                print(f"    {key}  {text}{'...' if len(definitions[key]['definition']) > 68 else ''}"
                      f"{f'   [{where}]' if where else ''}")
        if len(conflicts) > 20:
            print(f"  ... and {len(conflicts) - 20} more")

    print(f"\nvariants: {len(variants)} wording(s) that differ only in punctuation or case")
    for pattern, ids in sorted(variants.items(), key=lambda kv: -len(kv[1]))[:10]:
        print(f"  {len(ids)} ids share the same words:")
        for key in sorted(ids):
            print(f"    {key}  {definitions[key]['definition'][:72]}")

    if args.out_dir:
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        with open(out_dir / "kb_definitions.csv", "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["kb_id", "definition", "uses", "fields", "objects"])
            for key, entry in sorted(definitions.items(), key=lambda kv: -kv[1]["uses"]):
                writer.writerow([key, entry["definition"], entry["uses"],
                                 ";".join(sorted(f for f in entry["fields"] if f)),
                                 ";".join(sorted(o for o in entry["objects"] if o))])
        with open(out_dir / "kb_conflicts.csv", "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["field", "kb_id", "definition", "objects"])
            for field, ids in sorted(conflicts.items()):
                for key, objects in sorted(ids.items()):
                    writer.writerow([field, key, definitions[key]["definition"],
                                     ";".join(sorted(o for o in objects if o))])
        with open(out_dir / "kb_variants.csv", "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["words", "kb_id", "definition", "uses"])
            for pattern, ids in sorted(variants.items()):
                for key in sorted(ids):
                    writer.writerow([pattern, key, definitions[key]["definition"],
                                     definitions[key]["uses"]])
        print(f"\nwrote kb_definitions.csv, kb_conflicts.csv, kb_variants.csv -> {out_dir}")

    return 1 if conflicts else 0


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--prefix", default=PREFIX)
    shared.add_argument("--length", type=int, default=LENGTH)
    table = argparse.ArgumentParser(add_help=False, parents=[shared])
    table.add_argument("--csv", required=True)
    table.add_argument("--text-column", required=True)

    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("id", parents=[shared])
    p.add_argument("text", nargs="+")
    p = sub.add_parser("assign", parents=[table])
    p.add_argument("--out")
    p.add_argument("--id-column", default="kb_id")
    p.add_argument("--force", action="store_true", help="recompute an existing id column")
    p = sub.add_parser("report", parents=[table])
    p.add_argument("--name-column")
    p.add_argument("--object-column")
    p.add_argument("--out-dir")

    args = ap.parse_args(argv)
    if args.length < 6 or args.length > 64:
        raise SystemExit("--length must be between 6 and 64 hex characters.")
    return {"id": cmd_id, "assign": cmd_assign, "report": cmd_report}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
