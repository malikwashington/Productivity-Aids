#!/usr/bin/env python3
"""mask_clone.py - plan, run and verify a masked copy of a dataset for a lower environment.

Answers "can this copy go to dev/test, and can I prove nothing real leaked into it?". A lower
environment is where production data goes to be forgotten about: wider access, weaker monitoring,
longer retention. So the copy must be masked column by column, subset to approved tenants, and
verified afterwards - not just "we ran the masking script".

Three steps, each with its own exit code:
    plan    every classified column gets its classes' dev_copy rule from the client policy
            (--policy, data-classes), or the override column-classify recorded for it. A class
            with no dev_copy rule is a gap: any gap exits 1 with the list.
    run     copy source -> target (DB-API, or CSV folder -> CSV folder) applying the actions,
            optionally keeping only approved tenants (--tenant-filter). Previews unless --apply.
            Writes a manifest (policy, actions, counts, key fingerprint, sha256 of outputs).
    verify  sample N rows: FAIL if any masked target value equals its source value, if rows
            are missing, if a non-approved tenant got through, or if a join that matched in the
            source no longer matches in the target (same key must give the same token everywhere).

Actions (column-actions): keep | null | redact | hmac | fake | preserve | date_shift | generalize.
drop and mask are refused (exit 2): a copy keeps every column and its shape.

Usage:
    python mask_clone.py plan   --classes column_classes.csv --policy policy.json --config mask-clone.json
                                [--out plan.json]
    python mask_clone.py run    --classes ... --policy ... --config ... (--source-dir D --target-dir D |
                                --source-db S --target-db T [--driver sqlite3])
                                [--tenant-filter T1,T2] [--replace] [--apply --source-env E --target-env E] [--manifest M]
    python mask_clone.py verify --classes ... --policy ... --config ... (same source/target flags)
                                [--tenant-filter T1,T2] [--sample 200] [--seed 7]

Inputs:
    --classes        column-classify's column_classes.csv, written under --policy (a file written
                     under another policy exits 2 naming both hashes). Columns nothing classified are
                     copied unchanged.
    --policy         the client policy (data-classes); each class's dev_copy rule is its action.
    --config         tables, tenant, key and join settings (copy mask-clone.example.json). Holds the
                     NAME of the key env var only.
    --source-dir / --target-dir   CSV mode: one <table>.csv per table.
    --source-db / --target-db     DB-API mode: connect strings for --driver (default sqlite3, a
                     file path). Other drivers are imported lazily and get the string as-is.
    --tenant-filter  comma-separated tenant values to keep; tables without the tenant column must
                     be listed in config "reference_tables" (copied whole) or the run refuses.

Outputs:
    plan.json        resolved action per classified column (also the input to the vendor SQL
                     generators in snowflake/, databricks/, postgres/, redshift/)
    target tables / CSV files, and mask-clone-manifest.json (run --apply)
    stdout           plan / preview / verify report

Exit codes: 0 clean, 1 plan gaps / verify failure / refused run, 2 bad input or config, missing key,
            a classification made under another policy, an unknown class, or an action mask-clone
            cannot apply.
Needs column-actions, data-classes and column-classify, found by name through `_kitpath`.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import importlib
import importlib.util
import json
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402

try:
    sys.path.insert(0, str(resolve("column-actions", start=HERE)))
    sys.path.insert(0, str(resolve("data-classes", start=HERE)))
    from column_actions import actions, manifest, tokenizer as tk  # noqa: E402
    from column_actions.actions import ActionError  # noqa: E402
    from data_classes.policy import PolicyError, load_policy  # noqa: E402

    _spec = importlib.util.spec_from_file_location("column_classify",
                                                   str(resolve("column-classify", "column_classify", start=HERE)))
    column_classify = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(column_classify)
except LookupError as exc:  # a required module is not in the registry: bad input, exit 2
    if __name__ != "__main__":
        raise
    print(f"mask-clone: required module missing: {exc}", file=sys.stderr)
    sys.exit(2)

VERSION = "0.1.0"
DESTINATION = "dev_copy"
# A copy keeps every column and the value's place in it, so drop and mask (a display form) are refused.
MASK_CLONE_SUPPORTS = frozenset({"keep", "null", "redact", "hmac", "fake", "preserve", "date_shift", "generalize"})
# Config keys that moved out of mask-clone; an old config fails with the new place named (no reader for it).
MOVED_KEYS = {
    "strategies_by_class": "a class's action is now its dev_copy rule in the client policy "
                           "(classes.<class>.rules.dev_copy), given with --policy",
    "strategies_by_column": "a per-column action is now an override in column-classify's config "
                            "(columns.<object>.<column>.overrides, destination dev_copy)",
    "date_shift": "date_shift's key column and span are now params of the action: "
                  '{"action": "date_shift", "key_column": ..., "span_days": ...}',
}
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")


class ConfigError(Exception):
    """Bad input or config: exit 2."""


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as e:
        raise ConfigError(f"{path}: {e}")
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a JSON object")
    return data


def load_config(path) -> dict:
    cfg = load_json(path)
    for old, now_at in MOVED_KEYS.items():
        if old in cfg:
            raise ConfigError(f"{path}: {old} is no longer read; {now_at}")
    return cfg


def table_of(obj: str) -> str:
    """column-classify objects are often catalog.schema.view; tables here are the last part."""
    return obj.strip().split(".")[-1]


# ------------------------------------------------------------------------------------------ plan
def build_plan(classes, policy):
    """Resolve one dev_copy action per classified column. Returns (entries, gaps).

    `classes` is column-classify's Classifications. Objects are matched to tables by their last
    dotted part, so two objects can name the same table.column: they must resolve to the same action
    and token label, or ConfigError names both (row order never picks the winner). A column whose
    class has no dev_copy rule is a gap. An action mask-clone cannot apply raises ActionError.
    """
    found, checked = {}, set()
    for row in classes.rows:
        key = (column_classify.object_key(row.object), column_classify.fold(row.column))
        if key not in checked:             # the shared lookup refuses a case-only clash in one object
            checked.add(key)
            classes.rows_for(row.column, row.object)
        res = column_classify.resolve_for(row, policy, DESTINATION)
        if res.source == "unclassified" and res.action["action"] == "keep":
            continue                       # the policy's unclassified dev_copy rule is keep (or unset)
        label = res.action.get("label") or (row.classes[0] if row.classes else row.column).upper()
        found.setdefault(key, []).append((row, res, label))
    entries, gaps = [], []
    for hits in found.values():
        row, res, label = hits[0]
        table, column = table_of(row.object), row.column
        classes_ = list(dict.fromkeys(c for r, _, _ in hits for c in r.classes))
        missing = sorted({g for _, r, _ in hits for g in r.gaps})
        if missing:
            gaps.append({"table": table, "column": column, "classes": classes_,
                         "reason": f"no {DESTINATION} rule for class {', '.join(missing)}"})
            continue
        if any((r.action, lab) != (res.action, label) for _, r, lab in hits[1:]):
            objects = ", ".join(f"{r.object} ({json.dumps(x.action, sort_keys=True)} label {lab} from {x.source})"
                                for r, x, lab in hits)
            raise ConfigError(f"column {table}.{column} resolves differently under {objects}; "
                              f"make the classes or overrides agree, or classify one object only")
        actions.require_supported(res.action, MASK_CLONE_SUPPORTS, tool="mask-clone",
                                  where=f"column {table}.{column} ({res.source}, destination {DESTINATION})")
        params = {k: v for k, v in res.action.items() if k not in ("action", "label")}
        entries.append({"table": table, "column": column, "classes": classes_,
                        "strategy": res.action["action"], "label": label, "params": params,
                        "source": res.source})
    return entries, gaps


def unclassified_entry(policy):
    """The plan entry for a column with no row in the classes file, or None when such a column is
    kept (the policy's `unclassified` dev_copy rule is keep, or unset). An action mask-clone cannot
    apply raises ActionError."""
    res = column_classify.resolve_unclassified(policy, DESTINATION)
    if res.action["action"] == "keep":
        return None
    actions.require_supported(res.action, MASK_CLONE_SUPPORTS, tool="mask-clone",
                              where=f"columns with no row in the classes file ({res.source}, destination {DESTINATION})")
    return {"classes": [], "strategy": res.action["action"], "label": res.action.get("label"),
            "params": {k: v for k, v in res.action.items() if k not in ("action", "label")},
            "source": res.source}


def table_entries(idx, table, columns, default) -> dict:
    """{column: entry} for one table, keyed by the source's column names: the plan's entries (matched
    case-insensitively, as column-classify matches), and `default` for every other column."""
    by_key = {column_classify.fold(c): c for c in columns}
    cols = {by_key[k]: e for k, e in idx.get(column_classify.fold(table), {}).items() if k in by_key}
    if default:
        for c in columns:
            if c not in cols:
                cols[c] = dict(default, table=table, column=c, label=default["label"] or c.upper())
    return cols


def plan_index(entries) -> dict:
    """{table: {column: entry}}, both keys folded (column_classify.fold)."""
    idx = {}
    for e in entries:
        idx.setdefault(column_classify.fold(e["table"]), {})[column_classify.fold(e["column"])] = e
    return idx


def plan_not_in_source(idx, src, tables) -> list:
    """Messages for each planned table the source lacks, and each planned column a copied table
    lacks. Either means a classified column would not be masked where the copy lands."""
    have = {column_classify.fold(t) for t in src.tables()}
    out = [f"plan names table {e['table']}, which is not in the source"
           for k, cols in idx.items() if k not in have for e in list(cols.values())[:1]]
    for t in tables:
        if column_classify.fold(t) not in have:
            continue
        present = {column_classify.fold(c) for c in src.columns(t)}
        out += [f"plan names column {t}.{e['column']}, which is not in the source"
                for k, e in idx.get(column_classify.fold(t), {}).items() if k not in present]
    return out


# ------------------------------------------------------------------------------------- transform
class Masker:
    """Applies plan entries through column_actions.actions.apply and counts what it did."""

    def __init__(self, key: bytes):
        self.key = key
        self.counts = {}

    def _count(self, name):
        self.counts[name] = self.counts.get(name, 0) + 1

    def apply(self, entry: dict, value, row: dict):
        # keep is not passed to apply: apply returns str(value), and a kept int, date or NULL must
        # reach a DB target exactly as an unclassified column would.
        s = entry["strategy"]
        if s == "keep" or value is None or value == "":
            return value
        self._count(s)
        out = actions.apply(value, {"action": s, **entry["params"]}, key=self.key, label=entry["label"], row=row)
        if out is None and s in ("date_shift", "generalize"):
            self._count(f"{s}_unparseable_nulled")   # fail safe: an unreadable value is dropped
        return out


def mask_row(row: dict, cols: dict, masker: Masker) -> dict:
    """Mask one row. Every action reads the RAW source row (date_shift needs the raw key)."""
    return {c: (masker.apply(cols[c], v, row) if c in cols else v) for c, v in row.items()}


# -------------------------------------------------------------------------------------- storage
class CsvStore:
    def __init__(self, folder):
        self.folder = Path(folder)

    def tables(self):
        return sorted(p.stem for p in self.folder.glob("*.csv"))

    def read(self, table, tenant_col=None, tenants=None):
        path = self.folder / f"{table}.csv"
        if not path.is_file():
            raise ConfigError(f"{path}: no such table file")
        with open(path, encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            cols = list(reader.fieldnames or [])
            rows = list(reader)
        if tenants is not None and tenant_col in cols:
            rows = [r for r in rows if r.get(tenant_col) in tenants]
        return cols, rows

    def exists(self, table):
        return (self.folder / f"{table}.csv").exists()

    def columns(self, table):
        with open(self.folder / f"{table}.csv", encoding="utf-8-sig", newline="") as fh:
            return next(csv.reader(fh), [])

    def write(self, table, cols, rows, replace=False):
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{table}.csv"
        if path.exists() and not replace:
            raise ConfigError(f"{path} exists; pass --replace to overwrite")
        with open(path, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({c: ("" if r.get(c) is None else r.get(c)) for c in cols})
        return sha256_file(path)

    def describe(self):
        return {"kind": "csv", "path": str(self.folder)}

    def close(self):
        pass


def _q(name: str) -> str:
    if not IDENT.match(name):
        raise ConfigError(f"refusing unsafe identifier {name!r}")
    return ".".join(f'"{part}"' for part in name.split("."))


class DbStore:
    """DB-API store. sqlite3 is the reference adapter; other drivers are imported lazily."""

    def __init__(self, dsn, driver="sqlite3"):
        try:
            self.mod = importlib.import_module(driver)
        except ImportError as e:
            raise ConfigError(f"driver {driver!r} is not installed ({e})")
        self.driver, self.dsn = driver, dsn
        self.conn = self.mod.connect(dsn)
        style = getattr(self.mod, "paramstyle", "qmark")
        self.ph = {"qmark": "?", "format": "%s", "pyformat": "%s"}.get(style)
        if self.ph is None:
            raise ConfigError(f"driver paramstyle {style!r} is not supported (qmark/format/pyformat)")

    def tables(self):
        if self.driver != "sqlite3":
            raise ConfigError("list the tables in config 'tables' for non-sqlite drivers")
        cur = self.conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
        return [r[0] for r in cur.fetchall()]

    def _columns(self, table):
        cur = self.conn.cursor()
        cur.execute(f"SELECT * FROM {_q(table)} WHERE 1=0")
        return [d[0] for d in cur.description]

    def exists(self, table):
        try:
            self._columns(table)
            return True
        except Exception:  # noqa: BLE001 - any driver error means "not there"
            self.conn.rollback()
            return False

    def columns(self, table):
        return self._columns(table)

    def read(self, table, tenant_col=None, tenants=None):
        cols = self._columns(table)
        sql, args = f"SELECT * FROM {_q(table)}", []
        if tenants is not None and tenant_col in cols:
            sql += f" WHERE {_q(tenant_col)} IN ({', '.join([self.ph] * len(tenants))})"
            args = list(tenants)
        cur = self.conn.cursor()
        cur.execute(sql, args)
        return cols, [dict(zip(cols, r)) for r in cur.fetchall()]

    def write(self, table, cols, rows, replace=False):
        cur = self.conn.cursor()
        if self.exists(table):
            if not replace:
                raise ConfigError(f"target table {table} exists; pass --replace to overwrite")
            cur.execute(f"DROP TABLE {_q(table)}")
        cur.execute(f"CREATE TABLE {_q(table)} ({', '.join(_q(c) + ' TEXT' for c in cols)})")
        sql = f"INSERT INTO {_q(table)} ({', '.join(_q(c) for c in cols)}) VALUES ({', '.join([self.ph] * len(cols))})"
        cur.executemany(sql, [[None if r.get(c) is None else str(r.get(c)) for c in cols] for r in rows])
        self.conn.commit()
        h = hashlib.sha256()
        for r in rows:
            h.update(json.dumps([r.get(c) for c in cols], default=str).encode("utf-8"))
        return h.hexdigest()

    def describe(self):
        return {"kind": "db", "driver": self.driver, "dsn": self.dsn if self.driver == "sqlite3" else "<redacted>"}

    def close(self):
        self.conn.close()


def open_stores(args, need_target=True):
    if args.source_dir:
        src = CsvStore(args.source_dir)
        tgt = CsvStore(args.target_dir) if args.target_dir else None
    elif args.source_db:
        src = DbStore(args.source_db, args.driver)
        tgt = DbStore(args.target_db, args.driver) if args.target_db else None
    else:
        raise ConfigError("give --source-dir/--target-dir or --source-db/--target-db")
    if need_target and tgt is None:
        raise ConfigError("give a target (--target-dir or --target-db)")
    return src, tgt


# -------------------------------------------------------------------------------------- commands
def _tenants(args):
    if not args.tenant_filter:
        return None
    vals = [t.strip() for t in args.tenant_filter.split(",") if t.strip()]
    if not vals:
        raise ConfigError("--tenant-filter is empty")
    return vals


def _load(args):
    cfg = load_config(args.config)
    policy = load_policy(args.policy)
    classes = column_classify.load_classes(args.classes)
    column_classify.require_policy(classes, policy)
    entries, gaps = build_plan(classes, policy)
    unclassified_entry(policy)                         # refuse an unclassified rule mask-clone cannot apply
    return cfg, policy, entries, gaps


def print_plan(entries, gaps):
    for e in entries:
        extra = ", ".join(f"{k}={v}" for k, v in sorted(e["params"].items()))
        print(f"PLAN  {e['table']}.{e['column']:<24} {e['strategy']:<18} [{';'.join(e['classes'])}]"
              + (f"  {extra}" if extra else ""))
    for g in gaps:
        print(f"GAP   {g['table']}.{g['column']:<24} [{';'.join(g['classes'])}]  {g['reason']}")
    print(f"{len(entries)} column(s) planned, {len(gaps)} gap(s)")


def cmd_plan(args) -> int:
    cfg, policy, entries, gaps = _load(args)
    print_plan(entries, gaps)
    rest = unclassified_entry(policy)
    if rest:
        print(f"REST  columns with no row in the classes file: {rest['strategy']} (the policy's unclassified rule)")
    if args.out:
        doc = {"tool": "mask-clone", "version": VERSION, "created_at": now(),
               "destination": DESTINATION, "policy": {"version": policy.version, "sha256": policy.sha256},
               "config_sha256": sha256_file(args.config), "classes_sha256": sha256_file(args.classes),
               "tenant_column": cfg.get("tenant_column", "tenant_id"),
               "reference_tables": cfg.get("reference_tables", []),
               "entries": entries, "gaps": gaps}
        if rest:                                       # absent when unset: the plan is as before
            doc["unclassified"] = rest
        Path(args.out).write_text(json.dumps(doc, indent=2), encoding="utf-8")
        print(f"wrote {args.out}")
    return 1 if gaps else 0


def _tables(cfg, src):
    return list(cfg.get("tables") or src.tables())


def _tenant_refusals(cfg, src, tables, tenants):
    """Tables that would be copied whole under a tenant filter without being declared reference."""
    if tenants is None:
        return []
    tcol = cfg.get("tenant_column", "tenant_id")
    refs = set(cfg.get("reference_tables") or [])
    bad = []
    for t in tables:
        if tcol not in src.columns(t) and t not in refs:
            bad.append(t)
    return bad


def cmd_run(args) -> int:
    cfg, policy, entries, gaps = _load(args)
    if gaps:
        print_plan(entries, gaps)
        print("REFUSED  the plan has gaps; every class of a classified column needs a dev_copy rule first")
        return 1
    if args.apply and not (args.source_env and args.target_env):
        raise ConfigError("--apply needs --source-env and --target-env (the manifest records the flow "
                          "segregation-check verifies)")
    tenants = _tenants(args)
    if tenants is None and cfg.get("require_tenant_filter"):
        raise ConfigError("config require_tenant_filter is true; pass --tenant-filter")
    key = tk.load_key(cfg.get("key_env", ""))
    src, tgt = open_stores(args)
    try:
        tables = _tables(cfg, src)
        refused = _tenant_refusals(cfg, src, tables, tenants)
        if refused:
            for t in refused:
                print(f"REFUSED  {t}: no {cfg.get('tenant_column', 'tenant_id')} column and not in "
                      f"reference_tables; it would be copied with every tenant")
            return 1
        idx = plan_index(entries)
        # an empty source is refused below as a manifest with no outputs (exit 2)
        absent = plan_not_in_source(idx, src, tables) if tables else []
        if absent:
            for msg in absent:
                print(f"REFUSED  {msg}; fix the classes file or the source, nothing written")
            return 1
        default = unclassified_entry(policy)
        masker = Masker(key)
        tcol = cfg.get("tenant_column", "tenant_id")
        report = {}
        for t in tables:
            cols, rows = src.read(t, tcol, tenants)
            planned = table_entries(idx, t, cols, default)
            masked = [mask_row(r, planned, masker) for r in rows]
            item = {"rows_read": len(rows), "rows_written": 0,
                    "columns": {c: planned[c]["strategy"] for c in cols if c in planned}}
            have = {column_classify.fold(c) for c in cols}
            missing = [e["column"] for k, e in idx.get(column_classify.fold(t), {}).items() if k not in have]
            if missing:
                item["planned_columns_not_found"] = missing
            if args.apply:
                item["sha256"] = tgt.write(t, cols, masked, replace=args.replace)
                item["rows_written"] = len(masked)
            report[t] = item
            n_masked = sum(1 for a in item["columns"].values() if a != "keep")
            print(f"{'COPY ' if args.apply else 'WOULD'} {t:<24} {len(rows):>7} row(s)  "
                  f"{n_masked} masked column(s)")
        chosen = {column_classify.fold(t) for t in tables}
        orphans = sorted(next(iter(cols.values()))["table"] for k, cols in idx.items() if k not in chosen)
        for t in orphans:
            print(f"WARN  plan names table {t}, which this run does not copy (config tables)")
        if not args.apply:
            print("preview only; pass --apply to write the target")
            return 0
        mpath = Path(args.manifest) if args.manifest else (
            Path(args.target_dir) / "mask-clone-manifest.json" if args.target_dir
            else Path(str(args.target_db) + ".manifest.json"))
        manifest.write_manifest(
            mpath, tool="mask-clone", version=VERSION, destination=DESTINATION,
            policy=(policy.version, policy.sha256), inputs=[src.describe()],
            outputs=[{"table": t, "sha256": report[t]["sha256"]} for t in tables],
            counts=masker.counts, key_fingerprint=tk.key_fingerprint(key),
            flow={"source_env": args.source_env, "target_env": args.target_env}, now=now(),
            extra={"target": tgt.describe(), "config_sha256": sha256_file(args.config),
                   "classes_sha256": sha256_file(args.classes), "key_env": cfg.get("key_env"),
                   "tenant_column": tcol, "tenant_filter": tenants,
                   "tables": report, "unplanned_tables_in_plan": orphans})
        print(f"wrote {mpath}")
        return 0
    finally:
        src.close()
        if tgt is not None:
            tgt.close()


def _s(v):
    return None if v is None or v == "" else str(v)


def verify(cfg, entries, src, tgt, key, tenants=None, sample=200, seed=7, unclassified=None):
    """Returns a list of (status, message). Any FAIL means the copy is not fit to use.

    A column the policy keeps is not checked for leaks: its value is meant to survive. `unclassified`
    is the entry for a column the plan does not name (see unclassified_entry)."""
    out = []
    idx = plan_index(entries)
    masker = Masker(key)
    tcol = cfg.get("tenant_column", "tenant_id")
    pks = cfg.get("primary_keys") or {}
    rng = random.Random(seed)
    tables = _tables(cfg, src)
    out += [("FAIL", msg) for msg in plan_not_in_source(idx, src, tables)]
    for t in tables:
        if not tgt.exists(t):
            out.append(("FAIL", f"{t}: missing from target"))
            continue
        scols, srows = src.read(t, tcol, tenants)
        tcols, trows = tgt.read(t)
        if len(srows) != len(trows):
            out.append(("FAIL", f"{t}: row count {len(trows)} in target, {len(srows)} expected"))
        planned = table_entries(idx, t, scols, unclassified)
        cols = {c: e for c, e in planned.items() if e["strategy"] != "keep"}
        if tenants is not None and tcol in tcols and tcol not in cols:
            stray = {str(r[tcol]) for r in trows if _s(r.get(tcol)) and str(r[tcol]) not in tenants}
            if stray:
                out.append(("FAIL", f"{t}: {len(stray)} tenant value(s) outside the filter reached the target"))
        positions = list(range(len(srows)))
        picked = positions if len(positions) <= sample else sorted(rng.sample(positions, sample))
        pk = pks.get(t)
        tindex = None
        if pk:
            tindex = {_s(r.get(pk)): r for r in trows}
        elif len(srows) != len(trows):
            out.append(("FAIL", f"{t}: no primary_keys entry and counts differ; cannot align rows"))
            continue
        leaks = missing = 0
        for i in picked:
            srow = srows[i]
            if pk:
                expected = masker.apply(planned[pk], srow.get(pk), srow) if pk in planned else srow.get(pk)
                trow = tindex.get(_s(expected))
                if trow is None:
                    missing += 1
                    continue
            else:
                trow = trows[i]
            for c in cols:
                sv, tv = _s(srow.get(c)), _s(trow.get(c))
                if sv is not None and tv is not None and sv == tv:
                    leaks += 1
                    out.append(("FAIL", f"{t}.{c}: target value equals source value (sampled row {i})"))
        if missing:
            out.append(("FAIL", f"{t}: {missing} sampled row(s) not found in target by {pk}"))
        if not leaks and not missing:
            out.append(("PASS", f"{t}: {len(picked)} sampled row(s), {len(cols)} masked column(s), no source value survived"))
    for pair in cfg.get("joins") or []:
        try:
            (ct, cc), (pt, pc) = (p.split(".", 1) for p in pair)
        except (ValueError, TypeError):
            raise ConfigError(f"join must be [\"child.col\", \"parent.col\"]: {pair!r}")
        counts = []
        for store, filt in ((src, tenants), (tgt, None)):
            _, crows = store.read(ct, tcol, filt)
            _, prows = store.read(pt, tcol, filt)
            parents = {_s(r.get(pc)) for r in prows} - {None}
            counts.append(sum(1 for r in crows if _s(r.get(cc)) in parents))
        if counts[0] != counts[1]:
            out.append(("FAIL", f"join {ct}.{cc} -> {pt}.{pc}: {counts[0]} matched in source, "
                                f"{counts[1]} in target (tokens differ between tables? use one label)"))
        else:
            out.append(("PASS", f"join {ct}.{cc} -> {pt}.{pc}: {counts[1]} child row(s) still match"))
    return out


def cmd_verify(args) -> int:
    cfg, policy, entries, gaps = _load(args)
    if gaps:
        print_plan(entries, gaps)
        print("FAIL  the plan has gaps; a classified column without a dev_copy rule cannot be verified")
        return 1
    key = tk.load_key(cfg.get("key_env", ""))
    src, tgt = open_stores(args)
    try:
        results = verify(cfg, entries, src, tgt, key, _tenants(args), args.sample, args.seed,
                         unclassified=unclassified_entry(policy))
    finally:
        src.close()
        tgt.close()
    for status, msg in results:
        print(f"{status}  {msg}")
    failed = sum(1 for s, _ in results if s == "FAIL")
    print(f"{failed} failure(s)")
    return 1 if failed else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Plan, run and verify a masked lower-environment copy.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "run", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--classes", required=True, help="column_classes.csv written by column-classify under --policy")
        p.add_argument("--policy", required=True, help="the client policy (data-classes)")
        p.add_argument("--config", required=True)
        if name == "plan":
            p.add_argument("--out")
            continue
        p.add_argument("--source-dir")
        p.add_argument("--target-dir")
        p.add_argument("--source-db")
        p.add_argument("--target-db")
        p.add_argument("--driver", default="sqlite3")
        p.add_argument("--tenant-filter")
        if name == "run":
            p.add_argument("--apply", action="store_true")
            p.add_argument("--replace", action="store_true")
            p.add_argument("--manifest")
            p.add_argument("--source-env")
            p.add_argument("--target-env")
        else:
            p.add_argument("--sample", type=int, default=200)
            p.add_argument("--seed", type=int, default=7)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return {"plan": cmd_plan, "run": cmd_run, "verify": cmd_verify}[args.cmd](args)
    except (tk.KeyMissing, ConfigError, ActionError, PolicyError, column_classify.ClassifyError) as e:
        sys.stderr.write(f"mask-clone: {e}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
