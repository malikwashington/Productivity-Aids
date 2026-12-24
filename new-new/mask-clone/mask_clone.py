#!/usr/bin/env python3
"""mask_clone.py - plan, run and verify a masked copy of a dataset for a lower environment.

Answers "can this copy go to dev/test, and can I prove nothing real leaked into it?". A lower
environment is where production data goes to be forgotten about: wider access, weaker monitoring,
longer retention. So the copy must be masked column by column, subset to approved tenants, and
verified afterwards - not just "we ran the masking script".

Three steps, each with its own exit code:
    plan    every classified column must have a masking strategy. column-classify's `unmasked`
            finding becomes a checklist: any gap exits 1 with the list.
    run     copy source -> target (DB-API, or CSV folder -> CSV folder) applying the strategies,
            optionally keeping only approved tenants (--tenant-filter). Previews unless --apply.
            Writes a manifest (strategies, counts, key fingerprint, sha256 of outputs).
    verify  sample N rows: FAIL if any classified target value equals its source value, if rows
            are missing, if a non-approved tenant got through, or if a join that matched in the
            source no longer matches in the target (same key must give the same token everywhere).

Strategies: hmac | format_preserving | redact | null | date_shift | generalize | synth

Usage:
    python mask_clone.py plan   --classes column_classes.csv --config mask-clone.json [--out plan.json]
    python mask_clone.py run    --classes ... --config ... (--source-dir D --target-dir D |
                                --source-db S --target-db T [--driver sqlite3])
                                [--tenant-filter T1,T2] [--replace] [--apply --source-env E --target-env E] [--manifest M]
    python mask_clone.py verify --classes ... --config ... (same source/target flags)
                                [--tenant-filter T1,T2] [--sample 200] [--seed 7]

Inputs:
    --classes        column-classify's column_classes.csv (object, column, data_classes) or a
                     plain list with headers table, column, data_class. Rows with no class are
                     copied unchanged.
    --config         strategies by data class and by column, date-shift and join settings
                     (copy mask-clone.example.json). Holds the NAME of the key env var only.
    --source-dir / --target-dir   CSV mode: one <table>.csv per table.
    --source-db / --target-db     DB-API mode: connect strings for --driver (default sqlite3, a
                     file path). Other drivers are imported lazily and get the string as-is.
    --tenant-filter  comma-separated tenant values to keep; tables without the tenant column must
                     be listed in config "reference_tables" (copied whole) or the run refuses.

Outputs:
    plan.json        resolved strategy per classified column (also the input to the vendor SQL
                     generators in snowflake/, databricks/, postgres/, redshift/)
    target tables / CSV files, and mask-clone-manifest.json (run --apply)
    stdout           plan / preview / verify report

Exit codes: 0 clean, 1 plan gaps / verify failure / refused run, 2 bad input or missing key.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import importlib
import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _tokenizer as tk  # noqa: E402

VERSION = "0.1.0"
STRATEGIES = ("null", "redact", "hmac", "synth", "format_preserving", "date_shift", "generalize")
# lower = reveals less; when several classes map to different strategies, the lowest wins
RESTRICTIVENESS = {name: i for i, name in enumerate(STRATEGIES)}
GENERALIZE_RULES = re.compile(r"^(year|month|zip3|prefix:\d+|bucket:\d+)$")
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
DATE_FORMATS = ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S")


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


def table_of(obj: str) -> str:
    """column-classify objects are often catalog.schema.view; tables here are the last part."""
    return obj.strip().split(".")[-1]


def read_classes(path) -> list:
    """[{table, object, column, classes:[...]}] for classified rows only."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
    except OSError as e:
        raise ConfigError(f"{path}: {e}")
    if not rows:
        return []
    heads = set(rows[0].keys())
    obj_col = "object" if "object" in heads else "table" if "table" in heads else None
    cls_col = "data_classes" if "data_classes" in heads else "data_class" if "data_class" in heads else None
    if obj_col is None or "column" not in heads or cls_col is None:
        raise ConfigError(f"{path}: needs headers object|table, column, data_classes|data_class")
    out = []
    for r in rows:
        classes = [c.strip() for c in (r.get(cls_col) or "").split(";") if c.strip()]
        if classes and (r.get("column") or "").strip():
            out.append({"object": r[obj_col].strip(), "table": table_of(r[obj_col]),
                        "column": r["column"].strip(), "classes": classes})
    return out


