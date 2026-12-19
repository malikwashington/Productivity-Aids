#!/usr/bin/env python3
"""drift.py - compare a baseline sample with a current sample and say whether the features drifted.

Answers "does the data the model sees today still look like the data it was trained on?". Pure-Python
statistics, no numpy or scipy, so it runs anywhere Python does:

    numeric features      PSI (quantile or equal-width bins from the baseline)
                          two-sample Kolmogorov-Smirnov statistic D with an approximate p-value
    categorical features  PSI over category shares
                          chi-square test of homogeneity with p-value (regularized gamma)
    every feature         null-rate shift (absolute difference of null fractions)
    the frame             schema change (columns added / removed / changed kind)

Each check has a threshold; thresholds can be overridden per feature, and `null` disables a check.

Usage:
    python drift.py compare --baseline baseline.csv --current current.csv [--config cfg.json]
                            [--json report.json] [--md report.md]

Inputs:
    --baseline / --current   CSV samples with a header row. Null tokens: "", NA, N/A, null, None, NaN.
    --config                 optional JSON; reads its `drift` block (see model-registry-drift.example.json):
                             bins, binning (quantile|equal), defaults {psi, ks_pvalue, chi2_pvalue,
                             null_rate_delta}, features {<col>: {type, psi, ...}}, ignore [cols],
                             schema_change_fails (default true).

Outputs:
    Markdown report on stdout (or --md), JSON report with --json. One row per feature with each
    statistic and the checks it breached.

Exit codes: 0 no drift, 1 drift (any breach or failing schema change), 2 bad input.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import sys
from pathlib import Path

NULLS = {"", "na", "n/a", "null", "none", "nan"}
EPS = 1e-4  # floor for an empty bin share in PSI, so ln() stays finite
DEFAULTS = {"psi": 0.2, "ks_pvalue": 0.01, "chi2_pvalue": 0.01, "null_rate_delta": 0.05}


class BadInput(Exception):
    pass


# ----------------------------------------------------------------------------------- statistics
def psi_from_counts(expected, actual, eps: float = EPS) -> float:
    """Population Stability Index over aligned bin counts: sum((a - e) * ln(a / e)) on shares."""
    if len(expected) != len(actual):
        raise ValueError("bin counts must align")
    te, ta = sum(expected), sum(actual)
    if te == 0 or ta == 0:
        return 0.0
    total = 0.0
    for e, a in zip(expected, actual):
        pe, pa = max(e / te, eps), max(a / ta, eps)
        total += (pa - pe) * math.log(pa / pe)
    return total


def quantile(sorted_vals, q: float) -> float:
    """Linear-interpolation quantile (same as numpy's default) over pre-sorted values."""
    if not sorted_vals:
        raise ValueError("empty")
    pos = (len(sorted_vals) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def bin_edges(baseline, bins: int, binning: str = "quantile"):
    """Inner edges (len <= bins-1) derived from the baseline only."""
    vals = sorted(baseline)
    if not vals or bins < 2:
        return []
    if binning == "equal":
        lo, hi = vals[0], vals[-1]
        if lo == hi:
            return []
        edges = [lo + (hi - lo) * i / bins for i in range(1, bins)]
    elif binning == "quantile":
        edges = [quantile(vals, i / bins) for i in range(1, bins)]
    else:
        raise BadInput(f"binning must be quantile or equal, got {binning!r}")
    out = []
    for e in edges:  # ties in the baseline collapse bins rather than creating empty ones
        if not out or e > out[-1]:
            out.append(e)
    return out


def bucketize(values, edges):
    counts = [0] * (len(edges) + 1)
    for v in values:
        counts[bisect.bisect_left(edges, v)] += 1  # bin i holds (edge[i-1], edge[i]]
    return counts


def ks_statistic(a, b) -> float:
    """Two-sample KS statistic D = sup |F_a(x) - F_b(x)|."""
    a, b = sorted(a), sorted(b)
    n, m = len(a), len(b)
    if n == 0 or m == 0:
        return 0.0
    i = j = 0
    d = 0.0
    while i < n and j < m:
        x = min(a[i], b[j])
        while i < n and a[i] == x:
            i += 1
        while j < m and b[j] == x:
            j += 1
        d = max(d, abs(i / n - j / m))
    return d


def ks_pvalue(d: float, n: int, m: int) -> float:
    """Asymptotic Kolmogorov distribution with the Stephens small-sample correction.

    Approximate: reliable for n*m/(n+m) >= ~4; conservative-ish below that.
    """
    if n == 0 or m == 0:
        return 1.0
    en = math.sqrt(n * m / (n + m))
    lam = (en + 0.12 + 0.11 / en) * d
    if lam < 1e-8:
        return 1.0
    total, sign = 0.0, 1.0
    for j in range(1, 101):
        term = sign * math.exp(-2.0 * j * j * lam * lam)
        total += term
        if abs(term) < 1e-12:
            break
        sign = -sign
    return min(1.0, max(0.0, 2.0 * total))


def _gamma_series(a: float, x: float) -> float:
    s = term = 1.0 / a
    ap = a
    for _ in range(1000):
        ap += 1
        term *= x / ap
        s += term
        if abs(term) < abs(s) * 1e-15:
            break
    return s * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gamma_cf(a: float, x: float) -> float:
    tiny = 1e-300
    b = x + 1 - a
    c = 1 / tiny
    d = 1 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = tiny if abs(d) < tiny else d
        c = b + an / c
        c = tiny if abs(c) < tiny else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def gammaincc(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x)."""
    if x <= 0:
        return 1.0
    if x < a + 1:
        return 1.0 - _gamma_series(a, x)
    return _gamma_cf(a, x)


def chi2_sf(x: float, dof: int) -> float:
    return gammaincc(dof / 2.0, x / 2.0) if dof > 0 else 1.0


def chi_square(base_counts: dict, cur_counts: dict):
    """Chi-square test of homogeneity on a 2 x K table. Returns (chi2, dof, p)."""
    cats = sorted(set(base_counts) | set(cur_counts))
    nb, nc = sum(base_counts.values()), sum(cur_counts.values())
    if nb == 0 or nc == 0 or len(cats) < 2:
        return 0.0, 0, 1.0
    n = nb + nc
    stat = 0.0
    for c in cats:
        col = base_counts.get(c, 0) + cur_counts.get(c, 0)
        for obs, rowtot in ((base_counts.get(c, 0), nb), (cur_counts.get(c, 0), nc)):
            exp = rowtot * col / n
            stat += (obs - exp) ** 2 / exp
    dof = len(cats) - 1
    return stat, dof, chi2_sf(stat, dof)


# ----------------------------------------------------------------------------------- data
def read_csv(path: str):
    p = Path(path)
    if not p.is_file():
        raise BadInput(f"file not found: {path}")
    with open(p, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            raise BadInput(f"{path} has no header row")
        cols = list(reader.fieldnames)
        data = {c: [] for c in cols}
        for row in reader:
            for c in cols:
                v = row.get(c)
                data[c].append(None if v is None or v.strip().lower() in NULLS else v.strip())
    return cols, data


def to_float(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def infer_kind(values) -> str:
    present = [v for v in values if v is not None]
    if not present:
        return "empty"
    return "numeric" if all(to_float(v) is not None for v in present) else "categorical"


def null_rate(values) -> float:
    return (sum(1 for v in values if v is None) / len(values)) if values else 0.0


# ----------------------------------------------------------------------------------- compare
def compare(base_cols, base, cur_cols, cur, cfg: dict) -> dict:
    dcfg = cfg.get("drift", cfg) if cfg else {}
    bins = int(dcfg.get("bins", 10))
    binning = dcfg.get("binning", "quantile")
    defaults = dict(DEFAULTS)
    defaults.update(dcfg.get("defaults", {}))
    per_feature = dcfg.get("features", {})
    ignore = set(dcfg.get("ignore", []))
    schema_fails = dcfg.get("schema_change_fails", True)

    added = [c for c in cur_cols if c not in base and c not in ignore]
    removed = [c for c in base_cols if c not in cur and c not in ignore]
    kind_changes = []
    features = []
    for col in base_cols:
        if col in ignore or col not in cur:
            continue
        fcfg = per_feature.get(col, {})
        th = dict(defaults)
        th.update({k: v for k, v in fcfg.items() if k in DEFAULTS})
        bk, ck = infer_kind(base[col]), infer_kind(cur[col])
        kind = fcfg.get("type") or bk
        if kind not in ("numeric", "categorical", "empty"):
            raise BadInput(f"features.{col}.type must be numeric or categorical")
        if "type" not in fcfg and ck not in (bk, "empty") and bk != "empty":
            kind_changes.append({"column": col, "baseline": bk, "current": ck})
        rec = {"feature": col, "kind": kind, "n_baseline": len(base[col]), "n_current": len(cur[col]),
               "null_rate_baseline": round(null_rate(base[col]), 6),
               "null_rate_current": round(null_rate(cur[col]), 6), "breaches": []}
        rec["null_rate_delta"] = round(abs(rec["null_rate_current"] - rec["null_rate_baseline"]), 6)
        if th["null_rate_delta"] is not None and rec["null_rate_delta"] > th["null_rate_delta"]:
            rec["breaches"].append(f"null_rate_delta {rec['null_rate_delta']} > {th['null_rate_delta']}")
        if kind == "numeric":
            bv = [f for f in (to_float(v) for v in base[col]) if f is not None]
            cv = [f for f in (to_float(v) for v in cur[col]) if f is not None]
            edges = bin_edges(bv, bins, binning)
            rec["psi"] = round(psi_from_counts(bucketize(bv, edges), bucketize(cv, edges)), 6)
            d = ks_statistic(bv, cv)
            rec["ks_d"] = round(d, 6)
            rec["ks_pvalue"] = round(ks_pvalue(d, len(bv), len(cv)), 6)
            if th["ks_pvalue"] is not None and bv and cv and rec["ks_pvalue"] < th["ks_pvalue"]:
                rec["breaches"].append(f"ks_pvalue {rec['ks_pvalue']} < {th['ks_pvalue']}")
        elif kind == "categorical":
            bc, cc = {}, {}
            for v in base[col]:
                if v is not None:
                    bc[v] = bc.get(v, 0) + 1
            for v in cur[col]:
                if v is not None:
                    cc[v] = cc.get(v, 0) + 1
            cats = sorted(set(bc) | set(cc))
            rec["psi"] = round(psi_from_counts([bc.get(c, 0) for c in cats], [cc.get(c, 0) for c in cats]), 6)
            stat, dof, p = chi_square(bc, cc)
            rec.update({"chi2": round(stat, 6), "chi2_dof": dof, "chi2_pvalue": round(p, 6)})
            rec["new_categories"] = sorted(set(cc) - set(bc))
            if th["chi2_pvalue"] is not None and p < th["chi2_pvalue"]:
                rec["breaches"].append(f"chi2_pvalue {rec['chi2_pvalue']} < {th['chi2_pvalue']}")
        if "psi" in rec and th["psi"] is not None and rec["psi"] > th["psi"]:
            rec["breaches"].insert(0, f"psi {rec['psi']} > {th['psi']}")
        rec["drift"] = bool(rec["breaches"])
        rec["thresholds"] = th
        features.append(rec)

    schema = {"added": added, "removed": removed, "kind_changed": kind_changes}
    schema_changed = bool(added or removed or kind_changes)
    drift = any(f["drift"] for f in features) or (schema_changed and schema_fails)
    return {"drift": drift, "schema": schema, "schema_changed": schema_changed,
            "features_checked": len(features),
            "features_drifted": [f["feature"] for f in features if f["drift"]],
            "settings": {"bins": bins, "binning": binning}, "features": features}


def fmt(v):
    return "" if v is None else str(v)


def render_md(rep: dict) -> str:
    lines = ["# Drift report", "",
             f"**Result:** {'DRIFT' if rep['drift'] else 'no drift'} - "
             f"{len(rep['features_drifted'])} of {rep['features_checked']} features drifted "
             f"(bins={rep['settings']['bins']}, {rep['settings']['binning']})", ""]
    s = rep["schema"]
    if rep["schema_changed"]:
        lines += ["## Schema change", ""]
        if s["added"]:
            lines.append(f"- added: {', '.join(s['added'])}")
        if s["removed"]:
            lines.append(f"- removed: {', '.join(s['removed'])}")
        for k in s["kind_changed"]:
            lines.append(f"- kind changed: {k['column']} {k['baseline']} -> {k['current']}")
        lines.append("")
    lines += ["## Features", "",
              "| Feature | Kind | PSI | KS D | KS p | chi2 | chi2 p | null b->c | Drift | Breaches |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for f in rep["features"]:
        lines.append(f"| {f['feature']} | {f['kind']} | {fmt(f.get('psi'))} | {fmt(f.get('ks_d'))} | "
                     f"{fmt(f.get('ks_pvalue'))} | {fmt(f.get('chi2'))} | {fmt(f.get('chi2_pvalue'))} | "
                     f"{f['null_rate_baseline']}->{f['null_rate_current']} | {'YES' if f['drift'] else 'no'} | "
                     f"{'; '.join(f['breaches'])} |")
    lines.append("")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="baseline vs current sample drift check")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compare")
    c.add_argument("--baseline", required=True)
    c.add_argument("--current", required=True)
    c.add_argument("--config")
    c.add_argument("--json")
    c.add_argument("--md")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    try:
        cfg = {}
        if args.config:
            try:
                cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise BadInput(f"config unreadable: {exc}")
        bc, bd = read_csv(args.baseline)
        cc, cd = read_csv(args.current)
        rep = compare(bc, bd, cc, cd, cfg)
    except BadInput as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    md = render_md(rep)
    if args.json:
        Path(args.json).write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    if args.md:
        Path(args.md).write_text(md, encoding="utf-8")
    else:
        print(md)
    return 1 if rep["drift"] else 0


if __name__ == "__main__":
    sys.exit(main())
