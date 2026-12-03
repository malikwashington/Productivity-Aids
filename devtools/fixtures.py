"""Build test fixtures from real data, and detect when they change.

`subset_sqlite` copies a database's whole schema and only the rows a test needs, so a
fixture keeps the production schema (indexes, views, triggers, virtual tables) without
carrying the production data. `write_manifest` records the sha256 and size of every
fixture file; `verify_manifest` checks them, so a fixture edited by hand, or regenerated
from data that moved, fails a test instead of quietly changing what the suite proves.

Where the data a test needs is the output of your own pipeline, prefer building it in
the test by running the real pipeline on a small input (a `make_corpus(tmp, specs)`
helper that writes the inputs and calls the real extractor, checker and loader) over
committing its output. A committed copy drifts as soon as the pipeline changes; one
built per run cannot. Commit files, with a manifest, only for inputs you do not produce.

    python3 -m devtools.fixtures subset SRC DST --where 'orders=id IN (1, 2)' --where 'customers=1'
    python3 -m devtools.fixtures manifest DIR [--out DIR/MANIFEST.json]
    python3 -m devtools.fixtures verify DIR/MANIFEST.json [--check-extra]

Exit 0 on success, 1 when verification finds a problem, 2 on bad arguments.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

__all__ = ["subset_sqlite", "write_manifest", "verify_manifest", "file_sha256"]

MANIFEST_NAME = "MANIFEST.json"
CHUNK = 1 << 20


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _shadow_tables(db: sqlite3.Connection) -> set[str]:
    """Tables a virtual table (FTS5, R*Tree) created for itself. Their CREATE statements
    are in the schema, but replaying them fails ("table already exists") because the
    virtual table's own CREATE has already made them."""
    try:
        return {row[1] for row in db.execute("PRAGMA table_list") if row[2] == "shadow"}
    except sqlite3.DatabaseError:       # SQLite before 3.37: no table_list
        virtual = [name for name, sql in db.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND sql IS NOT NULL")
            if sql.lstrip().upper().startswith("CREATE VIRTUAL")]
        return {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                for v in virtual if name.startswith(v + "_")}


def _copy_rows(source: sqlite3.Connection, target: sqlite3.Connection, table: str, where) -> int:
    clause, params = (where, ()) if isinstance(where, str) else where
    # table_xinfo's hidden 0 is an ordinary column; generated columns and a virtual
    # table's hidden columns cannot be inserted into.
    columns = [row[1] for row in source.execute(f"PRAGMA table_xinfo({_quote(table)})") if row[6] == 0]
    names = [_quote(c) for c in columns]
    # The rowid is copied too: an external-content FTS index or another table may refer
    # to it, and a fresh insert would renumber it.
    if "rowid" not in {c.lower() for c in columns}:
        try:
            source.execute(f"SELECT rowid FROM {_quote(table)} LIMIT 0")
            names.insert(0, "rowid")
        except sqlite3.OperationalError:    # WITHOUT ROWID
            pass
    select = f"SELECT {', '.join(names)} FROM {_quote(table)} WHERE {clause}"
    insert = (f"INSERT INTO {_quote(table)} ({', '.join(names)}) "
              f"VALUES ({', '.join('?' for _ in names)})")
    count = 0
    for row in source.execute(select, tuple(params)):
        target.execute(insert, row)
        count += 1
    return count


def subset_sqlite(src, dst, where_by_table: dict) -> dict:
    """Write to `dst` a database with all of `src`'s schema and, for each table named in
    `where_by_table`, the rows its WHERE clause selects. Other tables are created empty.
    Returns the number of rows copied per table.

    A clause is SQL text (`"id IN (1, 2)"`, or `"1"` for every row) or a (text, params)
    pair. The clauses run against `src`, so a subquery can pick the rows that other
    selected rows refer to: `{"customers": "id IN (SELECT customer_id FROM orders WHERE
    id IN (1, 2))"}`.

    `src` is opened read-only and read in one transaction, so a writer cannot change it
    halfway through. Tables are created first, then indexes and views, then the rows,
    then triggers: a trigger that existed during the copy would fire on every row
    inserted. `dst` is built in a temporary file beside it and renamed into place, so it
    is either the old file or the complete new one."""
    src, dst = Path(src), Path(dst)
    if not src.is_file():
        raise FileNotFoundError(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    counts = {}
    with closing(sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True)) as source:
        source.execute("BEGIN")
        shadow = _shadow_tables(source)
        # sqlite_master, not sqlite_schema: the newer name needs SQLite 3.33.
        schema = [(kind, name, sql) for kind, name, sql in source.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' "
            "ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'trigger' THEN 2 ELSE 1 END, rowid")
            if name not in shadow]
        tables = {name for kind, name, _ in schema if kind == "table"}
        unknown = sorted(set(where_by_table) - tables)
        if unknown:
            raise ValueError(f"not tables of {src}: {', '.join(unknown)}")

        fd, staged = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=dst.parent)
        os.close(fd)
        try:
            with closing(sqlite3.connect(staged)) as target:
                with target:
                    for kind, _, sql in schema:
                        if kind != "trigger":
                            target.execute(sql)
                    for table, where in where_by_table.items():
                        counts[table] = _copy_rows(source, target, table, where)
                    for kind, _, sql in schema:
                        if kind == "trigger":
                            target.execute(sql)
            os.replace(staged, dst)
        except BaseException:
            Path(staged).unlink(missing_ok=True)
            raise
    return counts


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _listing(base: Path, files=None, exclude=()) -> dict:
    skip = {(base / e).resolve() for e in exclude}
    if files is None:
        files = (p for p in base.rglob("*") if p.is_file())
    out = {}
    for path in files:
        path = Path(path).resolve()
        if path in skip:
            continue
        try:
            key = path.relative_to(base.resolve()).as_posix()
        except ValueError:
            raise ValueError(f"{path} is not under {base}") from None
        out[key] = path
    return out


