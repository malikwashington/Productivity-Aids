"""The paid signal: re-grade sampled records and compare against their stored grades.

A moved grade means nothing until you know what changed underneath it:

    fingerprints identical (or only the grader changed) + grade moved  -> DRIFT
    rubric or input changed + grade moved            -> EXPECTED_CHANGE; the finding
                                                        is which records moved
    fingerprint missing, null, one-sided, or a
    different number of passes                       -> INCONCLUSIVE

INCONCLUSIVE is returned instead of comparing anyway because the delta would be large,
confident and wrong. The typical case: stored grades are single-pass and the re-grade
averages three passes. Averaging pulls toward the centre, so the delta measures the
baseline's own noise, not drift. A null hash is "unknown", not "unchanged"; treating
null == null as equal is how a drift tool talks itself into a verdict. INCONCLUSIVE
breaches by default, so an instrument that could not conclude is never read as a clean
bill of health.
"""
from __future__ import annotations

import copy

from . import shadow
from .records import band_of, grade_of, index_by_id, number, pass_count, record_id, validate_cuts
from .sample import DEFAULT_BAND_CUTS

__all__ = ["VERDICTS", "REQUIRED_KEYS", "EXPECTED_CHANGE_KEYS", "MAX_MEAN_DELTA",
           "MAX_BAND_FLIP_RATE", "MAX_MISSING_RATE", "compare_fingerprints",
           "regrade_sample", "compare_grades", "check"]

VERDICTS = ("MATCH", "DRIFT", "EXPECTED_CHANGE", "INCONCLUSIVE")

# Must be present and non-null on both sides before a pair is comparable.
REQUIRED_KEYS = ("rubric", "model", "input")
# A change in these means the grader was asked a different question, so movement is
# the edit taking effect. A model change is deliberately not here: "does the new model
# grade like the old one" is exactly the drift question.
EXPECTED_CHANGE_KEYS = ("rubric", "input")

# Grade points on a 0-100 scale; rescale for other scales. Over ~50 records a 3-point
# mean shift is well outside single-pass jitter.
MAX_MEAN_DELTA = 3.0
# Some flips are expected for records near a cut; a fifth of the sample is not.
MAX_BAND_FLIP_RATE = 0.20
# Above this share of sampled records without a usable re-grade, the answered subset is
# no longer the stratified sample that was drawn, and a mean over it describes whatever
# happened to come back.
MAX_MISSING_RATE = 0.10

_PASSES_KEY = "passes"


def compare_fingerprints(stored, current, *, required=REQUIRED_KEYS,
                         expected_change_keys=EXPECTED_CHANGE_KEYS) -> dict:
    """Key-by-key comparison of two fingerprint dicts. The pass count is left to
    `compare_grades`, which also reads it from the record's `passes`."""
    reasons, changed = [], []
    for side, fp in (("stored", stored), ("re-grade", current)):
        if not isinstance(fp, dict) or not fp:
            reasons.append(f"{side} record has no fingerprint")
    if reasons:
        return {"comparable": False, "reasons": reasons, "changed": [],
                "expected_change": False}
    for key in required:
        for side, fp in (("stored", stored), ("re-grade", current)):
            if key not in fp:
                reasons.append(f"{side} fingerprint has no {key!r}")
    for key in sorted((set(stored) | set(current)) - {_PASSES_KEY}):
        a, b = stored.get(key), current.get(key)
        if key not in stored or key not in current:
            if key not in required:
                reasons.append(f"{key!r} is in only one fingerprint")
        elif a is None or b is None:
            reasons.append(f"{key!r} is null: unknown is not 'unchanged'")
        elif a != b:
            changed.append(key)
    return {"comparable": not reasons, "reasons": reasons, "changed": changed,
            "expected_change": any(k in expected_change_keys for k in changed)}


