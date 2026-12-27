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
    classified  a column classified sensitive (column-classify's column_classes.csv, plus config
                `classified`) gets its classes' `release` rule from the client policy (--policy,
                data-classes), or the override column-classify recorded for it. A class with no
                release rule fails. Other columns may take an action from config `column_actions`.
    row cap     more than max_rows rows fails (an extract that size is a copy, not an extract).
    group size  aggregate columns from a group smaller than min_group_size.k are blanked (or the
                run fails, with action "fail").
    small cell  counts below k are written as "<k". Complementary suppression then hides a second
                cell in any total relationship (group total row, or row total column) that has
                exactly one hidden cell, so the hidden value cannot be recovered by subtraction.

Usage:
    python safe_extract.py --config safe-extract.json --policy policy.json --input result.csv [--query q.sql]
                           --out share.csv --source-env prod --target-env partner
    python safe_extract.py --config safe-extract.json --policy policy.json --db data.sqlite --query q.sql
                           --out share.csv [--registry reports.json --report RPT-001]
                           [--classes column_classes.csv] [--manifest share.manifest.json] [--by <operator>]
                           --source-env prod --target-env partner

Inputs:
    --config     rules (copy safe-extract.example.json); holds only the NAME of the key env var
    --policy     the client policy (data-classes); a classified column gets its classes' release rule
    --input      a CSV result to make shareable, or --db + --query to run a DB-API query
                 (--driver, default sqlite3, imported lazily)
    --query      the SQL behind the extract; its sha256 goes in the manifest
    --registry / --report   take the column allowlist from a report-registry reports.json entry
    --classes    column-classify's column_classes.csv, written under --policy (matched on column
                 name, ignoring case and quoting, as is config `classified`; config classes_object
                 restricts it to one object)

Outputs:
    --out        the shareable CSV - written only when every rule passes
    --manifest   (default <out>.manifest.json) a redaction manifest written by column-actions:
                 policy, destination release, input and output sha256, flow (--source-env and
                 --target-env, both required), counts, plus query sha256, row count, columns, classes, actions, who
    stdout       one line per rule

Exit codes: 0 written, 1 a rule failed (nothing written), 2 bad input or config, missing key, a
            classification made under another policy, an unknown class, or an action safe-extract
            cannot apply (fake, date_shift).
Needs column-actions, data-classes and column-classify, found by name through `_kitpath`.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import getpass
import hashlib
import importlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402

try:
    sys.path.insert(0, str(resolve("column-actions", start=HERE)))
    sys.path.insert(0, str(resolve("data-classes", start=HERE)))
    from column_actions import actions, manifest, tokenizer as tk  # noqa: E402
    from column_actions.actions import VOCABULARY, ActionError  # noqa: E402
    from column_actions.resolve import Resolution  # noqa: E402
    from data_classes.policy import PolicyError, load_policy  # noqa: E402

    _spec = importlib.util.spec_from_file_location("column_classify",
                                                   str(resolve("column-classify", "column_classify", start=HERE)))
    column_classify = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(column_classify)
except LookupError as exc:  # a required module is not in the registry: bad input, exit 2
    if __name__ != "__main__":
        raise
    print(f"safe-extract: required module missing: {exc}", file=sys.stderr)
    sys.exit(2)

VERSION = "0.1.0"
DESTINATION = "release"
# An extract leaves the governed environment: no invented values (fake) and no per-entity shift
# (date_shift needs the entity column to travel with it).
SAFE_EXTRACT_SUPPORTS = frozenset(VOCABULARY) - {"fake", "date_shift"}
ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
WS = re.compile(r"\s+")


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


def _suggest(spec: str) -> str:
    """The action object for an old `name:arg` string, for the error message."""
    name, _, arg = spec.partition(":")
    obj = {"action": name}
    if name in ("mask", "preserve") and arg.isdigit():
        obj["keep_last"] = int(arg)
    elif name == "generalize":
        how, _, n = arg.partition(":")
        obj["how"] = how
        if n.isdigit():
            obj["n"] = int(n)
    return json.dumps(obj)


def config_action(col: str, spec):
    """A `column_actions` entry as an action object. The old `mask:4` strings are a hard break."""
    where = f"column_actions.{col}"
    if isinstance(spec, str) and ":" in spec:
        raise ConfigError(f"{where}: {spec!r} is the old string form; write an action object: {_suggest(spec)}")
    return actions.normalise(spec, where=where)


