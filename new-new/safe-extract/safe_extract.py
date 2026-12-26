#!/usr/bin/env python3
"""safe_extract.py - turn a query result into an extract that is fit to share, or refuse.

Answers "can this file leave the governed environment, and can I show exactly what was done to
it?". An extract is the moment data stops being protected by the platform: once it is a CSV in an
inbox, no row policy or column mask applies any more. So every rule is checked BEFORE anything is
written, and any failure writes nothing at all.

Rules, in order:
    trim        strip, collapse whitespace, remove control and zero-width characters
    allowlist   every column must be allowed - by a report-registry reports.json entry (--registry +
                --report) or by config allowed_columns. Any other column fails, unless its action
                is `drop` (then it never leaves).
    classified  a column classified sensitive (column-classify's column_classes.csv, or config
                `classified`) must have an action: drop | null | hmac | preserve[:N] | mask[:N] |
                generalize:year|month|zip3|prefix:N. A classified column with no action fails.
    row cap     more than max_rows rows fails (an extract that size is a copy, not an extract).
    group size  aggregate columns from a group smaller than min_group_size.k are blanked (or the
                run fails, with action "fail").
    small cell  counts below k are written as "<k". Complementary suppression then hides a second
                cell in any total relationship (group total row, or row total column) that has
                exactly one hidden cell, so the hidden value cannot be recovered by subtraction.

Usage:
    python safe_extract.py --config safe-extract.json --input result.csv [--query q.sql] --out share.csv
    python safe_extract.py --config safe-extract.json --db data.sqlite --query q.sql --out share.csv
                           [--registry reports.json --report RPT-001] [--classes column_classes.csv]
                           [--manifest share.manifest.json] [--by <operator>]

Inputs:
    --config     rules (copy safe-extract.example.json); holds only the NAME of the key env var
    --input      a CSV result to make shareable, or --db + --query to run a DB-API query
                 (--driver, default sqlite3, imported lazily)
    --query      the SQL behind the extract; its sha256 goes in the manifest
    --registry / --report   take the column allowlist from a report-registry reports.json entry
    --classes    column-classify column_classes.csv (matched on column name; config
                 classes_object restricts it to one object)

Outputs:
    --out        the shareable CSV - written only when every rule passes
    --manifest   (default <out>.manifest.json) query sha256, input and output sha256, row count,
                 columns, classes, actions, who, when, and per-rule counts
    stdout       one line per rule

Exit codes: 0 written, 1 a rule failed (nothing written), 2 bad input or config, or missing key.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import getpass
import hashlib
import importlib
import io
import json
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _tokenizer as tk  # noqa: E402

VERSION = "0.1.0"
ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
WS = re.compile(r"\s+")
ACTION = re.compile(r"^(drop|null|hmac|preserve(:\d+)?|mask(:\d+)?|generalize:(year|month|zip3|prefix:\d+))$")


class ConfigError(Exception):
    """Bad input or config: exit 2."""


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def load_json(path) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as e:
        raise ConfigError(f"{path}: {e}")
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a JSON object")
    return data


# ------------------------------------------------------------------------------------- loading
def read_input_csv(path):
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            rows = [r for r in reader]
    except OSError as e:
        raise ConfigError(f"{path}: {e}")
    if not header:
        raise ConfigError(f"{path}: no header row")
    for i, r in enumerate(rows, start=2):
        if len(r) != len(header):
            raise ConfigError(f"{path}: line {i} has {len(r)} fields, header has {len(header)}")
    return header, rows


def run_query(dsn, sql, driver="sqlite3"):
    try:
        mod = importlib.import_module(driver)
    except ImportError as e:
        raise ConfigError(f"driver {driver!r} is not installed ({e})")
    conn = mod.connect(dsn)
    try:
        cur = conn.cursor()
        cur.execute(sql)
        header = [d[0] for d in cur.description or []]
        rows = [["" if v is None else str(v) for v in r] for r in cur.fetchall()]
    except Exception as e:  # noqa: BLE001 - driver errors vary; report and stop
        raise ConfigError(f"query failed: {e}")
    finally:
        conn.close()
    if not header:
        raise ConfigError("query returned no columns")
    return header, rows


def registry_columns(path, report_id):
    reg = load_json(path)
    for rep in reg.get("reports") or []:
        if rep.get("id") == report_id:
            cols = [c.get("name") for c in rep.get("columns") or [] if c.get("name")]
            return rep, cols
    raise ConfigError(f"{path}: report {report_id!r} not found")


def read_classes(path, object_filter=None) -> dict:
    """{column: [classes]} from a column_classes.csv (or table,column,data_class list)."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
    except OSError as e:
        raise ConfigError(f"{path}: {e}")
    out = {}
    for r in rows:
        obj = (r.get("object") or r.get("table") or "").strip()
        if object_filter and obj != object_filter and not obj.endswith("." + object_filter):
            continue
        classes = [c.strip() for c in (r.get("data_classes") or r.get("data_class") or "").split(";") if c.strip()]
        col = (r.get("column") or "").strip()
        if col and classes:
            out.setdefault(col, [])
            out[col].extend(c for c in classes if c not in out[col])
    return out