def write_manifest(source, out=None, *, exclude=()) -> Path:
    """Write a JSON manifest, `{relative path: {"sha256": ..., "size": ...}}`, and return
    its path.

    `source` is a directory (every file under it is listed, paths relative to it, and
    `out` defaults to `source/MANIFEST.json`) or a list of files (paths relative to the
    manifest's folder, and `out` is required). The manifest never lists itself; `exclude`
    names further paths, relative to the base, to leave out (a file the build rewrites
    every time, such as a run record)."""
    if isinstance(source, (str, os.PathLike)) and Path(source).is_dir():
        base = Path(source)
        out = Path(out) if out is not None else base / MANIFEST_NAME
        files = None
    else:
        if out is None:
            raise ValueError("out is required when source is a list of files")
        out = Path(out)
        base, files = out.parent, [Path(f) for f in source]
    out_rel = os.path.relpath(out.resolve(), base.resolve())
    listing = _listing(base, files, (*exclude, out_rel))
    entries = {key: {"sha256": file_sha256(path), "size": path.stat().st_size}
               for key, path in sorted(listing.items())}
    text = json.dumps(entries, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, staged = tempfile.mkstemp(prefix=f".{out.name}.", suffix=".tmp", dir=out.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(staged, out)
    return out


def verify_manifest(manifest, base=None, *, check_extra: bool = False, exclude=()) -> list[str]:
    """Problems found comparing the files under `base` (default: the manifest's folder)
    with `manifest`; an empty list means they match. Each problem is one line:
    `missing PATH`, `changed PATH (sha256)`, `changed PATH (size)`, or, with
    `check_extra`, `unlisted PATH` for a file under `base` the manifest does not name."""
    manifest = Path(manifest)
    base = Path(base) if base is not None else manifest.parent
    with open(manifest, encoding="utf-8") as fh:
        entries = json.load(fh)
    if not isinstance(entries, dict):
        raise ValueError(f"{manifest}: not a JSON object")
    problems = []
    for key, entry in sorted(entries.items()):
        path = base / key
        if not path.is_file():
            problems.append(f"missing {key}")
        elif path.stat().st_size != entry.get("size"):
            problems.append(f"changed {key} (size)")
        elif file_sha256(path) != entry.get("sha256"):
            problems.append(f"changed {key} (sha256)")
    if check_extra:
        out_rel = os.path.relpath(manifest.resolve(), base.resolve())
        for key in sorted(set(_listing(base, None, (*exclude, out_rel))) - set(entries)):
            problems.append(f"unlisted {key}")
    return problems


def _where(text: str):
    table, sep, clause = text.partition("=")
    if not sep or not table.strip() or not clause.strip():
        raise argparse.ArgumentTypeError(f"expected TABLE=CLAUSE, got {text!r}")
    return table.strip(), clause


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    subset = sub.add_parser("subset", help="copy the schema and selected rows of a SQLite database")
    subset.add_argument("src")
    subset.add_argument("dst")
    subset.add_argument("--where", type=_where, action="append", default=[], metavar="TABLE=CLAUSE",
                        help="rows of TABLE to copy (repeatable); unnamed tables are created empty")
    make = sub.add_parser("manifest", help="write the sha256 and size of every file under DIR")
    make.add_argument("dir")
    make.add_argument("--out", help=f"default: DIR/{MANIFEST_NAME}")
    make.add_argument("--exclude", action="append", default=[], metavar="PATH")
    check = sub.add_parser("verify", help="exit 1 unless the files match the manifest")
    check.add_argument("manifest")
    check.add_argument("--base", help="default: the manifest's folder")
    check.add_argument("--check-extra", action="store_true", help="also fail on files the manifest does not list")
    check.add_argument("--exclude", action="append", default=[], metavar="PATH")
    args = parser.parse_args(argv)

    if args.command == "subset":
        counts = subset_sqlite(args.src, args.dst, dict(args.where))
        for table, count in counts.items():
            print(f"{table}: {count} rows")
        return 0
    if args.command == "manifest":
        if not Path(args.dir).is_dir():
            parser.error(f"not a folder: {args.dir}")
        print(write_manifest(args.dir, args.out, exclude=args.exclude))
        return 0
    problems = verify_manifest(args.manifest, args.base, check_extra=args.check_extra, exclude=args.exclude)
    for line in problems:
        print(line)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