def plan_columns(header, cfg, classes, policy):
    """Resolve one release action per extract column. Returns (plan, labels, classified, failures).

    plan: {column: Resolution}. A column gets the release rule of its classes (from `classes`, the
    column_classes.csv rows, plus config `classified`) or its recorded override; a column nothing
    classified takes the policy's `unclassified` release rule (keep without one), or its config
    `column_actions` entry where that is stricter; the two at one rank but different raise
    ConfigError. A classified column may not also have a config action (ConfigError): its action
    is the policy's. A column name under several objects must resolve to the same action and token
    label under each, or ConfigError names them.
    failures: one line per column whose class has no release rule (such a column resolves to drop).
    """
    explicit = {c: config_action(c, a) for c, a in (cfg.get("column_actions") or {}).items()}
    extra = cfg.get("classified") or {}
    if not isinstance(extra, dict) or not all(isinstance(v, list) for v in extra.values()):
        raise ConfigError("classified must map a column to a list of class names")
    extra_by = {}                          # config `classified`, matched like the classes file
    for c, v in extra.items():
        extra_by.setdefault(column_classify.fold(c), []).extend(v)
    plan, labels, classified, failures = {}, {}, {}, []
    for col in header:
        mine = extra_by.get(column_classify.fold(col))
        rows = list(classes.rows_for(col) if classes else ()) or (
            [column_classify.Classification("config:classified", col, (), (), "")] if mine is not None else [])
        # config `classified` first: the first class is the token label, as before the move
        rows = [r._replace(classes=tuple(dict.fromkeys(tuple(mine or ()) + r.classes))) for r in rows]
        found = [(r, column_classify.resolve_for(r, policy, DESTINATION)) for r in rows]
        cls = list(dict.fromkeys(c for r in rows for c in r.classes))
        if cls:
            classified[col] = cls
        res, label = column_classify.resolve_unclassified(policy, DESTINATION), col.upper()
        missing = sorted({g for _, x in found for g in x.gaps})
        if missing:
            failures.append(f"classified: column {col} ({';'.join(cls)}) has no {DESTINATION} rule for class "
                            f"{', '.join(missing)}")
            res = Resolution({"action": "drop"}, "fail_closed", tuple(missing))
        elif found:
            keyed = [(r, x, x.action.get("label") or (r.classes[0] if r.classes else col).upper()) for r, x in found]
            _, res, label = keyed[0]
            if any((x.action, lab) != (res.action, label) for _, x, lab in keyed[1:]):
                objects = ", ".join(f"{r.object} ({json.dumps(x.action, sort_keys=True)} label {lab} from {x.source})"
                                    for r, x, lab in keyed)
                raise ConfigError(f"column {col} resolves differently under {objects}; set classes_object "
                                  f"in the config to the object this extract comes from")
        if col in explicit:
            if res.source != "unclassified":
                raise ConfigError(f"column_actions.{col}: column {col} is classified ({res.source}); its action "
                                  f"is the policy's {DESTINATION} rule, or an override in column-classify "
                                  f"(columns.<object>.<column>.overrides)")
            mine = explicit[col]
            if actions.rank(mine) == actions.rank(res.action) and mine != res.action:
                raise ConfigError(f"column_actions.{col}: {json.dumps(mine, sort_keys=True)} and the policy's "
                                  f"unclassified {DESTINATION} rule {json.dumps(res.action, sort_keys=True)} "
                                  f"are equally strict; make them agree")
            if actions.stricter(mine, res.action) is mine:
                res = Resolution(mine, "config:column_actions", ())
        actions.require_supported(res.action, SAFE_EXTRACT_SUPPORTS, tool="safe-extract",
                                  where=f"column {col} ({res.source}, destination {DESTINATION})")
        plan[col], labels[col] = res, label
    return plan, labels, classified, failures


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