# ------------------------------------------------------------------------------------------ plan
def _norm_spec(spec):
    if isinstance(spec, str):
        return {"strategy": spec}
    if isinstance(spec, dict) and isinstance(spec.get("strategy"), str):
        return dict(spec)
    raise ConfigError(f"strategy spec must be a name or an object with 'strategy': {spec!r}")


def build_plan(classes: list, cfg: dict):
    """Resolve one strategy per classified column. Returns (entries, gaps)."""
    by_class = cfg.get("strategies_by_class") or {}
    by_column = cfg.get("strategies_by_column") or {}
    shift_keys = (cfg.get("date_shift") or {}).get("key_columns") or {}
    entries, gaps = [], []
    for row in classes:
        names = (f"{row['table']}.{row['column']}", f"{row['object']}.{row['column']}")
        spec = next((by_column[n] for n in names if n in by_column), None)
        if spec is not None:
            spec = _norm_spec(spec)
            source = "column"
        else:
            unmapped = [c for c in row["classes"] if c not in by_class]
            if unmapped:
                gaps.append({**row, "reason": f"no strategy for class {', '.join(unmapped)}"})
                continue
            specs = [_norm_spec(by_class[c]) for c in row["classes"]]
            for s in specs:
                if s["strategy"] not in STRATEGIES:
                    raise ConfigError(f"unknown strategy {s['strategy']!r} (use one of {', '.join(STRATEGIES)})")
            spec = min(specs, key=lambda s: RESTRICTIVENESS[s["strategy"]])
            source = "class"
        strategy = spec["strategy"]
        if strategy == "keep":
            gaps.append({**row, "reason": "'keep' is not a masking strategy for a classified column"})
            continue
        if strategy not in STRATEGIES:
            raise ConfigError(f"unknown strategy {strategy!r} (use one of {', '.join(STRATEGIES)})")
        params = {k: v for k, v in spec.items() if k not in ("strategy", "label")}
        if strategy == "date_shift":
            params.setdefault("key_column", shift_keys.get(row["table"]))
            params.setdefault("span_days", int((cfg.get("date_shift") or {}).get("span_days", 30)))
            if not params.get("key_column"):
                gaps.append({**row, "reason": "date_shift needs a key_column (config date_shift.key_columns)"})
                continue
        if strategy == "generalize":
            rule = str(params.get("rule", ""))
            if not GENERALIZE_RULES.match(rule):
                gaps.append({**row, "reason": "generalize needs rule year|month|zip3|prefix:N|bucket:N"})
                continue
        label = spec.get("label") or row["classes"][0]
        entries.append({"table": row["table"], "column": row["column"], "classes": row["classes"],
                        "strategy": strategy, "label": str(label).upper(), "params": params,
                        "source": source})
    return entries, gaps


def plan_index(entries) -> dict:
    """{table: {column: entry}}"""
    idx = {}
    for e in entries:
        idx.setdefault(e["table"], {})[e["column"]] = e
    return idx


# ------------------------------------------------------------------------------------- transform
def _parse_date(value: str):
    for fmt in DATE_FORMATS:
        try:
            return dt.datetime.strptime(value, fmt), fmt
        except ValueError:
            continue
    return None, None


