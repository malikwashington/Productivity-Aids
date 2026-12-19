#!/usr/bin/env python3
"""query_profile.py - group query history by fingerprint, then rank by time, bytes, count or cost.

Answers "which few query shapes are eating the warehouse, and what do they cost?": every query is
fingerprinted (literals -> ?, IN-lists and VALUES rows collapsed, comments dropped, whitespace and
case normalised), so ten thousand runs of one dashboard query become one row. Each fingerprint gets
count, total/p50/p95/max duration, bytes scanned, users/roles, and an estimated cost.

Usage:
    python query_profile.py profile --in history.csv [--in more.json] [--config qp.json]
                                    [--rank time|bytes|count|cost] [--top 20]
                                    [--cost-per-tb 5.0 | --cost-per-hour 3.0]
                                    [--out report.md] [--json report.json] [--max-cost N]
    python query_profile.py fingerprint "select * from t where id = 42"

Inputs:
    --in         query history: CSV, JSON array, {"rows": [...]}, or JSONL. Repeatable. Fields
                 (aliases accepted, override via config "columns"): query_text, duration_ms,
                 bytes_scanned, user, role, started_at. See the vendor extract.sql files.
    --config     optional JSON (query-profile.example.json): columns map, duration_unit
                 (ms|us|s), cost basis, top, rank, exclude regexes.
    --cost-per-tb / --cost-per-hour
                 cost basis: $ per TB scanned (scan-priced engines) or $ per hour of
                 duration (compute-priced). Neither: cost columns are omitted.

Outputs:
    Markdown top-N to stdout (or --out); --json writes every fingerprint with its stats.

Exit codes: 0 ok, 1 estimated total cost above --max-cost, 2 bad input. Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

ALIASES = {
    "query_text": ["query_text", "query", "querytext", "statement_text", "sql_text", "text"],
    "duration_ms": ["duration_ms", "elapsed_ms", "total_elapsed_time", "total_duration_ms", "total_exec_time", "total_time", "duration"],
    "bytes_scanned": ["bytes_scanned", "read_bytes", "data_scanned_bytes", "scanned_bytes", "bytes"],
    "user": ["user", "user_name", "usename", "executed_by", "principal"],
    "role": ["role", "role_name", "warehouse_name", "workgroup"],
    "started_at": ["started_at", "start_time", "starttime", "submission_time", "execution_start"],
    "calls": ["calls", "execution_count"],
}
DURATION_FACTOR = {"ms": 1.0, "us": 0.001, "s": 1000.0}
IN_LIST = re.compile(r"\bin \( ?\?(?: ?, ?\?)* ?\)")
VALUES_ROWS = re.compile(r"(\bvalues \( ?\?(?: ?, ?\?)* ?\))(?: ?, ?\( ?\?(?: ?, ?\?)* ?\))*")
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
NUM = re.compile(r"[0-9]+(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?|\.[0-9]+")


class InputError(Exception):
    pass


def fingerprint(sql: str) -> str:
    """Normalise a query to its shape. String-literal and comment aware; quoted identifiers kept."""
    out, i, n = [], 0, len(sql or "")
    s = sql or ""
    while i < n:
        c = s[i]
        if c.isspace():
            out.append(" ")
            while i < n and s[i].isspace():
                i += 1
            continue
        if s.startswith("--", i):
            j = s.find("\n", i)
            i = n if j < 0 else j
            continue
        if s.startswith("/*", i):
            j = s.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
            continue
        if c == "'":
            j = i + 1
            while j < n:
                if s[j] == "'" and j + 1 < n and s[j + 1] == "'":
                    j += 2
                    continue
                if s[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if s[j] == "'":
                    break
                j += 1
            out.append("?")
            i = j + 1
            continue
        if c in '"`[':
            close = {'"': '"', "`": "`", "[": "]"}[c]
            j = s.find(close, i + 1)
            j = n - 1 if j < 0 else j
            out.append(s[i:j + 1])
            i = j + 1
            continue
        if c == "$" and i + 1 < n and s[i + 1].isdigit():
            j = i + 1
            while j < n and s[j].isdigit():
                j += 1
            out.append("?")
            i = j
            continue
        m = WORD.match(s, i)
        if m:
            out.append(m.group(0).lower())
            i = m.end()
            continue
        m = NUM.match(s, i)
        if m:
            out.append("?")
            i = m.end()
            continue
        out.append(c)
        i += 1
    text = "".join(out)
    text = re.sub(r" ?([(),=<>+*/-]) ?", r" \1 ", text)  # uniform spacing around punctuation
    text = re.sub(r"\s+", " ", text).strip().rstrip(";").strip()
    text = IN_LIST.sub("in ( ?+ )", text)
    text = VALUES_ROWS.sub(r"\1 , ...", text)  # 1 row or 500 rows: one shape
    return text


def fp_id(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def num(v, field, row_no) -> float:
    if v is None or v == "":
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        raise InputError(f"row {row_no}: {field} is not a number: {v!r}")


def read_rows(path: str) -> list:
    p = Path(path)
    try:
        raw = p.read_text(encoding="utf-8-sig")
    except OSError as e:
        raise InputError(f"cannot read {path}: {e}")
    if p.suffix.lower() == ".csv":
        return list(csv.DictReader(raw.splitlines()))
    raw_s = raw.strip()
    try:
        data = json.loads(raw_s)
    except ValueError:
        try:
            return [json.loads(line) for line in raw_s.splitlines() if line.strip()]
        except ValueError as e:
            raise InputError(f"{path} is not CSV, JSON or JSONL: {e}")
    if isinstance(data, dict):
        data = data.get("rows") or data.get("QueryExecutions") or []
    if not isinstance(data, list):
        raise InputError(f"{path}: expected a list of rows")
    return data


def resolve_columns(row_keys, override) -> dict:
    lower = {k.lower(): k for k in row_keys}
    m = {}
    for field, names in ALIASES.items():
        if field in override:
            m[field] = override[field]
            continue
        for a in names:
            if a in lower:
                m[field] = lower[a]
                break
    if "query_text" not in m:
        raise InputError(f"no query text column found; columns are {sorted(row_keys)}")
    return m


def percentile(values, p) -> float:
    """Linear-interpolated percentile of (value, weight) pairs. Weighted rows (aggregated history such
    as pg_stat_statements, where one row is `calls` executions of the mean) use weighted nearest-rank."""
    if not values:
        return 0.0
    if any(w != 1 for _, w in values):
        pairs, total, acc = sorted(values), sum(w for _, w in values), 0
        target = total * p / 100.0
        for v, w in pairs:
            acc += w
            if acc >= target:
                return v
        return pairs[-1][0]
    v = sorted(x for x, _ in values)
    k = (len(v) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def profile(rows, cfg) -> dict:
    factor = DURATION_FACTOR.get(cfg.get("duration_unit", "ms"))
    if factor is None:
        raise InputError("duration_unit must be ms, us or s")
    excludes = [re.compile(x, re.I) for x in cfg.get("exclude", [])]
    groups, cols = {}, None
    for i, r in enumerate(rows, 1):
        if cols is None:
            cols = resolve_columns(r.keys(), cfg.get("columns", {}))
        q = r.get(cols["query_text"]) or ""
        if not q.strip() or any(x.search(q) for x in excludes):
            continue
        text = fingerprint(q)
        g = groups.setdefault(text, {"fingerprint": text, "id": fp_id(text), "count": 0, "durations": [],
                                     "bytes": 0.0, "users": set(), "roles": set(), "first_seen": None,
                                     "last_seen": None, "sample": q.strip()[:300]})
        calls = (int(num(r.get(cols["calls"]), "calls", i)) or 1) if "calls" in cols else 1
        d = num(r.get(cols.get("duration_ms", "")), "duration_ms", i) * factor
        g["count"] += calls
        g["durations"].append((d / calls, calls))  # d is the total for the row
        g["bytes"] += num(r.get(cols.get("bytes_scanned", "")), "bytes_scanned", i)
        for f, key in (("user", "users"), ("role", "roles")):
            if r.get(cols.get(f, "")):
                g[key].add(str(r[cols[f]]))
        t = str(r.get(cols.get("started_at", ""), "") or "")
        if t:
            g["first_seen"] = min(g["first_seen"] or t, t)
            g["last_seen"] = max(g["last_seen"] or t, t)
    per_tb, per_hour = cfg.get("cost_per_tb"), cfg.get("cost_per_hour")
    out = []
    for g in groups.values():
        total = sum(v * w for v, w in g["durations"])
        cost = None
        if per_tb is not None:
            cost = g["bytes"] / 1e12 * float(per_tb)
        elif per_hour is not None:
            cost = total / 3.6e6 * float(per_hour)
        out.append({"id": g["id"], "fingerprint": g["fingerprint"], "sample": g["sample"], "count": g["count"],
                    "total_ms": round(total, 3), "p50_ms": round(percentile(g["durations"], 50), 3),
                    "p95_ms": round(percentile(g["durations"], 95), 3), "max_ms": round(max(v for v, _ in g["durations"]), 3),
                    "bytes_scanned": int(g["bytes"]), "users": sorted(g["users"]), "roles": sorted(g["roles"]),
                    "first_seen": g["first_seen"], "last_seen": g["last_seen"],
                    "est_cost": None if cost is None else round(cost, 4)})
    key = {"time": "total_ms", "bytes": "bytes_scanned", "count": "count", "cost": "est_cost"}[cfg.get("rank", "time")]
    if key == "est_cost" and per_tb is None and per_hour is None:
        raise InputError("--rank cost needs --cost-per-tb or --cost-per-hour")
    out.sort(key=lambda x: (-(x[key] or 0), x["id"]))
    totals = {"queries": sum(x["count"] for x in out), "fingerprints": len(out),
              "total_ms": round(sum(x["total_ms"] for x in out), 3),
              "bytes_scanned": sum(x["bytes_scanned"] for x in out),
              "est_cost": None if per_tb is None and per_hour is None
              else round(sum(x["est_cost"] for x in out), 4)}
    basis = f"${per_tb}/TB scanned" if per_tb is not None else f"${per_hour}/hour" if per_hour is not None else None
    return {"totals": totals, "rank": cfg.get("rank", "time"), "cost_basis": basis, "fingerprints": out}


def human_bytes(b) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(b) < 1000 or unit == "TB":
            return f"{b:.0f} {unit}" if unit == "B" else f"{b:.1f} {unit}"
        b /= 1000.0
    return str(b)


def to_markdown(res, top) -> str:
    t = res["totals"]
    cost = res["cost_basis"] is not None
    lines = ["# Query profile", "",
             f"- Queries: **{t['queries']}** in **{t['fingerprints']}** fingerprints",
             f"- Total duration: **{t['total_ms'] / 1000:.1f} s**; bytes scanned: **{human_bytes(t['bytes_scanned'])}**"]
    if cost:
        lines.append(f"- Estimated cost: **${t['est_cost']:.2f}** at {res['cost_basis']} (an estimate, not a bill)")
    lines += ["", f"Top {min(top, t['fingerprints'])} by **{res['rank']}**:", ""]
    hdr = ["#", "id", "count", "total s", "% time", "p50 ms", "p95 ms", "bytes"] + (["est $"] if cost else []) + ["fingerprint"]
    lines += ["| " + " | ".join(hdr) + " |", "|" + "---|" * len(hdr)]
    for n, f in enumerate(res["fingerprints"][:top], 1):
        share = 100.0 * f["total_ms"] / t["total_ms"] if t["total_ms"] else 0.0
        fp = f["fingerprint"][:120].replace("|", "\\|") + ("..." if len(f["fingerprint"]) > 120 else "")
        row = [str(n), f"`{f['id']}`", str(f["count"]), f"{f['total_ms'] / 1000:.1f}", f"{share:.1f}%",
               f"{f['p50_ms']:.0f}", f"{f['p95_ms']:.0f}", human_bytes(f["bytes_scanned"])]
        row += [f"{f['est_cost']:.2f}"] if cost else []
        lines.append("| " + " | ".join(row + [f"`{fp}`"]) + " |")
    lines += ["", "p50/p95 are per execution. A fingerprint with a high count and low p50 is a caching or "
              "batching candidate; a low count and high p95 is a tuning candidate."]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("profile")
    p.add_argument("--in", dest="inputs", action="append", required=True)
    p.add_argument("--config")
    p.add_argument("--rank", choices=["time", "bytes", "count", "cost"])
    p.add_argument("--top", type=int)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--cost-per-tb", type=float)
    g.add_argument("--cost-per-hour", type=float)
    p.add_argument("--out")
    p.add_argument("--json")
    p.add_argument("--max-cost", type=float)
    f = sub.add_parser("fingerprint")
    f.add_argument("sql")
    a = ap.parse_args(argv)
    if a.cmd == "fingerprint":
        fp = fingerprint(a.sql)
        print(f"{fp_id(fp)}  {fp}")
        return 0
    try:
        cfg = json.loads(Path(a.config).read_text(encoding="utf-8")) if a.config else {}
        for k in ("rank", "top", "cost_per_tb", "cost_per_hour"):
            if getattr(a, k) is not None:
                cfg[k] = getattr(a, k)
        if a.cost_per_tb is not None:
            cfg.pop("cost_per_hour", None)
        if a.cost_per_hour is not None:
            cfg.pop("cost_per_tb", None)
        rows = [r for path in a.inputs for r in read_rows(path)]
        if not rows:
            raise InputError("no rows in input")
        res = profile(rows, cfg)
    except (InputError, ValueError, OSError) as e:
        print(f"input error: {e}", file=sys.stderr)
        return 2
    md = to_markdown(res, int(cfg.get("top", 20)))
    if a.out:
        Path(a.out).write_text(md, encoding="utf-8")
    else:
        sys.stdout.write(md)
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=2), encoding="utf-8")
    if a.max_cost is not None and (res["totals"]["est_cost"] or 0) > a.max_cost:
        print(f"estimated cost {res['totals']['est_cost']} exceeds --max-cost {a.max_cost}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
