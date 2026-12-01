"""The free signal: how much the grader disagrees with itself across the N passes of
one record, rolled up to a single run-level number.

It costs nothing (the per-pass scores already exist) and catches the most common
regression, an edit that makes the grader noisier. It cannot catch a systematic shift
where every pass agrees on a new answer; that needs a re-grade (`compare`).

A record graded fewer than two times has no spread. It is excluded, not counted as 0:
"one pass" and "three passes that agreed perfectly" would otherwise be the same number,
and in a mostly single-pass store the zeros dominate and report a permanently quiet
grader. `coverage` says how many records the number rests on, and below the minimums
the aggregate is marked `low_coverage` and `delta` refuses to compare it.
"""
from __future__ import annotations

from .records import number

__all__ = ["MIN_COVERAGE_N", "MIN_COVERAGE_PCT", "MAX_MEAN_INCREASE",
           "MAX_OVER_WARN_INCREASE", "pass_spread", "max_spread", "aggregate", "delta"]

# Below either of these the aggregate describes a corner of the run, not the run.
# 30 is the usual smallest useful sample.
MIN_COVERAGE_N = 30
MIN_COVERAGE_PCT = 0.05

# Breach limits for `delta`, in grade points on a 0-100 scale (rescale for other
# scales) and in share of measured records above `spread_warn`.
MAX_MEAN_INCREASE = 2.0
MAX_OVER_WARN_INCREASE = 0.05


def _pass_values(item):
    """`(grade, dimensions)` for one pass; raises ValueError on a non-numeric value."""
    if isinstance(item, dict):
        grade = item.get("grade")
        if grade is not None and number(grade) is None:
            raise ValueError
        dims = item.get("dimensions")
        if dims is not None:
            if not isinstance(dims, dict) or any(number(v) is None for v in dims.values()):
                raise ValueError
            dims = {str(k): number(v) for k, v in dims.items()}
        return number(grade), dims
    if number(item) is None:
        raise ValueError
    return number(item), None


def pass_spread(passes) -> dict | None:
    """`{"grade": max-min or None, "dimensions": {name: max-min}}` across the passes, or
    None when there is no trustworthy measurement: fewer than two passes, any
    non-numeric value, or passes that disagree on which fields they carry. A partly
    parseable record is dropped whole rather than averaged over the half that parsed."""
    if not isinstance(passes, list) or len(passes) < 2:
        return None
    try:
        parsed = [_pass_values(p) for p in passes]
    except ValueError:
        return None
    grades = [g for g, _ in parsed]
    dims = [d for _, d in parsed]
    if any(g is None for g in grades) and any(g is not None for g in grades):
        return None
    if any(d is None for d in dims) and any(d is not None for d in dims):
        return None
    if dims[0] is not None and any(set(d) != set(dims[0]) for d in dims):
        return None
    grade_range = None if grades[0] is None else max(grades) - min(grades)
    dim_ranges = {}
    if dims[0]:
        dim_ranges = {name: max(d[name] for d in dims) - min(d[name] for d in dims)
                      for name in sorted(dims[0])}
    if grade_range is None and not dim_ranges:
        return None
    return {"grade": grade_range, "dimensions": dim_ranges}


def max_spread(record) -> float | None:
    """The worst spread on one record. Max over dimensions, not their mean: one
    dimension swinging 20 points is a disagreement even if the others agreed."""
    spread = pass_spread(record.get("passes")) if isinstance(record, dict) else None
    if spread is None:
        return None
    if spread["dimensions"]:
        return max(spread["dimensions"].values())
    return spread["grade"]


def _pct(ordered: list, q: float) -> float:
    # Nearest rank: defined for n == 1, which statistics.quantiles is not.
    return ordered[min(max(int(round(q * (len(ordered) - 1))), 0), len(ordered) - 1)]