class Masker:
    def __init__(self, key: bytes):
        self.key = key
        self.counts = {}

    def _count(self, name):
        self.counts[name] = self.counts.get(name, 0) + 1

    def apply(self, entry: dict, value, row: dict):
        if value is None or value == "":
            return value
        value = str(value)
        s, p, label = entry["strategy"], entry["params"], entry["label"]
        self._count(s)
        if s == "hmac":
            return tk.token(self.key, value, label)
        if s == "format_preserving":
            return tk.preserve(self.key, value, label, letters=bool(p.get("letters")),
                               keep_last=int(p.get("keep_last", 0)))
        if s == "redact":
            return str(p.get("text", "[REDACTED]"))
        if s == "null":
            return None
        if s == "date_shift":
            parsed, fmt = _parse_date(value)
            entity = row.get(p["key_column"])
            if parsed is None or entity in (None, ""):
                self._count("date_shift_unparseable_nulled")
                return None                          # fail safe: an unshiftable date is dropped
            days = tk.shift_days(self.key, str(entity), int(p.get("span_days", 30)))
            return (parsed + dt.timedelta(days=days)).strftime(fmt)
        if s == "generalize":
            return self._generalize(str(p["rule"]), value)
        if s == "synth":
            return self._synth(entry, value)
        raise ConfigError(f"unknown strategy {s!r}")

    def _generalize(self, rule: str, value: str):
        if rule in ("year", "month"):
            parsed, _ = _parse_date(value)
            if parsed is None:
                self._count("generalize_unparseable_nulled")
                return None
            return parsed.strftime("%Y") if rule == "year" else parsed.strftime("%Y-%m")
        if rule == "zip3":
            return value.strip()[:3]
        kind, n = rule.split(":")
        n = int(n)
        if kind == "prefix":
            return value[:n]
        try:                                          # bucket:N -> "40-49" for N=10
            low = int(float(value) // n * n)
        except ValueError:
            self._count("generalize_unparseable_nulled")
            return None
        return f"{low}-{low + n - 1}"

    def _synth(self, entry: dict, value: str):
        d = tk.digest(self.key, value, "SYNTH" + entry["label"])
        kind = str(entry["params"].get("kind") or "").lower()
        col = entry["column"].lower()
        if kind == "email" or (not kind and "email" in col):
            return f"user_{d[:8]}@example.com"
        if kind == "phone" or (not kind and ("phone" in col or "mobile" in col)):
            return f"555-01{int(d[:4], 16) % 100:02d}"
        if kind == "name" or (not kind and "name" in col):
            return f"Person {d[:6].upper()}"
        return f"SYN_{d[:10]}"


def mask_row(row: dict, cols: dict, masker: Masker) -> dict:
    """Mask one row. Every strategy reads the RAW source row (date_shift needs the raw key)."""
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
    cfg = load_json(args.config)
    classes = read_classes(args.classes)
    entries, gaps = build_plan(classes, cfg)
    return cfg, entries, gaps


def print_plan(entries, gaps):
    for e in entries:
        extra = ", ".join(f"{k}={v}" for k, v in sorted(e["params"].items()))
        print(f"PLAN  {e['table']}.{e['column']:<24} {e['strategy']:<18} [{';'.join(e['classes'])}]"
              + (f"  {extra}" if extra else ""))
    for g in gaps:
        print(f"GAP   {g['table']}.{g['column']:<24} [{';'.join(g['classes'])}]  {g['reason']}")
    print(f"{len(entries)} column(s) planned, {len(gaps)} gap(s)")


def cmd_plan(args) -> int:
    cfg, entries, gaps = _load(args)
    print_plan(entries, gaps)
    if args.out:
        doc = {"tool": "mask-clone", "version": VERSION, "created_at": now(),
               "config_sha256": sha256_file(args.config), "classes_sha256": sha256_file(args.classes),
               "tenant_column": cfg.get("tenant_column", "tenant_id"),
               "reference_tables": cfg.get("reference_tables", []),
               "entries": entries, "gaps": gaps}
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
    cfg, entries, gaps = _load(args)
    if gaps:
        print_plan(entries, gaps)
        print("REFUSED  the plan has gaps; every classified column needs a strategy first")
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
        masker = Masker(key)
        tcol = cfg.get("tenant_column", "tenant_id")
        report = {}
        for t in tables:
            cols, rows = src.read(t, tcol, tenants)
            masked = [mask_row(r, idx.get(t, {}), masker) for r in rows]
            item = {"rows_read": len(rows), "rows_written": 0,
                    "columns": {c: idx[t][c]["strategy"] for c in cols if c in idx.get(t, {})}}
            missing = [c for c in idx.get(t, {}) if c not in cols]
            if missing:
                item["planned_columns_not_found"] = missing
            if args.apply:
                item["sha256"] = tgt.write(t, cols, masked, replace=args.replace)
                item["rows_written"] = len(masked)
            report[t] = item
            print(f"{'COPY ' if args.apply else 'WOULD'} {t:<24} {len(rows):>7} row(s)  "
                  f"{len(item['columns'])} masked column(s)")
        orphans = sorted(set(idx) - set(tables))
        for t in orphans:
            print(f"WARN  plan names table {t} which is not in the source")
        if not args.apply:
            print("preview only; pass --apply to write the target")
            return 0
        manifest = {"kind": "redaction-manifest", "tool": "mask-clone", "version": VERSION,
                    "created_at": now(),
                    "flow": {"source_env": args.source_env, "target_env": args.target_env},
                    "outputs": [{"table": t, "sha256": report[t]["sha256"]} for t in tables],
                    "source": src.describe(), "target": tgt.describe(),
                    "config_sha256": sha256_file(args.config),
                    "classes_sha256": sha256_file(args.classes),
                    "key_env": cfg.get("key_env"), "key_fingerprint": tk.key_fingerprint(key),
                    "tenant_column": tcol, "tenant_filter": tenants,
                    "strategy_counts": dict(sorted(masker.counts.items())),
                    "tables": report, "unplanned_tables_in_plan": orphans}
        mpath = Path(args.manifest) if args.manifest else (
            Path(args.target_dir) / "mask-clone-manifest.json" if args.target_dir
            else Path(str(args.target_db) + ".manifest.json"))
        mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"wrote {mpath}")
        return 0
    finally:
        src.close()
        if tgt is not None:
            tgt.close()