# ---------------------------------------------------------------------------------------- rules
def clean(value: str) -> str:
    v = unicodedata.normalize("NFC", value)
    v = ZERO_WIDTH.sub("", v)
    v = "".join(ch for ch in v if ch in "\t\n\r" or unicodedata.category(ch) != "Cc")
    return WS.sub(" ", v).strip()


def trim_pass(rows):
    changed = 0
    for r in rows:
        for i, v in enumerate(r):
            c = clean(v)
            if c != v:
                r[i] = c
                changed += 1
    return changed


def _int(value, col, rownum):
    try:
        f = float(str(value).replace(",", ""))
    except ValueError:
        raise ConfigError(f"count column {col} row {rownum}: {value!r} is not a number")
    if f != int(f):
        raise ConfigError(f"count column {col} row {rownum}: {value!r} is not a whole count")
    return int(f)


def suppress(header, rows, scfg):
    """Small-cell + complementary suppression. Returns (hidden {(r, c): kind}, constraints)."""
    k = int(scfg.get("k", 0))
    if k < 1:
        raise ConfigError("suppression.k must be >= 1")
    count_cols = list(scfg.get("count_columns") or [])
    col_ix = {c: i for i, c in enumerate(header)}
    for c in count_cols:
        if c not in col_ix:
            raise ConfigError(f"suppression count column {c!r} is not in the extract")
    zero = bool(scfg.get("suppress_zero", False))
    values = {}
    for r, row in enumerate(rows):
        for c in count_cols:
            if row[col_ix[c]] != "":
                values[(r, c)] = _int(row[col_ix[c]], c, r + 2)
    hidden = {}
    for cell, v in values.items():
        if v < k and (v > 0 or zero):
            hidden[cell] = "primary"

    constraints = []          # (detail cells, total cell)
    gts = scfg.get("group_totals") or []
    if isinstance(gts, dict):
        gts = [gts]
    for gt in gts:
        by = list(gt.get("group_by") or [])
        label_col, total_label = gt.get("label_column"), gt.get("total_label", "Total")
        for c in by + [label_col]:
            if c not in col_ix:
                raise ConfigError(f"group_totals column {c!r} is not in the extract")
        groups = {}
        for r, row in enumerate(rows):
            key = tuple(row[col_ix[c]] for c in by)
            slot = groups.setdefault(key, {"total": None, "details": []})
            if row[col_ix[label_col]] == total_label:
                slot["total"] = r
            else:
                slot["details"].append(r)
        for key, g in groups.items():
            if g["total"] is None:
                continue
            for c in count_cols:
                constraints.append(([(r, c) for r in g["details"] if (r, c) in values], (g["total"], c)))
    rt = scfg.get("row_totals")
    if rt:
        total_col, parts = rt.get("total_column"), list(rt.get("parts") or [])
        for c in [total_col] + parts:
            if c not in count_cols:
                raise ConfigError(f"row_totals column {c!r} must also be a count column")
        for r in range(len(rows)):
            constraints.append(([(r, c) for c in parts if (r, c) in values], (r, total_col)))

    changed = True
    while changed:
        changed = False
        for details, total in constraints:
            if total not in values:
                continue                      # no total shown -> nothing to subtract from
            cells = details + [total]
            shown_hidden = [c for c in cells if c in hidden]
            if len(shown_hidden) != 1:
                continue
            candidates = [c for c in details if c not in hidden]
            candidates.sort(key=lambda c: (values[c] == 0, values[c]))   # smallest non-zero first
            pick = candidates[0] if candidates else (total if total not in hidden else None)
            if pick is None:
                continue
            hidden[pick] = "complementary"
            changed = True
    return hidden, len(constraints)