def regrade_sample(records, regrade, *, fingerprint: dict | None = None) -> dict:
    """Call `regrade(record) -> {"grade": .., "dimensions"?: .., "fingerprint"?: ..}` on
    each record. `fingerprint` describes this re-grade run and is used when a result
    carries none. Each call gets a deep copy, so the callable cannot edit the stored
    record. Failures are collected, not raised: one bad record must not cost the rest
    of a paid run, and `compare_grades` counts them against MAX_MISSING_RATE."""
    regraded, failed = [], []
    for record in records:
        rid = record_id(record)
        try:
            result = regrade(copy.deepcopy(record))
        except Exception as exc:  # noqa: BLE001 - any runner failure is one missing row
            failed.append({"id": rid, "error": f"{type(exc).__name__}: {exc}"})
            continue
        if not isinstance(result, dict) or number(result.get("grade")) is None:
            failed.append({"id": rid, "error": "regrade returned no numeric 'grade'"})
            continue
        out = dict(result, id=rid)
        if "fingerprint" not in result and fingerprint is not None:
            out["fingerprint"] = dict(fingerprint)
        regraded.append(out)
    return {"regraded": regraded, "failed": failed}


def _mean(values):
    return round(sum(values) / len(values), 4) if values else None


def _stats(rows: list) -> dict:
    deltas = [r["delta"] for r in rows]
    flips = sum(1 for r in rows if r["band_flip"])
    by_dim = {}
    for row in rows:
        for name, value in row["dimension_deltas"].items():
            by_dim.setdefault(name, []).append(value)
    return {
        "n": len(rows),
        "mean_delta": _mean(deltas),
        "mean_abs_delta": _mean([abs(d) for d in deltas]),
        "max_abs_delta": round(max(abs(d) for d in deltas), 4) if deltas else None,
        "moved_up": sum(1 for d in deltas if d > 0),
        "moved_down": sum(1 for d in deltas if d < 0),
        "band_flips": flips,
        "band_flip_rate": round(flips / len(rows), 4) if rows else None,
        "dimension_mean_delta": {k: _mean(v) for k, v in sorted(by_dim.items())},
    }


def _row(stored: dict, new: dict, cuts, required, expected_change_keys) -> dict:
    fp = compare_fingerprints(stored.get("fingerprint"), new.get("fingerprint"),
                              required=required, expected_change_keys=expected_change_keys)
    reasons = list(fp["reasons"])
    stored_passes, new_passes = pass_count(stored), pass_count(new)
    if stored_passes is None or new_passes is None:
        reasons.append("pass count unknown on "
                       + ("both sides" if stored_passes is None and new_passes is None
                          else "the stored side" if stored_passes is None else "the re-grade"))
    elif stored_passes != new_passes:
        reasons.append(f"pass count differs (stored {stored_passes}, re-grade {new_passes}): "
                       f"a {max(stored_passes, new_passes)}-pass average sits closer to the "
                       f"centre than a {min(stored_passes, new_passes)}-pass grade, so the "
                       f"delta would measure baseline noise, not drift")
    old_grade, new_grade = grade_of(stored), grade_of(new)
    old_band, new_band = band_of(old_grade, cuts), band_of(new_grade, cuts)
    old_dims, new_dims = stored.get("dimensions"), new.get("dimensions")
    dim_deltas = {}
    if isinstance(old_dims, dict) and isinstance(new_dims, dict):
        for name in sorted(set(old_dims) & set(new_dims)):
            a, b = number(old_dims[name]), number(new_dims[name])
            if a is not None and b is not None:
                dim_deltas[name] = round(b - a, 4)
    return {"id": record_id(stored), "stored_grade": old_grade, "new_grade": new_grade,
            "delta": round(new_grade - old_grade, 4), "stored_band": old_band,
            "new_band": new_band, "band_flip": old_band != new_band,
            "dimension_deltas": dim_deltas, "comparable": not reasons, "reasons": reasons,
            "changed": fp["changed"], "expected_change": not reasons and fp["expected_change"]}