def _stats(values: list) -> dict:
    if not values:
        return {"n": 0, "mean": None, "median": None, "p90": None, "max": None}
    ordered = sorted(values)
    return {"n": len(ordered), "mean": round(sum(ordered) / len(ordered), 4),
            "median": round(_pct(ordered, 0.5), 4), "p90": round(_pct(ordered, 0.9), 4),
            "max": round(ordered[-1], 4)}


def aggregate(records, *, spread_warn: float | None = None) -> dict:
    """Run-level roll-up of within-record spread. `over_warn` counts measured records
    whose max spread exceeds `spread_warn`; it is recomputed here rather than read off
    any stored "disagreement" flag, which was set under whatever threshold applied at
    grading time and would make two runs answer different questions."""
    measured, by_dim, total = [], {}, 0
    for record in records or ():
        total += 1
        spread = pass_spread(record.get("passes")) if isinstance(record, dict) else None
        if spread is None:
            continue
        measured.append(max(spread["dimensions"].values()) if spread["dimensions"]
                        else spread["grade"])
        for name, value in spread["dimensions"].items():
            by_dim.setdefault(name, []).append(value)

    coverage = len(measured) / total if total else 0.0
    over_warn = (None if spread_warn is None
                 else sum(1 for v in measured if v > spread_warn))
    return {
        "kind": "drift_spread",
        "records": total,
        "measured": len(measured),
        "unmeasured": total - len(measured),
        "coverage": round(coverage, 4),
        "low_coverage": len(measured) < MIN_COVERAGE_N or coverage < MIN_COVERAGE_PCT,
        "max_spread": _stats(measured),
        "by_dimension": {name: _stats(v) for name, v in sorted(by_dim.items())},
        "spread_warn": spread_warn,
        "over_warn": over_warn,
        "over_warn_rate": (round(over_warn / len(measured), 4)
                           if over_warn is not None and measured else None),
    }


def _move(before, after):
    return None if before is None or after is None else round(after - before, 4)


def delta(before: dict, after: dict, *, max_mean_increase: float = MAX_MEAN_INCREASE,
          max_over_warn_increase: float = MAX_OVER_WARN_INCREASE) -> dict:
    """Movement between two `aggregate()` results and whether it is a breach.

    Only a noisier grader breaches. One that got quieter is not a regression, and
    flagging it would train people to ignore the signal."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return {"comparable": False, "breach": False, "breaches": [],
                "reasons": ["one side is not a spread aggregate"]}
    reasons = []
    for side, doc in (("before", before), ("after", after)):
        if not doc.get("measured"):
            reasons.append(f"{side} has no measured spreads (single-pass grading)")
        elif doc.get("low_coverage"):
            reasons.append(f"{side} is low-coverage ({doc.get('measured')} of "
                           f"{doc.get('records')} records, "
                           f"{100 * (doc.get('coverage') or 0):.1f}%)")
    if (before.get("spread_warn") is not None and after.get("spread_warn") is not None
            and before["spread_warn"] != after["spread_warn"]):
        reasons.append(f"spread_warn changed {before['spread_warn']} -> "
                       f"{after['spread_warn']}; the over-warn rates answer different questions")

    mean_move = _move((before.get("max_spread") or {}).get("mean"),
                      (after.get("max_spread") or {}).get("mean"))
    p90_move = _move((before.get("max_spread") or {}).get("p90"),
                     (after.get("max_spread") or {}).get("p90"))
    rate_move = _move(before.get("over_warn_rate"), after.get("over_warn_rate"))

    breaches = []
    if not reasons:
        if mean_move is not None and mean_move > max_mean_increase:
            breaches.append(f"mean max-spread rose {mean_move:+.2f} (limit +{max_mean_increase})")
        if rate_move is not None and rate_move > max_over_warn_increase:
            breaches.append(f"share above spread_warn rose {rate_move:+.3f} "
                            f"(limit +{max_over_warn_increase})")
    return {"comparable": not reasons, "reasons": reasons, "mean_move": mean_move,
            "p90_move": p90_move, "over_warn_rate_move": rate_move,
            "breach": bool(breaches), "breaches": breaches}
