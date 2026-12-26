#!/usr/bin/env python3
"""catalog_diff.py - diff two catalog-harvest folders: structure, definitions and privileges.

Answers "what is actually different between these two environments (or these two points in time)?":
objects present on one side only, columns added / dropped, type and nullability changes, view and
procedure bodies that changed (after report-pin `text` normalisation, so a reformat is not drift),
and privilege deltas. A privilege delta is segregation drift: the same table readable by a different
set of principals in A and B is a finding, not noise.

An env-suffix rewrite map (`--rewrite _dev=_prod`) is applied to every schema / object name and to
every definition body on BOTH sides before comparing, so the expected naming difference between
environments does not drown the real differences.

Usage:
    python catalog_diff.py --a <catalog folder A> --b <catalog folder B> [options]

Inputs:
    --a / --b           folders written by the catalog-harvest module's harvest_*_catalog.py. Read when
                        present: tables.csv, columns.csv, views.csv, functions.csv,
                        select_privileges.csv, grants.csv (grantee, table_schema, table_name,
                        privilege_type - the information_schema.table_privileges shape).
                        A is the source / desired side, B the target.
    --rewrite FROM=TO   name rewrite applied to both sides (repeatable; case-insensitive)
    --config            JSON with "rewrite": {"_dev": "_prod"} and "ignore": ["column_order"]
    --ignore KIND       difference kinds to leave out (repeatable), e.g. column_order
    --out-csv           diffs CSV (default catalog_diff.csv)
    --out-md            Markdown report (default catalog_diff.md)
    --draft-migration   file or folder: write a draft SQL migration that adds the columns present
                        in A and missing in B. A folder gets the next Flyway-style name
                        V<nnnn>__catalog_diff_added_columns.sql, ready for sql-migrate.

Outputs:
    CSV columns: kind, category, object, column, a, b, note
    category is structure | definition | privilege (privilege = segregation drift)

Exit codes: 0 no differences, 1 differences found, 2 bad input.
Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

WS = re.compile(r"\s+")
FIELDS = ["kind", "category", "object", "column", "a", "b", "note"]
CATEGORY = {
    "object_only_in_a": "structure", "object_only_in_b": "structure", "object_type_changed": "structure",
    "column_only_in_a": "structure", "column_only_in_b": "structure", "column_type_changed": "structure",
    "column_nullability_changed": "structure", "column_order": "structure",
    "definition_changed": "definition", "definition_only_in_a": "definition", "definition_only_in_b": "definition",
    "privilege_only_in_a": "privilege", "privilege_only_in_b": "privilege",
}


# --- report-pin `text` normalisation, copied so this module stands alone -------------------------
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
                    if i + 1 < n and sql[i + 1] == quote:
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


def normalise_sql(sql: str) -> str:
    return WS.sub(" ", strip_comments(sql or "")).strip().rstrip(";").strip()


def sha12(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


# --- loading --------------------------------------------------------------------------------------
class Rewriter:
    def __init__(self, pairs):
        self.pairs = [(re.compile(re.escape(f), re.IGNORECASE), t) for f, t in pairs if f]

    def __call__(self, text: str) -> str:
        for pat, to in self.pairs:
            text = pat.sub(to, text)
        return text


def read_csv(folder: Path, name: str) -> list:
    path = folder / name
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if rows and list(rows[0].keys()) == ["note"]:      # harvest writes "note\nno rows" for an empty set
        return []
    return [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in rows]


def col_type(r: dict) -> str:
    t = (r.get("data_type") or "").lower()
    length, prec, scale = r.get("character_maximum_length"), r.get("numeric_precision"), r.get("numeric_scale")
    if length and length not in ("0", "None"):
        return f"{t}({length})"
    if prec and prec not in ("None",) and t in ("numeric", "decimal", "number"):
        return f"{t}({prec},{scale or 0})"
    return t


def truthy(v: str) -> bool:
    return str(v).strip().lower() in ("true", "t", "1", "yes", "y")


def load_catalog(folder: Path, rw: Rewriter) -> dict:
    if not folder.is_dir():
        raise SystemExit(f"catalog folder {folder} not found.")
    obj = lambda s, t: rw(f"{s}.{t}".lower())  # noqa: E731
    cat = {"objects": {}, "columns": {}, "definitions": {}, "privileges": set(), "has_privileges": False}
    for r in read_csv(folder, "tables.csv"):
        cat["objects"][obj(r["table_schema"], r["table_name"])] = (r.get("table_type") or "").upper()
    for r in read_csv(folder, "columns.csv"):
        key = obj(r["table_schema"], r["table_name"])
        cat["objects"].setdefault(key, "")
        cat["columns"][(key, r["column_name"].lower())] = {
            "type": col_type(r), "nullable": (r.get("is_nullable") or "").upper() in ("YES", "Y", "TRUE"),
            "ordinal": int(r["ordinal_position"]) if (r.get("ordinal_position") or "").isdigit() else None,
        }
    for r in read_csv(folder, "views.csv"):
        key = obj(r["table_schema"], r["table_name"])
        cat["definitions"][key] = (r.get("kind") or "VIEW", normalise_sql(rw(r.get("definition", ""))))
    for r in read_csv(folder, "functions.csv"):
        key = obj(r.get("schema_name", ""), r.get("function_name", ""))
        if r.get("definition"):
            cat["definitions"][key] = ("FUNCTION/" + (r.get("kind") or ""), normalise_sql(rw(r["definition"])))
    sel = read_csv(folder, "select_privileges.csv")
    grants = read_csv(folder, "grants.csv")
    if sel or grants:
        cat["has_privileges"] = True
    for r in sel:
        if truthy(r.get("can_select", "")):
            cat["privileges"].add(("<harvest user>", obj(r["table_schema"], r["table_name"]), "SELECT"))
    for r in grants:
        cat["privileges"].add((r.get("grantee", "").lower(), obj(r["table_schema"], r["table_name"]),
                               r.get("privilege_type", "").upper()))
    return cat


# --- diffing --------------------------------------------------------------------------------------
def diff(a: dict, b: dict) -> list:
    out = []
    add = lambda kind, o, c="", av="", bv="", note="": out.append(  # noqa: E731
        {"kind": kind, "category": CATEGORY[kind], "object": o, "column": c, "a": av, "b": bv, "note": note})
    for o in sorted(a["objects"].keys() - b["objects"].keys()):
        add("object_only_in_a", o, av=a["objects"][o] or "present")
    for o in sorted(b["objects"].keys() - a["objects"].keys()):
        add("object_only_in_b", o, bv=b["objects"][o] or "present")
    for o in sorted(a["objects"].keys() & b["objects"].keys()):
        ta, tb = a["objects"][o], b["objects"][o]
        if ta and tb and ta != tb:
            add("object_type_changed", o, av=ta, bv=tb)
    shared = a["objects"].keys() & b["objects"].keys()
    for key in sorted(a["columns"].keys() - b["columns"].keys()):
        if key[0] in shared:
            ca = a["columns"][key]
            add("column_only_in_a", key[0], key[1], f"{ca['type']} {'NULL' if ca['nullable'] else 'NOT NULL'}")
    for key in sorted(b["columns"].keys() - a["columns"].keys()):
        if key[0] in shared:
            cb = b["columns"][key]
            add("column_only_in_b", key[0], key[1], bv=f"{cb['type']} {'NULL' if cb['nullable'] else 'NOT NULL'}")
    for key in sorted(a["columns"].keys() & b["columns"].keys()):
        ca, cb = a["columns"][key], b["columns"][key]
        if ca["type"] != cb["type"]:
            add("column_type_changed", key[0], key[1], ca["type"], cb["type"])
        if ca["nullable"] != cb["nullable"]:
            add("column_nullability_changed", key[0], key[1], "NULL" if ca["nullable"] else "NOT NULL",
                "NULL" if cb["nullable"] else "NOT NULL")
    order = lambda cat, o: [c for (oo, c), v in sorted(cat["columns"].items(), key=lambda kv: (kv[1]["ordinal"] or 0))  # noqa: E731
                            if oo == o]
    for o in sorted(shared):
        common = set(order(a, o)) & set(order(b, o))
        oa, ob = [c for c in order(a, o) if c in common], [c for c in order(b, o) if c in common]
        if oa != ob:
            add("column_order", o, av=",".join(oa), bv=",".join(ob), note="same columns, different order")
    da, db = a["definitions"], b["definitions"]
    for o in sorted(da.keys() - db.keys()):
        add("definition_only_in_a", o, av=f"{da[o][0]} {sha12(da[o][1])}")
    for o in sorted(db.keys() - da.keys()):
        add("definition_only_in_b", o, bv=f"{db[o][0]} {sha12(db[o][1])}")
    for o in sorted(da.keys() & db.keys()):
        if da[o][1] != db[o][1]:
            add("definition_changed", o, av=sha12(da[o][1]), bv=sha12(db[o][1]), note=first_difference(da[o][1], db[o][1]))
    if a["has_privileges"] and b["has_privileges"]:
        for g, o, p in sorted(a["privileges"] - b["privileges"]):
            add("privilege_only_in_a", o, av=f"{g}:{p}", note="segregation drift")
        for g, o, p in sorted(b["privileges"] - a["privileges"]):
            add("privilege_only_in_b", o, bv=f"{g}:{p}", note="segregation drift")
    return out


def first_difference(x: str, y: str, width: int = 40) -> str:
    i = next((k for k in range(min(len(x), len(y))) if x[k] != y[k]), min(len(x), len(y)))
    lo = max(0, i - 10)
    return f"first difference at char {i}: a='{x[lo:i + width]}' b='{y[lo:i + width]}'"


# --- outputs --------------------------------------------------------------------------------------
def write_csv(path: Path, diffs: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(diffs)


def write_md(path: Path, diffs: list, a_label: str, b_label: str) -> None:
    lines = [f"# Catalog diff: {a_label} vs {b_label}", ""]
    if not diffs:
        lines.append("No differences.")
    else:
        cats = Counter(d["category"] for d in diffs)
        lines += ["| category | differences |", "|---|---|"] + [f"| {c} | {n} |" for c, n in sorted(cats.items())]
        if cats.get("privilege"):
            lines += ["", "**Privilege deltas are segregation drift**: the same object is reachable by a "
                          "different set of principals in each environment. Resolve before promoting."]
        for cat in ("privilege", "structure", "definition"):
            rows = [d for d in diffs if d["category"] == cat]
            if not rows:
                continue
            lines += ["", f"## {cat}", "", "| kind | object | column | a | b | note |", "|---|---|---|---|---|---|"]
            for d in rows:
                cells = [d[k].replace("|", "\\|") for k in ("kind", "object", "column", "a", "b", "note")]
                lines.append("| " + " | ".join(cells) + " |")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


VERSION_RE = re.compile(r"^V(\d+)__", re.IGNORECASE)


def draft_migration(target: Path, diffs: list, a_label: str, b_label: str):
    adds = [d for d in diffs if d["kind"] == "column_only_in_a"]
    if not adds:
        return None
    if target.is_dir() or not target.suffix:
        target.mkdir(parents=True, exist_ok=True)
        versions = [int(m.group(1)) for p in target.glob("V*__*.sql") for m in [VERSION_RE.match(p.name)] if m]
        target = target / f"V{(max(versions) if versions else 0) + 1:04d}__catalog_diff_added_columns.sql"
    lines = [f"-- DRAFT generated by catalog_diff.py: columns present in {a_label} and missing in {b_label}.",
             "-- Review every statement. Types are copied from the source catalog; check the target dialect.",
             "-- risk: low", ""]
    for d in adds:
        not_null = d["a"].endswith(" NOT NULL")
        ctype = d["a"][: -len(" NOT NULL")] if not_null else d["a"][: -len(" NULL")]
        if not_null:
            lines.append(f"-- NOTE: {d['column']} is NOT NULL in {a_label}; added as NULL. Backfill, then "
                         "tighten in a later migration.")
        lines.append(f"ALTER TABLE {d['object']} ADD COLUMN {d['column']} {ctype};")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def parse_rewrites(items) -> list:
    pairs = []
    for item in items:
        if "=" not in item:
            raise SystemExit(f"--rewrite needs FROM=TO, got '{item}'")
        f, t = item.split("=", 1)
        pairs.append((f.strip(), t.strip()))
    return pairs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--a", type=Path, required=True)
    ap.add_argument("--b", type=Path, required=True)
    ap.add_argument("--rewrite", action="append", default=[])
    ap.add_argument("--config", type=Path)
    ap.add_argument("--ignore", action="append", default=[])
    ap.add_argument("--out-csv", type=Path, default=Path("catalog_diff.csv"))
    ap.add_argument("--out-md", type=Path, default=Path("catalog_diff.md"))
    ap.add_argument("--draft-migration", type=Path)
    a = ap.parse_args(argv)
    try:
        cfg = {}
        if a.config:
            try:
                cfg = json.loads(a.config.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise SystemExit(f"config {a.config} could not be read ({e}).")
        pairs = list((cfg.get("rewrite") or {}).items()) + parse_rewrites(a.rewrite)
        ignore = set(cfg.get("ignore") or []) | set(a.ignore)
        unknown = ignore - set(CATEGORY)
        if unknown:
            raise SystemExit(f"unknown --ignore kind(s): {', '.join(sorted(unknown))}")
        rw = Rewriter(pairs)
        ca, cb = load_catalog(a.a, rw), load_catalog(a.b, rw)
    except SystemExit as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2
    if not ca["objects"] and not cb["objects"]:
        print("[ERROR] neither folder holds tables.csv / columns.csv rows", file=sys.stderr)
        return 2
    diffs = [d for d in diff(ca, cb) if d["kind"] not in ignore]
    write_csv(a.out_csv, diffs)
    write_md(a.out_md, diffs, a.a.name, a.b.name)
    if a.draft_migration:
        written = draft_migration(a.draft_migration, diffs, a.a.name, a.b.name)
        print(f"draft migration: {written}" if written else "draft migration: no added columns, nothing written")
    if not (ca["has_privileges"] and cb["has_privileges"]):
        print("[WARN] privileges not compared: select_privileges.csv / grants.csv missing on one side")
    counts = Counter(d["kind"] for d in diffs)
    print(f"objects: a {len(ca['objects'])}, b {len(cb['objects'])}; columns: a {len(ca['columns'])}, b {len(cb['columns'])}")
    if not diffs:
        print("RESULT: no differences")
        return 0
    print("Differences: " + ", ".join(f"{k} {v}" for k, v in counts.most_common()))
    print(f"RESULT: {len(diffs)} differences -> {a.out_csv}, {a.out_md}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