def compare_grades(stored, regraded, *, cuts=DEFAULT_BAND_CUTS, required=REQUIRED_KEYS,
            expected_change_keys=EXPECTED_CHANGE_KEYS, max_mean_delta=MAX_MEAN_DELTA,
            max_band_flip_rate=MAX_BAND_FLIP_RATE,
            max_missing_rate=MAX_MISSING_RATE) -> dict:
    """Verdict over a sample. `stored` is the sample as drawn (every record in it is
    expected back); `regraded` are records of the same shape, matched by id.

    Precedence: INCONCLUSIVE (any incomparable pair, too many missing, or nothing to
    compare) > DRIFT (the pairs whose rubric and input are unchanged breach a limit) >
    EXPECTED_CHANGE (some pairs had their rubric or input changed) > MATCH."""
    cuts = validate_cuts(cuts)
    stored_list = [r for r in (stored or ()) if record_id(r) is not None
                   and grade_of(r) is not None]
    index_by_id(stored_list)
    new_by_id = index_by_id([r for r in (regraded or ()) if grade_of(r) is not None])
    stored_ids = {record_id(r) for r in stored_list}

    rows, missing = [], []
    for record in stored_list:
        new = new_by_id.get(record_id(record))
        if new is None:
            missing.append(record_id(record))
        else:
            rows.append(_row(record, new, cuts, required, expected_change_keys))
    unmatched = sorted(rid for rid in new_by_id if rid not in stored_ids)

    incomparable = [r for r in rows if not r["comparable"]]
    control = [r for r in rows if r["comparable"] and not r["expected_change"]]
    expected = [r for r in rows if r["expected_change"]]
    requested = len(stored_list)
    missing_rate = len(missing) / requested if requested else 0.0
    report = {
        "kind": "drift_report", "requested": requested, "answered": len(rows),
        "missing": missing, "unmatched": unmatched,
        "incomparable": [{"id": r["id"], "reasons": r["reasons"]} for r in incomparable],
        "stats": {"control": _stats(control), "expected_change": _stats(expected)},
        "thresholds": {"max_mean_delta": max_mean_delta,
                       "max_band_flip_rate": max_band_flip_rate,
                       "max_missing_rate": max_missing_rate},
        "rows": rows, "breaches": [], "affected": [],
    }

    why = []
    if incomparable:
        why.append(f"{len(incomparable)} of {len(rows)} pair(s) are not comparable; see "
                   f"'incomparable'. Dropping them would leave a sample that is no longer "
                   f"the one drawn.")
    if missing_rate > max_missing_rate:
        why.append(f"{len(missing)} of {requested} sampled record(s) have no re-grade "
                   f"({missing_rate:.0%} > {max_missing_rate:.0%})")
    if not control and not expected and not why:
        why.append("nothing to compare: no sampled record came back with a re-grade")
    if why:
        return dict(report, verdict="INCONCLUSIVE", breach=True, why=why)

    stats = report["stats"]["control"]
    breaches = []
    if control:
        if abs(stats["mean_delta"]) > max_mean_delta:
            breaches.append(f"mean grade delta {stats['mean_delta']:+.2f} exceeds "
                            f"+-{max_mean_delta}")
        if stats["band_flip_rate"] > max_band_flip_rate:
            breaches.append(f"band flip rate {stats['band_flip_rate']:.0%} exceeds "
                            f"{max_band_flip_rate:.0%} ({stats['band_flips']} of {stats['n']})")
    if breaches:
        grader_changes = sorted({k for r in control for k in r["changed"]})
        cause = (f"the grader changed ({', '.join(grader_changes)}) and the grades moved"
                 if grader_changes else
                 "fingerprints are identical, so this movement is grader noise or drift")
        return dict(report, verdict="DRIFT", breach=True, breaches=breaches,
                    why=[f"{cause}; rubric and input did not change for these "
                         f"{len(control)} record(s)"])
    if expected:
        keys = sorted({k for r in expected for k in r["changed"] if k in expected_change_keys})
        affected = [r["id"] for r in expected if r["delta"]]
        return dict(report, verdict="EXPECTED_CHANGE", breach=False, affected=affected,
                    why=[f"{'/'.join(keys)} changed for {len(expected)} record(s); a moved "
                         f"grade there is the change taking effect. {len(affected)} moved."])
    return dict(report, verdict="MATCH", breach=False,
                why=[f"{len(control)} re-grade(s) land within tolerance"])


def check(sample_records, regrade, *, protect, root: str | None = None,
          fingerprint: dict | None = None, **compare_kwargs) -> dict:
    """Re-grade and compare inside `shadow.guard(protect)`. `protect` names the score
    store's files or directories and is required: this function will not run unguarded.
    Raises ShadowViolation if any of them changed, including through `regrade`."""
    if not protect:
        raise ValueError("check needs `protect`: the store paths the re-grade must not change")
    with shadow.guard(protect, root=root) as before:
        result = regrade_sample(sample_records, regrade, fingerprint=fingerprint)
        report = compare_grades(sample_records, result["regraded"], **compare_kwargs)
    report["failed"] = result["failed"]
    report["shadow"] = {"protected": before, "verified_unchanged": True}
    return report
