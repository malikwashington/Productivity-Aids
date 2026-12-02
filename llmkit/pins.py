"""Golden outputs that cannot be changed by hand: a pin table and its append-only log.

A pin table maps a key (a fixture name, a document id, a test case) to the digest an
output must have. A check computes the output's digest and compares it with the pin:

    pins, _ = pins.trusted("golden/pins.jsonl", "golden/pin_log.jsonl")
    problem = pins.check(pins, "invoice-17", pins.digest(extract(invoice_17)))

The table is the answer key, so it is trusted only if it is the table the last `pin()`
wrote. `pin()` writes the table first and then appends a line to the log recording the
table's sha256 and row count. `trusted()` refuses a table whose sha256 is not the one on
the log's last line, or whose row count differs from it. A table edited in an editor, by
a merge, or by a script that bypassed `pin()` is refused, and so is a pin that crashed
between the two writes. Either way the fix is a deliberate `pin()` with a note saying why.

The table is JSON Lines, one row per line, sorted by key, keys within a row sorted:

    {"digest": "9f86d0…", "key": "invoice-17"}
    {"digest": {"page": "1b4f0e…", "reading": "ab12c9…"}, "key": "invoice-18", "words": 812}

Every row has a string `key`. `check()` compares against `digest`; a row may carry more
fields (counts, a reader version) for people to read, and `check()` ignores them unless
asked. One row per line keeps a re-pin readable as a git diff.

Each log line is a JSON object with at least `when`, `note`, `rows` and `table_sha256`,
plus `added`, `changed`, `removed` and the git state before the pin.

CLI, for CI:

    python3 -m llmkit.pins verify TABLE LOG [--jsonl OTHER.jsonl ...]
    python3 -m llmkit.pins show TABLE LOG

`verify` exits 1 unless the table is trusted and every line of LOG (and of each
`--jsonl` file) is a JSON object. A missing table fails: CI that verifies pins expects
some. Writes go through `fsio`, so the table's folder must be a write root.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys

from . import fsio, manifest

__all__ = ["PinsNotTrusted", "PinConflict", "PIN_LOG_KEYS", "digest", "pin", "trusted",
           "check", "parse_table", "log_line_faults", "main"]

PIN_LOG_KEYS = ("when", "note", "rows", "table_sha256")


class PinsNotTrusted(Exception):
    """The pin table cannot be used as the answer key."""


class PinConflict(Exception):
    """pin() would change or drop a pinned row, and replace=True was not given."""


def digest(value) -> str:
    """sha256 hex of `value`. `bytes` are hashed as they are; anything else as canonical
    JSON (sorted keys, no whitespace, UTF-8), so key order and spacing cannot change the
    digest. NaN and infinity are refused: they are not JSON and have no single spelling."""
    if isinstance(value, bytes):
        raw = value
    else:
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                         allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_table(text: str) -> dict:
    """{key: row} from the table's text. PinsNotTrusted if a line is not a JSON object
    with a string key, or a key is listed twice."""
    pins = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as error:
            raise PinsNotTrusted(f"pin table line {number} is not JSON: {str(error)[:120]}") from None
        if not isinstance(row, dict) or not isinstance(row.get("key"), str):
            raise PinsNotTrusted(f"pin table line {number} is not an object with a string key")
        if row["key"] in pins:
            raise PinsNotTrusted(f"key {row['key']!r} is listed twice in the pin table")
        pins[row["key"]] = row
    return pins


def _normalise(rows) -> dict:
    """{key: row} from a mapping of key -> digest-or-row, or an iterable of rows."""
    if isinstance(rows, dict):
        items = []
        for key, value in rows.items():
            row = dict(value) if isinstance(value, dict) else {"digest": value}
            if "key" in row and row["key"] != key:
                raise ValueError(f"row for {key!r} names a different key {row['key']!r}")
            items.append({**row, "key": key})
    else:
        items = [dict(row) for row in rows]
    out = {}
    for row in items:
        key = row.get("key")
        if not isinstance(key, str) or not key:
            raise ValueError(f"every pin row needs a non-empty string key, got {key!r}")
        if key in out:
            raise ValueError(f"key {key!r} is given twice")
        if "digest" not in row:
            raise ValueError(f"row {key!r} has no digest")
        out[key] = row
    return out


def _render(pins: dict) -> str:
    return "".join(json.dumps(pins[key], sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
                   for key in sorted(pins))


def _append_line(path: str, entry: dict) -> None:
    fsio.assert_write_allowed(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with open(path, "a+b") as fh:
        # A torn last line (a crash mid-append) has no newline. Appending straight onto
        # it would fuse the two into one unreadable line, and this pin would never be
        # trusted; starting a fresh line keeps the new entry readable.
        fh.seek(0, os.SEEK_END)
        if fh.tell():
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                line = "\n" + line
        fh.write(line.encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())


def _log_lines(log_path: str) -> list[str]:
    try:
        with open(log_path, encoding="utf-8") as fh:
            return [line for line in fh.read().splitlines() if line.strip()]
    except FileNotFoundError:
        return []
    except ValueError:
        raise PinsNotTrusted(f"the pin log {log_path} is not UTF-8 text") from None


def trusted(table_path: str, log_path: str) -> tuple[dict, str | None]:
    """(pins, table_sha256) once the table is confirmed to be the one the last logged
    pin wrote. `pins` is {key: row}. With neither a table nor a log, ({}, None): nothing
    has been pinned yet. Anything else short of a confirmed table raises PinsNotTrusted."""
    lines = _log_lines(log_path)
    try:
        with open(table_path, "rb") as fh:
            raw = fh.read()
    except FileNotFoundError:
        if lines:
            # Deleting the answer key must not read as "nothing pinned".
            raise PinsNotTrusted(f"the pin log records a table but {table_path} is missing") from None
        return {}, None
    table_sha256 = hashlib.sha256(raw).hexdigest()
    if not lines:
        raise PinsNotTrusted(f"{table_path} has no pin log line; it was not written by pin()")
    try:
        last = json.loads(lines[-1])
    except ValueError:
        raise PinsNotTrusted("the last line of the pin log cannot be read") from None
    if not isinstance(last, dict) or any(key not in last for key in PIN_LOG_KEYS):
        raise PinsNotTrusted("the last line of the pin log is not a complete pin record")
    if last["table_sha256"] != table_sha256:
        raise PinsNotTrusted("the pin table is not the one the last logged pin wrote; "
                             "it was changed without pin()")
    pins = parse_table(raw.decode("utf-8", errors="replace"))
    # bool is an int: a hand-edited `"rows": true` must not stand in for a count of 1.
    if isinstance(last["rows"], bool) or last["rows"] != len(pins):
        raise PinsNotTrusted(f"the pin log records {last['rows']!r} rows, the table has {len(pins)}")
    return pins, table_sha256


def pin(table_path: str, log_path: str, rows, *, note: str, replace: bool = False,
        repo: str | None = None) -> dict:
    """Write `rows` as the whole pin table, then append the log line that makes it
    trusted. Returns that log line.

    `rows` is {key: digest} or {key: row-dict with a "digest"}, or an iterable of row
    dicts each with a "key". A dict value is read as a row, so a dict of several
    digests goes under the row's "digest". `note` says why, and is required.

    Adding keys is always allowed. Changing a pinned row or dropping a key raises
    PinConflict unless replace=True, because either one changes what a check accepts.
    An existing table that is not trusted is refused the same way: it cannot be diffed
    against, so replacing it is a change to every row.

    `repo` is where git state is read (default: the table's folder). It is read before
    the table is written, so a pin made on a clean tree does not record itself as an
    uncommitted change. There is no lock: two pins racing can leave the table and the
    last log line from different pins, and the table is then refused, not mis-trusted."""
    if not isinstance(note, str) or not note.strip():
        raise ValueError("pin() needs a note saying why the table is being written")
    new = _normalise(rows)
    text = _render(new)  # a value that is not JSON fails here, before anything is written
    try:
        old, _ = trusted(table_path, log_path)
    except PinsNotTrusted as refusal:
        if not replace:
            raise PinConflict(f"{refusal}; pass replace=True to replace it on purpose") from None
        old = {}
    changed = sorted(k for k in new.keys() & old.keys() if new[k] != old[k])
    removed = sorted(old.keys() - new.keys())
    if (changed or removed) and not replace:
        raise PinConflict(f"{len(changed)} pinned rows would change and {len(removed)} would be "
                          f"removed (first: {(changed + removed)[0]!r}); pass replace=True to do that on purpose")
    if repo is None:
        # The table's folder may not exist yet on a first pin; git needs one that does.
        repo = os.path.dirname(os.path.abspath(table_path))
        while not os.path.isdir(repo) and os.path.dirname(repo) != repo:
            repo = os.path.dirname(repo)
    git = manifest.git_info(repo)
    # Checked before the table is written, so a log aimed outside the write roots
    # does not leave behind a new table that nothing vouches for.
    fsio.assert_write_allowed(log_path)
    fsio.atomic_write_text(table_path, text)
    entry = {"when": _now(), "note": note.strip(), "rows": len(new),
             "added": len(new.keys() - old.keys()), "changed": len(changed), "removed": len(removed),
             "git": git, "table_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    _append_line(log_path, entry)
    return entry


def check(pins: dict, key: str, got, field: str = "digest") -> str | None:
    """None when `got` equals the pinned `field` of `key`, else a one-line problem.

    `got` is compared as given: a hex string against a string digest, a dict against a
    dict of digests. Pass field= to compare against another column of the row."""
    row = pins.get(key)
    if row is None:
        return f"{key}: not pinned"
    if field not in row:
        return f"{key}: the pinned row has no {field!r}"
    if row[field] == got:
        return None
    return f"{key}: {field} is {_brief(got)}, pinned {_brief(row[field])}"


def _brief(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True)
    return text if len(text) <= 80 else text[:77] + "..."


def log_line_faults(path: str) -> list[str]:
    """One message per line of a JSONL log that is not a JSON object. A blank line
    counts: nothing this module writes leaves one, so it means the file was edited."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except FileNotFoundError:
        return ["the file is missing"]
    faults = []
    for number, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
        try:
            is_object = isinstance(json.loads(line), dict)
        except ValueError:
            is_object = False
        if not is_object:
            faults.append(f"line {number} is not a JSON object")
    return faults


def _verify(args) -> int:
    faults = []
    try:
        pins, sha256 = trusted(args.table, args.log)
    except PinsNotTrusted as refusal:
        faults.append(f"{args.table}: {refusal}")
    else:
        if sha256 is None:
            faults.append(f"{args.table}: there is no pin table")
        else:
            print(f"ok   {args.table}: {len(pins)} rows, the table {args.log} last recorded")
    for path in [args.log, *args.jsonl]:
        found = log_line_faults(path)
        faults += [f"{path}: {fault}" for fault in found]
        if not found:
            print(f"ok   {path}: every line a JSON object")
    for fault in faults:
        print(f"FAIL {fault}")
    return 1 if faults else 0


def _show(args) -> int:
    try:
        pins, sha256 = trusted(args.table, args.log)
    except PinsNotTrusted as refusal:
        print(f"FAIL {args.table}: {refusal}", file=sys.stderr)
        return 1
    for key in sorted(pins):
        print(json.dumps(pins[key], sort_keys=True, ensure_ascii=False))
    lines = _log_lines(args.log)
    print(f"{len(pins)} rows, table sha256 {sha256}", file=sys.stderr)
    if lines:
        print(f"last pin: {lines[-1]}", file=sys.stderr)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m llmkit.pins",
                                     description="Check a pin table against its pin log.")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="exit 1 unless the table is trusted and every log line is a JSON object")
    verify.add_argument("table")
    verify.add_argument("log")
    verify.add_argument("--jsonl", action="append", default=[], metavar="FILE",
                        help="another JSONL log whose every line must be a JSON object (repeatable)")
    show = sub.add_parser("show", help="print the trusted rows, one JSON object per line")
    show.add_argument("table")
    show.add_argument("log")
    args = parser.parse_args(argv)
    return _verify(args) if args.command == "verify" else _show(args)


if __name__ == "__main__":
    sys.exit(main())
