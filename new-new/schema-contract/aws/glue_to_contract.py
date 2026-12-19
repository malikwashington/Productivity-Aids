#!/usr/bin/env python3
"""glue_to_contract.py - turn an AWS Glue table definition into a schema-contract contract.

Answers "the catalog already says what this feed looks like; can I verify landed files against that
instead of re-inferring it?". Reads the JSON printed by the approved CLI, so no SDK is needed:

    aws glue get-table --database-name <database> --name <table> > table.json

Usage:
    python aws/glue_to_contract.py --table-json table.json --out <name>.contract.json [--name <feed>]

Type mapping: tinyint/smallint/int/integer/bigint -> int; decimal(p,s) -> decimal(p,s);
float/double -> decimal with no precision; boolean -> bool; date -> date %Y-%m-%d;
timestamp -> timestamp iso8601; string/varchar(n)/char(n) -> str (max_length n);
array/map/struct/binary -> str (flagged "complex"). Glue carries no nullability, so every column is
nullable: tighten the contract by hand. Partition keys are listed but marked "partition": true,
because they live in the path, not the file.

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


def map_type(glue_type: str) -> dict:
    t = (glue_type or "").strip().lower()
    m = DEC.match(t)
    if m:
        return {"type": "decimal", "precision": int(m.group(1)), "scale": int(m.group(2))}
    if t in ("tinyint", "smallint", "int", "integer", "bigint"):
        return {"type": "int"}
    if t in ("float", "double", "decimal"):
        return {"type": "decimal", "precision": None, "scale": None}
    if t == "boolean":
        return {"type": "bool"}
    if t == "date":
        return {"type": "date", "format": "%Y-%m-%d"}
    if t == "timestamp":
        return {"type": "timestamp", "format": "iso8601"}
    m = LEN.match(t)
    if m:
        return {"type": "str", "max_length": int(m.group(1))}
    if t == "string":
        return {"type": "str", "max_length": None}
    return {"type": "str", "max_length": None, "complex": glue_type}


def convert(doc: dict, name=None) -> dict:
    table = doc.get("Table", doc)
    sd = table.get("StorageDescriptor") or {}
    if not sd.get("Columns"):
        raise sc.InputError("no StorageDescriptor.Columns: is this `aws glue get-table` output?")
    params = (sd.get("SerdeInfo") or {}).get("Parameters") or {}
    tparams = table.get("Parameters") or {}
    delim = params.get("field.delim") or params.get("separatorChar") or ","
    fmt = {"encoding": params.get("serialization.encoding", "utf-8").lower(), "bom": False, "delimiter": delim,
           "header": str(tparams.get("skip.header.line.count", "0")) != "0",
           "quotechar": params.get("quoteChar", '"')}
    cols = []
    for c in sd["Columns"]:
        col = {"name": c["Name"], **map_type(c.get("Type")), "nullable": True}
        if c.get("Comment"):
            col["comment"] = c["Comment"]
        cols.append(col)
    for c in table.get("PartitionKeys") or []:
        cols.append({"name": c["Name"], **map_type(c.get("Type")), "nullable": True, "partition": True})
    contract = sc.new_contract(name or table.get("Name") or "table", [c for c in cols if not c.get("partition")],
                               fmt, None, {"kind": "glue", "database": table.get("DatabaseName"),
                                           "table": table.get("Name")})
    contract["partition_keys"] = [c for c in cols if c.get("partition")]
    return contract


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--table-json", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--name")
    a = ap.parse_args(argv)
    try:
        contract = convert(sc.load_json(a.table_json, "--table-json"), a.name)
    except sc.InputError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2
    sc.write(a.out, json.dumps(contract, indent=1) + "\n")
    print(f"wrote {a.out}: {len(contract['columns'])} columns, {len(contract['partition_keys'])} partition key(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
