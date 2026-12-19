#!/usr/bin/env python3
"""delta_to_contract.py - turn a Delta table schema into a schema-contract contract.

Answers "the target table already defines the shape; will this file land in it cleanly?". Accepts
any of:
    - a Spark StructType JSON ({"type": "struct", "fields": [...]}), e.g. `df.schema.json()`
    - an object holding "schemaString" (the Delta log metaData action)
    - a _delta_log/<version>.json commit file (newline-delimited); the last metaData wins

Usage:
    python databricks/delta_to_contract.py --schema-json <file> --out <name>.contract.json [--name <feed>]

Type mapping: byte/short/integer/long -> int; decimal(p,s) -> decimal(p,s); float/double -> decimal
with no precision; boolean -> bool; date -> date %Y-%m-%d; timestamp/timestamp_ntz -> timestamp
iso8601; string -> str; char(n)/varchar(n) -> str max_length n; array/map/struct/binary -> str
(flagged "complex"). Delta nullability is carried over, so a NOT NULL column becomes required.

Exit codes: 0 written, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import schema_contract as sc  # noqa: E402

DEC = re.compile(r"^decimal\((\d+),\s*(\d+)\)$")
LEN = re.compile(r"^(?:var)?char\((\d+)\)$")


def map_type(t) -> dict:
    if isinstance(t, dict):
        return {"type": "str", "max_length": None, "complex": t.get("type", "complex")}
    t = str(t).strip().lower()
    m = DEC.match(t)
    if m:
        return {"type": "decimal", "precision": int(m.group(1)), "scale": int(m.group(2))}
    if t in ("byte", "short", "integer", "long"):
        return {"type": "int"}
    if t in ("float", "double"):
        return {"type": "decimal", "precision": None, "scale": None}
    if t == "boolean":
        return {"type": "bool"}
    if t == "date":
        return {"type": "date", "format": "%Y-%m-%d"}
    if t in ("timestamp", "timestamp_ntz"):
        return {"type": "timestamp", "format": "iso8601"}
    m = LEN.match(t)
    if m:
        return {"type": "str", "max_length": int(m.group(1))}
    if t == "string":
        return {"type": "str", "max_length": None}
    return {"type": "str", "max_length": None, "complex": t}


def read_schema(path: Path) -> dict:
    text = path.read_text(encoding="utf-8-sig")
    try:
        doc = json.loads(text)
        docs = [doc]
    except ValueError:
        docs = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
    schema = None
    for d in docs:
        if d.get("type") == "struct":
            schema = d
        elif "schemaString" in d:
            schema = json.loads(d["schemaString"])
        elif "metaData" in d:
            schema = json.loads(d["metaData"]["schemaString"])
    if not schema or not isinstance(schema.get("fields"), list):
        raise sc.InputError(f"{path}: no struct schema, schemaString or metaData action found.")
    return schema


def convert(schema: dict, name: str) -> dict:
    cols = [{"name": f["name"], **map_type(f["type"]), "nullable": bool(f.get("nullable", True))}
            for f in schema["fields"]]
    return sc.new_contract(name, cols, None, None, {"kind": "delta"})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--schema-json", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--name")
    a = ap.parse_args(argv)
    path = Path(a.schema_json)
    try:
        if not path.is_file():
            raise sc.InputError(f"--schema-json {path} not found.")
        contract = convert(read_schema(path), a.name or path.stem)
    except (sc.InputError, ValueError, KeyError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2
    sc.write(a.out, json.dumps(contract, indent=1) + "\n")
    print(f"wrote {a.out}: {len(contract['columns'])} columns")
    return 0


if __name__ == "__main__":
    sys.exit(main())