def _s(v):
    return None if v is None or v == "" else str(v)


def verify(cfg, entries, src, tgt, key, tenants=None, sample=200, seed=7):
    """Returns a list of (status, message). Any FAIL means the copy is not fit to use."""
    out = []
    idx = plan_index(entries)
    masker = Masker(key)
    tcol = cfg.get("tenant_column", "tenant_id")
    pks = cfg.get("primary_keys") or {}
    rng = random.Random(seed)
    tables = _tables(cfg, src)
    for t in tables:
        if not tgt.exists(t):
            out.append(("FAIL", f"{t}: missing from target"))
            continue
        _, srows = src.read(t, tcol, tenants)
        tcols, trows = tgt.read(t)
        if len(srows) != len(trows):
            out.append(("FAIL", f"{t}: row count {len(trows)} in target, {len(srows)} expected"))
        cols = idx.get(t, {})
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
                expected = masker.apply(cols[pk], srow.get(pk), srow) if pk in cols else srow.get(pk)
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
            out.append(("PASS", f"{t}: {len(picked)} sampled row(s), {len(cols)} classified column(s), no source value survived"))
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
    cfg, entries, gaps = _load(args)
    if gaps:
        print_plan(entries, gaps)
        print("FAIL  the plan has gaps; a classified column without a strategy cannot be verified")
        return 1
    key = tk.load_key(cfg.get("key_env", ""))
    src, tgt = open_stores(args)
    try:
        results = verify(cfg, entries, src, tgt, key, _tenants(args), args.sample, args.seed)
    finally:
        src.close()
        tgt.close()
    for status, msg in results:
        print(f"{status}  {msg}")
    failed = sum(1 for s, _ in results if s == "FAIL")
    print(f"{failed} failure(s)")
    return 1 if failed else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Plan, run and verify a masked lower-environment copy.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "run", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--classes", required=True)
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
    args = ap.parse_args(argv)
    try:
        return {"plan": cmd_plan, "run": cmd_run, "verify": cmd_verify}[args.cmd](args)
    except tk.KeyMissing as e:
        sys.stderr.write(f"mask-clone: {e}\n")
        return 2
    except ConfigError as e:
        sys.stderr.write(f"mask-clone: {e}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
