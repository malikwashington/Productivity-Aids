#!/usr/bin/env python3
"""report_pin.py - pin report and view definitions by content hash, then detect drift.

Answers "is this report still the report we signed off?": a sha256 per deployed object, a sha256 per
report SQL, and a certification hash over both. When an upstream view changes, the report that reads
it loses its certification automatically - you learn it from a pin check in CI, not from a user
noticing the numbers moved.

    certified_sha256 = sha256(sql_sha256 + objects_sha256)

so certification binds a report to the exact definitions it was tested against. Re-certifying is
explicit and dated; nothing re-certifies itself.

Usage:
    python report_pin.py pin     --sql-dir <dir> [--reports <defs.json>] [--pins pins.json] [options]
    python report_pin.py verify  --sql-dir <dir> [--reports <defs.json>] [--pins pins.json] [options]
    python report_pin.py certify --report RPT-001 [--report ...] [--pins pins.json] [--by NAME]
    python report_pin.py show    [--pins pins.json] [--report RPT-001]

Inputs:
    --sql-dir      one .sql file per deployed object; the object id is the file stem
                   ("<catalog>.<schema>.<view>.sql" -> object "<catalog>.<schema>.<view>").
                   Repeatable, so a report may read objects harvested from several places.
    --reports      report definitions JSON (see report-pin.example.json): each report gives its
                   template `sql` file and the `objects` it reads. Optional: without it only
                   objects are pinned.
    --pins         the pin file to write / read (default: pins.json beside the definitions)
    --normalize    raw | text | ast   (default: text)
                     raw  - exact bytes. Any reformat is drift.
                     text - comments stripped, whitespace collapsed, trailing ; dropped. A reformat
                            is not drift; a changed literal, column or join is.
                     ast  - sqlglot canonical form (needs sqlglot, and parseable SQL). Alias and
                            layout changes are not drift; anything the parser sees is.
    --dialect      sqlglot read dialect for --normalize ast (default: databricks)

Outputs:
    pins.json      objects (hash, source file, pinned_at) and reports (sql_sha256, objects_sha256,
                   certified_sha256, certified_at / certified_by, status)
    verify prints one line per object and report:
                   ok | changed | missing | new | LOST CERTIFIED | UNCERTIFIED

Exit codes: 0 clean, 1 drift found (verify), 2 bad input.
Requires sqlglot only for --normalize ast.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path

PINS_VERSION = "0.1.0"
WS = re.compile(r"\s+")


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def strip_comments(sql: str) -> str:
    """Remove -- and /* */ comments without touching comment-like text inside string literals."""
    out, i, n = [], 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == "\\" and quote == "'" and i + 1 < n:
                    out.append(sql[i + 1])
                    i += 2
                    continue
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:   # doubled quote inside the literal
                        out.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
            out.append("\n")
            continue
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            i = n if end == -1 else end + 2
            out.append(" ")
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def canonical(sql: str, mode: str, dialect: str) -> str:
    if mode == "raw":
        return sql
    if mode == "ast":
        try:
            import sqlglot
        except ImportError:
            raise SystemExit("--normalize ast needs sqlglot. Run: python -m pip install --user sqlglot")
        try:
            trees = [t for t in sqlglot.parse(sql, read=dialect) if t is not None]
        except sqlglot.errors.SqlglotError as e:
            first = str(e).splitlines()[0][:160] if str(e) else "syntax error"
            raise SystemExit(f"--normalize ast could not parse the SQL ({first}). Use --normalize text.")
        return "\n".join(t.sql(dialect=dialect) for t in trees)
    text = strip_comments(sql)
    return WS.sub(" ", text).strip().rstrip(";").strip()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hash_file(path: Path, mode: str, dialect: str) -> str:
    if mode == "raw":
        return hashlib.sha256(path.read_bytes()).hexdigest()
    return sha256_text(canonical(path.read_text(encoding="utf-8", errors="replace"), mode, dialect))


def collect_objects(sql_dirs, mode: str, dialect: str) -> dict:
    found = {}
    for folder in sql_dirs:
        root = Path(folder)
        if not root.is_dir():
            raise SystemExit(f"--sql-dir {folder} is not a folder.")
        for path in sorted(root.rglob("*.sql")):
            object_id = path.stem.lower()
            if object_id in found:
                raise SystemExit(f"object {object_id} appears twice: {found[object_id]['source']} and {path}")
            found[object_id] = {"sha256": hash_file(path, mode, dialect), "source": str(path)}
    return found


def objects_hash(object_ids, objects: dict) -> tuple:
    """One hash over the objects a report reads; a missing object is reported, never silently skipped."""
    lines, missing = [], []
    for object_id in sorted({o.lower() for o in object_ids}):
        entry = objects.get(object_id)
        if entry is None:
            missing.append(object_id)
        else:
            lines.append(f"{object_id}:{entry['sha256']}")
    return sha256_text("\n".join(lines)), tuple(missing)


def load_json(path: Path, what: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except OSError as e:
        raise SystemExit(f"{what} {path} could not be read ({e}).")
    except ValueError as e:
        raise SystemExit(f"{what} {path} is not valid JSON ({e}).")


def read_reports(path) -> list:
    if path is None:
        return []
    data = load_json(Path(path), "report definitions")
    reports = data.get("reports")
    if not isinstance(reports, list):
        raise SystemExit("report definitions need a top-level \"reports\" list.")
    for report in reports:
        if not report.get("id"):
            raise SystemExit("every report needs an \"id\".")
        if not report.get("objects"):
            raise SystemExit(f"report {report['id']} needs the \"objects\" it reads.")
    return reports


def build(sql_dirs, reports, mode, dialect, base: Path, old: dict) -> dict:
    objects = collect_objects(sql_dirs, mode, dialect)
    stamp = now()
    for object_id, entry in objects.items():
        was = (old.get("objects") or {}).get(object_id)
        entry["pinned_at"] = was["pinned_at"] if was and was.get("sha256") == entry["sha256"] else stamp
    pinned_reports = {}
    for report in reports:
        report_id = report["id"]
        sql_path = report.get("sql")
        sql_hash = None
        if sql_path:
            resolved = (base / sql_path) if not os.path.isabs(sql_path) else Path(sql_path)
            if not resolved.is_file():
                raise SystemExit(f"report {report_id}: sql file {resolved} not found.")
            sql_hash = hash_file(resolved, mode, dialect)
        obj_hash, missing = objects_hash(report["objects"], objects)
        was = (old.get("reports") or {}).get(report_id, {})
        # A status in the definitions file is a claim, not a certification: certified needs the
        # pin file's certified_sha256, which only `certify` writes.
        claimed = report.get("status", was.get("status", "draft"))
        has_cert = bool(was.get("certified_sha256"))
        status = "certified" if has_cert else ("draft" if claimed == "certified" else claimed)
        entry = {
            "sql_sha256": sql_hash,
            "objects_sha256": obj_hash,
            "objects": sorted({o.lower() for o in report["objects"]}),
            "status": status,
            "certified_sha256": was.get("certified_sha256"),
            "certified_at": was.get("certified_at"),
            "certified_by": was.get("certified_by"),
        }
        if claimed == "certified" and not has_cert:
            entry["uncertified_claim"] = True
        if missing:
            entry["missing_objects"] = list(missing)
        pinned_reports[report_id] = entry
    return {
        "pins_version": PINS_VERSION,
        "generated_at": stamp,
        "normalize": mode,
        "dialect": dialect if mode == "ast" else None,
        "objects": objects,
        "reports": pinned_reports,
    }


def certification(entry: dict) -> str:
    return sha256_text(f"{entry.get('sql_sha256') or ''}{entry.get('objects_sha256') or ''}")


def cmd_pin(args) -> int:
    base = Path(args.reports).resolve().parent if args.reports else Path.cwd()
    pins_path = Path(args.pins) if args.pins else base / "pins.json"
    old = load_json(pins_path, "pins") if pins_path.is_file() else {}
    fresh = build(args.sql_dir, read_reports(args.reports), args.normalize, args.dialect, base, old)
    for report_id, entry in fresh["reports"].items():
        if entry.pop("uncertified_claim", None):
            print(f"{report_id}  uncertified (status claimed in definitions, no certification)")
    # A pin run never grants certification; it only carries forward one that still holds.
    for report_id, entry in fresh["reports"].items():
        if entry.get("certified_sha256") and entry["certified_sha256"] != certification(entry):
            entry["certified_sha256"] = None
            entry["certified_at"] = None
            entry["certified_by"] = None
            entry["status"] = "draft"
            entry["decertified_at"] = fresh["generated_at"]
            print(f"LOST CERTIFIED  {report_id}  its definitions changed since certification")
    pins_path.parent.mkdir(parents=True, exist_ok=True)
    pins_path.write_text(json.dumps(fresh, indent=2) + "\n", encoding="utf-8")
    print(f"pinned {len(fresh['objects'])} object(s), {len(fresh['reports'])} report(s) -> {pins_path}")
    return 0


def cmd_verify(args) -> int:
    base = Path(args.reports).resolve().parent if args.reports else Path.cwd()
    pins_path = Path(args.pins) if args.pins else base / "pins.json"
    if not pins_path.is_file():
        raise SystemExit(f"no pin file at {pins_path}; run `report_pin.py pin` first.")
    old = load_json(pins_path, "pins")
    mode = args.normalize or old.get("normalize", "text")
    dialect = args.dialect or old.get("dialect") or "databricks"
    fresh = build(args.sql_dir, read_reports(args.reports), mode, dialect, base, old)
    drift = 0

    old_objects, new_objects = old.get("objects") or {}, fresh["objects"]
    for object_id in sorted(set(old_objects) | set(new_objects)):
        was, is_ = old_objects.get(object_id), new_objects.get(object_id)
        if was is None:
            print(f"new        object  {object_id}")
            drift += 1
        elif is_ is None:
            print(f"MISSING    object  {object_id}  pinned from {was.get('source')}")
            drift += 1
        elif was.get("sha256") != is_["sha256"]:
            print(f"CHANGED    object  {object_id}  {was['sha256'][:12]} -> {is_['sha256'][:12]}")
            drift += 1

    old_reports, new_reports = old.get("reports") or {}, fresh["reports"]
    for report_id in sorted(set(old_reports) | set(new_reports)):
        was, is_ = old_reports.get(report_id), new_reports.get(report_id)
        if was is None:
            print(f"new        report  {report_id}")
            drift += 1
            continue
        if is_ is None:
            print(f"MISSING    report  {report_id}  no longer in the definitions")
            drift += 1
            continue
        if is_.get("missing_objects"):
            print(f"MISSING    report  {report_id}  reads un-harvested object(s): "
                  f"{', '.join(is_['missing_objects'])}")
            drift += 1
        if was.get("sql_sha256") != is_["sql_sha256"]:
            print(f"CHANGED    report  {report_id}  its SQL changed")
            drift += 1
        if was.get("objects_sha256") != is_["objects_sha256"]:
            print(f"CHANGED    report  {report_id}  an object it reads changed")
            drift += 1
        if is_.get("uncertified_claim"):
            print(f"UNCERTIFIED  {report_id}  uncertified (status claimed in definitions, no certification)")
            drift += 1
        if was.get("certified_sha256"):
            if was["certified_sha256"] != certification(is_):
                print(f"LOST CERTIFIED  {report_id}  certified {was.get('certified_at')} "
                      f"by {was.get('certified_by') or 'unknown'}; re-test and re-certify")
                drift += 1

    if drift:
        print(f"\n{drift} difference(s) from {pins_path}. Re-pin once each change is understood.")
        return 1
    print(f"clean: {len(new_objects)} object(s), {len(new_reports)} report(s) match {pins_path}")
    return 0


def cmd_certify(args) -> int:
    pins_path = Path(args.pins) if args.pins else Path.cwd() / "pins.json"
    if not pins_path.is_file():
        raise SystemExit(f"no pin file at {pins_path}; run `report_pin.py pin` first.")
    pins = load_json(pins_path, "pins")
    reports = pins.get("reports") or {}
    stamp = now()
    for report_id in args.report:
        entry = reports.get(report_id)
        if entry is None:
            raise SystemExit(f"report {report_id} is not in {pins_path}.")
        if entry.get("missing_objects"):
            raise SystemExit(f"report {report_id} reads un-harvested object(s) "
                             f"({', '.join(entry['missing_objects'])}); pin them before certifying.")
        entry["certified_sha256"] = certification(entry)
        entry["certified_at"] = stamp
        entry["certified_by"] = args.by
        entry["status"] = "certified"
        entry.pop("decertified_at", None)
        print(f"certified  {report_id}  {entry['certified_sha256'][:12]}  by {args.by or 'unknown'}")
    pins_path.write_text(json.dumps(pins, indent=2) + "\n", encoding="utf-8")
    return 0


def cmd_show(args) -> int:
    pins_path = Path(args.pins) if args.pins else Path.cwd() / "pins.json"
    if not pins_path.is_file():
        raise SystemExit(f"no pin file at {pins_path}.")
    pins = load_json(pins_path, "pins")
    print(f"{pins_path}  pinned {pins.get('generated_at')}  normalize={pins.get('normalize')}")
    for report_id, entry in sorted((pins.get("reports") or {}).items()):
        if args.report and report_id != args.report:
            continue
        held = entry.get("certified_sha256")
        if held and held == certification(entry):
            mark = "certified"
        elif held:
            mark = "LOST CERTIFIED"
        elif entry.get("status") == "certified":
            mark = "uncertified (status claimed, no certification)"
        else:
            mark = entry.get("status", "draft")
        print(f"\n{report_id}  [{mark}]")
        print(f"  sql      {(entry.get('sql_sha256') or '-')[:16]}")
        print(f"  objects  {(entry.get('objects_sha256') or '-')[:16]}  ({len(entry.get('objects') or [])})")
        if entry.get("certified_sha256"):
            print(f"  cert     {entry['certified_sha256'][:16]}  {entry.get('certified_at')} "
                  f"by {entry.get('certified_by') or 'unknown'}")
        for object_id in entry.get("objects") or []:
            known = (pins.get("objects") or {}).get(object_id)
            print(f"    - {object_id}  {known['sha256'][:12] if known else 'NOT PINNED'}")
    if not args.report:
        loose = set(pins.get("objects") or {}) - {
            o for e in (pins.get("reports") or {}).values() for o in (e.get("objects") or [])}
        if loose:
            print(f"\nobjects no report reads ({len(loose)}): {', '.join(sorted(loose))}")
    return 0


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    for name in ("pin", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sql-dir", action="append", required=True)
        p.add_argument("--reports")
        p.add_argument("--pins")
        p.add_argument("--normalize", choices=("raw", "text", "ast"),
                       default="text" if name == "pin" else None)
        p.add_argument("--dialect", default="databricks" if name == "pin" else None)

    p = sub.add_parser("certify")
    p.add_argument("--report", action="append", required=True)
    p.add_argument("--pins")
    p.add_argument("--by", help="who signed off (recorded in the pin file)")

    p = sub.add_parser("show")
    p.add_argument("--pins")
    p.add_argument("--report")

    args = ap.parse_args(argv)
    return {"pin": cmd_pin, "verify": cmd_verify, "certify": cmd_certify, "show": cmd_show}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