def apply_action(action, value, label, key):
    if value == "":
        return value
    if action == "null":
        return ""
    if action == "hmac":
        return tk.token(key, value, label)
    if action.startswith("preserve"):
        n = int(action.split(":")[1]) if ":" in action else 0
        return tk.preserve(key, value, label, keep_last=n)
    if action.startswith("mask"):
        n = int(action.split(":")[1]) if ":" in action else 0
        keep = value[-n:] if 0 < n < len(value) else ""
        return "*" * (len(value) - len(keep)) + keep
    if action.startswith("generalize:"):
        rule = action.split(":", 1)[1]
        if rule in ("year", "month"):
            m = re.match(r"^(\d{4})-(\d{2})", value)
            if not m:
                return ""
            return m.group(1) if rule == "year" else f"{m.group(1)}-{m.group(2)}"
        if rule == "zip3":
            return value[:3]
        if rule.startswith("prefix:"):
            return value[:int(rule.split(":")[1])]
    raise ConfigError(f"unknown action {action!r}")


def build(header, rows, cfg, allow, classes):
    """Run every rule. Returns (failures, out_header, out_rows, report)."""
    failures, report = [], {}
    if len(set(header)) != len(header):
        raise ConfigError("the extract has duplicate column names")
    report["trim_changed_cells"] = trim_pass(rows)
    actions = dict(cfg.get("column_actions") or {})
    for col, act in actions.items():
        if not ACTION.match(str(act)):
            raise ConfigError(f"column_actions[{col!r}] = {act!r} is not a known action")

    allowed = set(allow)
    for c in header:
        if c not in allowed and actions.get(c) != "drop":
            failures.append(f"allowlist: column {c} is not allowed for this extract")
    for c in header:
        if c in classes and c not in actions:
            failures.append(f"classified: column {c} ({';'.join(classes[c])}) has no drop/mask action")

    cap = cfg.get("max_rows")
    if cap is not None and len(rows) > int(cap):
        failures.append(f"row cap: {len(rows)} rows exceeds max_rows {cap}")
    report["rows"] = len(rows)

    ix = {c: i for i, c in enumerate(header)}
    mg = cfg.get("min_group_size")
    report["group_size_blanked_cells"] = 0
    if mg:
        size_col, k = mg.get("size_column"), int(mg.get("k", 0))
        cols = list(mg.get("columns") or [])
        for c in [size_col] + cols:
            if c not in ix:
                raise ConfigError(f"min_group_size column {c!r} is not in the extract")
        small = [r for r, row in enumerate(rows) if row[ix[size_col]] != "" and _int(row[ix[size_col]], size_col, r + 2) < k]
        if small and mg.get("action", "suppress") == "fail":
            failures.append(f"group size: {len(small)} group(s) smaller than {k}")
        for r in small:
            for c in cols:
                if rows[r][ix[c]] != "":
                    rows[r][ix[c]] = ""
                    report["group_size_blanked_cells"] += 1

    hidden = {}
    if cfg.get("suppression"):
        s = cfg["suppression"]
        hidden, n_constraints = suppress(header, rows, s)
        marker = s.get("marker") or f"<{int(s['k'])}"
        for (r, c) in hidden:
            rows[r][ix[c]] = marker
        report["suppressed_primary"] = sum(1 for v in hidden.values() if v == "primary")
        report["suppressed_complementary"] = sum(1 for v in hidden.values() if v == "complementary")
        report["total_relationships_checked"] = n_constraints

    out_header = [c for c in header if actions.get(c) != "drop"]
    report["dropped_columns"] = [c for c in header if actions.get(c) == "drop"]
    needs_key = any(a == "hmac" or a.startswith("preserve") for c, a in actions.items() if c in ix)
    key = None
    if needs_key and not failures:
        key = tk.load_key(cfg.get("key_env", ""))
        report["key_fingerprint"] = tk.key_fingerprint(key)
    out_rows = []
    if not failures:
        masked = {c: 0 for c in out_header if c in actions}
        for row in rows:
            out = []
            for c in out_header:
                v = row[ix[c]]
                if c in actions:
                    label = (classes.get(c) or [c])[0].upper()
                    nv = apply_action(actions[c], v, label, key)
                    masked[c] += int(nv != v)
                    v = nv
                out.append(v)
            out_rows.append(out)
        report["masked_cells"] = masked
    return failures, out_header, out_rows, report


