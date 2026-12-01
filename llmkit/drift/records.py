"""The record shape the drift modules share, grade bands, and reading records from JSON.

    {"id": "r-17",
     "grade": 72.5,                                   # composite, required
     "dimensions": {"accuracy": 80, "tone": 60},      # optional
     "passes": [71, 74, 72.5],                        # optional; or [{"grade": .., "dimensions": {..}}, ..]
     "fingerprint": {"rubric": "sha256:..", "model": "..", "input": "sha256:..", "passes": 3}}

Any other fields are carried along untouched.
"""
from __future__ import annotations

import json

__all__ = ["number", "record_id", "grade_of", "pass_count", "validate_cuts", "band_labels",
           "band_of", "load_records", "index_by_id"]


def number(value) -> float | None:
    # bool is an int subclass; True must not read as a grade of 1.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def record_id(record) -> str | None:
    if not isinstance(record, dict):
        return None
    rid = record.get("id")
    if isinstance(rid, int) and not isinstance(rid, bool):
        rid = str(rid)
    return rid if isinstance(rid, str) and rid.strip() else None


def grade_of(record) -> float | None:
    return number(record.get("grade")) if isinstance(record, dict) else None


def pass_count(record) -> int | None:
    """How many grading passes a record's grade averages: `fingerprint.passes`, else the
    length of `passes`. None when neither says. Never defaulted to 1: assuming a
    cadence is how a 1-pass vs 3-pass comparison gets made by accident."""
    if not isinstance(record, dict):
        return None
    fp = record.get("fingerprint")
    if isinstance(fp, dict):
        value = fp.get("passes")
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
            return value
    passes = record.get("passes")
    if isinstance(passes, list) and passes:
        return len(passes)
    return None


def validate_cuts(cuts) -> tuple:
    """`cuts` as a tuple of strictly increasing numbers, or ValueError."""
    values = tuple(cuts or ())
    if not values or any(number(c) is None for c in values):
        raise ValueError(f"band cuts must be a non-empty list of numbers, got {cuts!r}")
    if any(b <= a for a, b in zip(values, values[1:])):
        raise ValueError(f"band cuts must be strictly increasing, got {list(values)}")
    return values


def band_labels(cuts) -> list:
    """`(40, 60)` -> `["<40", "[40,60)", ">=60"]`. Lower bounds are inclusive."""
    cuts = validate_cuts(cuts)
    labels = [f"<{cuts[0]:g}"]
    labels += [f"[{lo:g},{hi:g})" for lo, hi in zip(cuts, cuts[1:])]
    labels.append(f">={cuts[-1]:g}")
    return labels


def band_of(grade: float, cuts) -> str:
    cuts = validate_cuts(cuts)
    labels = band_labels(cuts)
    for index, cut in enumerate(cuts):
        if grade < cut:
            return labels[index]
    return labels[-1]


def load_records(path: str) -> list:
    """Records from a JSON file holding a list, `{"records": [...]}` or a sample document
    (`{"selected": [...]}`). Raises ValueError rather than returning [] for anything
    else: a drift check over an accidentally empty store reports a clean result."""
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if isinstance(doc, dict):
        for key in ("records", "selected"):
            if isinstance(doc.get(key), list):
                return doc[key]
        raise ValueError(f"{path}: expected a list, or an object with 'records' or 'selected'")
    if not isinstance(doc, list):
        raise ValueError(f"{path}: expected a JSON list of records, got {type(doc).__name__}")
    return doc


def index_by_id(records) -> dict:
    """`{id: record}`; raises ValueError on a duplicate id, since there is then no single
    stored grade to compare against."""
    out = {}
    for record in records or ():
        rid = record_id(record)
        if rid is None:
            continue
        if rid in out:
            raise ValueError(f"duplicate record id {rid!r}")
        out[rid] = record
    return out