def build(header, rows, cfg, allow, plan, labels, failures=()):
    """Run every rule. `plan` and `labels` come from plan_columns; `failures` are the ones found so
    far. Returns (failures, out_header, out_rows, report)."""
    failures, report = list(failures), {}
    report["trim_changed_cells"] = trim_pass(rows)
    acts = {c: plan[c].action for c in header}

    allowed = set(allow)
    for c in header:
        if c not in allowed and acts[c]["action"] != "drop":
            failures.append(f"allowlist: column {c} is not allowed for this extract")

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

    out_header = [c for c in header if acts[c]["action"] != "drop"]
    report["dropped_columns"] = [c for c in header if acts[c]["action"] == "drop"]
    needs_key = any(acts[c]["action"] in actions.KEYED for c in out_header)
    key = None
    if needs_key and not failures:
        key = tk.load_key(cfg.get("key_env", ""))
        report["key_fingerprint"] = tk.key_fingerprint(key)
    out_rows = []
    if not failures:
        masked = {c: 0 for c in out_header if acts[c]["action"] != "keep"}
        for row in rows:
            out = []
            for c in out_header:
                v = row[ix[c]]
                if c in masked:
                    nv = actions.apply(v, acts[c], key=key, label=labels[c])
                    masked[c] += int(nv != v)
                    v = "" if nv is None else nv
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


def _write_manifest_atomic(path: Path, **fields):
    """column-actions' writer, into a temp file that replaces `path` only when complete."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".safe-extract-")
    os.close(fd)
    try:
        manifest.write_manifest(tmp, **fields)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Make a query result fit to share, or refuse.")
    ap.add_argument("--config", required=True)
    ap.add_argument("--policy", required=True, help="the client policy (data-classes)")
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
    ap.add_argument("--source-env", required=True,
                    help="environment the data comes from, recorded as the manifest's flow")
    ap.add_argument("--target-env", required=True,
                    help="where the extract goes, recorded as the manifest's flow")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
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

        if len(set(header)) != len(header):
            raise ConfigError("the extract has duplicate column names")
        policy = load_policy(args.policy)
        classes = None
        if args.classes:
            obj = cfg.get("classes_object")
            classes = column_classify.load_classes(args.classes, object=obj)
            if obj and not classes.rows:
                raise ConfigError(f"{args.classes} has no row for classes_object {obj}")
            column_classify.require_policy(classes, policy)
        plan, labels, classified, gaps = plan_columns(header, cfg, classes, policy)
        failures, out_header, out_rows, report = build(header, rows, cfg, allow, plan, labels, failures + gaps)
    except (tk.KeyMissing, ConfigError, ActionError, PolicyError, column_classify.ClassifyError) as e:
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
    _atomic_write(out, data)
    mpath = Path(args.manifest) if args.manifest else out.with_name(out.name + ".manifest.json")
    query_sha = sha256_bytes(sql.encode("utf-8")) if sql is not None else None
    fingerprint = report.pop("key_fingerprint", None)
    _write_manifest_atomic(
        mpath, tool="safe-extract", version=VERSION, destination=DESTINATION,
        policy=(policy.version, policy.sha256),
        inputs=[{"path": str(args.input), "sha256": input_sha}] if args.input
        else [{"query": str(args.query), "sha256": query_sha}],
        outputs=[{"path": str(args.out), "sha256": sha256_bytes(data)}],
        counts={k: v for k, v in report.items() if isinstance(v, int)},
        key_fingerprint=fingerprint,
        flow={"source_env": args.source_env, "target_env": args.target_env}, now=now(),
        extra={
            "who": args.by or getpass.getuser(),
            "query_sha256": query_sha,
            "config_sha256": sha256_file(args.config),
            "classes_sha256": sha256_file(args.classes) if args.classes else None,
            "allowlist": allow_source,
            "row_count": len(out_rows),
            "columns": out_header,
            "classes": {c: classified[c] for c in header if c in classified},
            "actions": {c: plan[c].action for c in header},
            "sources": {c: plan[c].source for c in header},
            "masked_cells": report.get("masked_cells", {}),
            "dropped_columns": report.get("dropped_columns", []),
            "rules": {
                "trim": True, "allowlist": True, "classified_masked": True,
                "max_rows": cfg.get("max_rows"),
                "min_group_size": cfg.get("min_group_size"),
                "suppression": cfg.get("suppression"),
            },
        })
    print(f"PASS  {len(out_rows)} row(s), {len(out_header)} column(s); "
          f"{report.get('suppressed_primary', 0)} small cell(s) + "
          f"{report.get('suppressed_complementary', 0)} complementary suppressed")
    print(f"wrote {out} and {mpath}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