def _atomic_write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".safe-extract-")
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Make a query result fit to share, or refuse.")
    ap.add_argument("--config", required=True)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--input")
    src.add_argument("--db")
    ap.add_argument("--driver", default="sqlite3")
    ap.add_argument("--query")
    ap.add_argument("--registry")
    ap.add_argument("--report")
    ap.add_argument("--classes")
    ap.add_argument("--out", required=True)
    ap.add_argument("--manifest")
    ap.add_argument("--by", help="who is producing the extract (default: the OS user)")
    args = ap.parse_args(argv)
    try:
        cfg = load_json(args.config)
        sql = None
        if args.query:
            try:
                sql = Path(args.query).read_text(encoding="utf-8")
            except OSError as e:
                raise ConfigError(f"{args.query}: {e}")
        if args.db:
            if sql is None:
                raise ConfigError("--db needs --query")
            header, rows = run_query(args.db, sql, args.driver)
            input_sha = None
        else:
            header, rows = read_input_csv(args.input)
            input_sha = sha256_file(args.input)

        failures = []
        allow_source = {}
        if args.registry or args.report:
            if not (args.registry and args.report):
                raise ConfigError("--registry and --report go together")
            rep, allow = registry_columns(args.registry, args.report)
            allow_source = {"registry": args.registry, "registry_sha256": sha256_file(args.registry),
                            "report": args.report, "status": rep.get("status")}
            if rep.get("runnable") is False or rep.get("status") == "blocked":
                failures.append(f"registry: report {args.report} is blocked "
                                f"({rep.get('blocked_reason') or 'no reason given'})")
        elif cfg.get("allowed_columns"):
            allow = list(cfg["allowed_columns"])
            allow_source = {"config": "allowed_columns"}
        else:
            raise ConfigError("no allowlist: give --registry/--report or config allowed_columns")

        classes = dict((k, list(v)) for k, v in (cfg.get("classified") or {}).items())
        if args.classes:
            for col, cls in read_classes(args.classes, cfg.get("classes_object")).items():
                classes.setdefault(col, [])
                classes[col].extend(c for c in cls if c not in classes[col])

        more, out_header, out_rows, report = build(header, rows, cfg, allow, classes)
        failures = failures + more
    except tk.KeyMissing as e:
        sys.stderr.write(f"safe-extract: {e}\n")
        return 2
    except ConfigError as e:
        sys.stderr.write(f"safe-extract: {e}\n")
        return 2

    for f in failures:
        print(f"FAIL  {f}")
    if failures:
        print(f"REFUSED  {len(failures)} rule(s) failed; nothing was written")
        return 1

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(out_header)
    w.writerows(out_rows)
    data = buf.getvalue().encode("utf-8")
    out = Path(args.out)
    manifest = {
        "tool": "safe-extract", "version": VERSION,
        "when": now(), "who": args.by or getpass.getuser(),
        "query_sha256": sha256_bytes(sql.encode("utf-8")) if sql is not None else None,
        "input_sha256": input_sha,
        "config_sha256": sha256_file(args.config),
        "classes_sha256": sha256_file(args.classes) if args.classes else None,
        "allowlist": allow_source,
        "row_count": len(out_rows),
        "file": out.name, "file_sha256": sha256_bytes(data),
        "columns": out_header,
        "classes": {c: classes[c] for c in header if c in classes},
        "actions": {c: a for c, a in (cfg.get("column_actions") or {}).items() if c in header},
        "rules": {
            "trim": True, "allowlist": True, "classified_masked": True,
            "max_rows": cfg.get("max_rows"),
            "min_group_size": cfg.get("min_group_size"),
            "suppression": cfg.get("suppression"),
        },
        "counts": report,
    }
    _atomic_write(out, data)
    mpath = Path(args.manifest) if args.manifest else out.with_name(out.name + ".manifest.json")
    _atomic_write(mpath, json.dumps(manifest, indent=2).encode("utf-8"))
    print(f"PASS  {len(out_rows)} row(s), {len(out_header)} column(s); "
          f"{report.get('suppressed_primary', 0)} small cell(s) + "
          f"{report.get('suppressed_complementary', 0)} complementary suppressed")
    print(f"wrote {out} and {mpath}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
