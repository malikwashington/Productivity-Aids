"""Stratified sample of graded records for a paid re-grade.

A uniform sample spends most of its budget in the middle of the grade distribution,
where most records sit and where a moved grade rarely changes an outcome. Sampling an
equal share from each grade band puts the budget at the edges too, where a band flip
is the event anyone acts on. A band with too few records passes its shortfall to the
others, so the sample still reaches `size` when the store holds that many.

Selection inside a band is by sha256(seed, id), not `random`: the same store and seed
always give the same sample, a different seed gives a different one, and adding records
to the store does not reshuffle the ones already chosen, so consecutive checks overlap.
"""
from __future__ import annotations

import copy
import hashlib

from .records import band_labels, band_of, grade_of, record_id, validate_cuts

__all__ = ["DEFAULT_SIZE", "DEFAULT_BAND_CUTS", "eligible", "quotas_for", "select"]

DEFAULT_SIZE = 50
# Quartiles of a 0-100 grade. Put the cuts where your outcomes change (a pass mark,
# a review threshold) so that a band flip means something.
DEFAULT_BAND_CUTS = (25, 50, 75)


def eligible(records, *, exclude=None) -> tuple:
    """`(rows, funnel)`: the records a re-grade may touch, and why the rest were dropped.

    `exclude(record) -> bool` removes records that must not be re-graded, such as ones
    whose input can no longer be fetched or whose state a person now owns. A duplicate
    id keeps its first occurrence. The funnel is returned, not logged, so a dry run can
    say why the eligible population is smaller than the store."""
    rows, seen = [], set()
    funnel = {"records": 0, "not_a_dict": 0, "no_id": 0, "duplicate_id": 0,
              "ungraded": 0, "excluded": 0, "eligible": 0}
    for record in records or ():
        funnel["records"] += 1
        if not isinstance(record, dict):
            funnel["not_a_dict"] += 1
            continue
        rid = record_id(record)
        if rid is None:
            funnel["no_id"] += 1
            continue
        if rid in seen:
            funnel["duplicate_id"] += 1
            continue
        seen.add(rid)
        if grade_of(record) is None:
            funnel["ungraded"] += 1
            continue
        if exclude is not None and exclude(record):
            funnel["excluded"] += 1
            continue
        rows.append(record)
        funnel["eligible"] += 1
    return rows, funnel


def quotas_for(available: dict, size: int) -> dict:
    """Split `size` as evenly as possible over the bands (dict order), never asking a
    band for more than it holds. Remainders go to earlier bands."""
    if not isinstance(size, int) or isinstance(size, bool) or size < 1:
        raise ValueError(f"size must be a positive integer, got {size!r}")
    quotas = {name: 0 for name in available}
    remaining = size
    while remaining:
        open_bands = [n for n in available if quotas[n] < available[n]]
        if not open_bands:
            break
        for name in open_bands:
            if not remaining:
                break
            quotas[name] += 1
            remaining -= 1
    return quotas


def _rank_key(seed: str, rid: str) -> str:
    return hashlib.sha256(f"{seed}\x00{rid}".encode("utf-8")).hexdigest()


def select(records, *, size: int = DEFAULT_SIZE, seed: str = "",
           cuts=DEFAULT_BAND_CUTS, exclude=None) -> dict:
    """The sample as a document. `selected` holds deep copies of the chosen records, so
    annotating them cannot reach the store; `strata` maps each id to its band."""
    cuts = validate_cuts(cuts)
    rows, funnel = eligible(records, exclude=exclude)
    by_band = {label: [] for label in band_labels(cuts)}
    for row in rows:
        by_band[band_of(grade_of(row), cuts)].append(row)
    available = {label: len(pool) for label, pool in by_band.items()}
    quotas = quotas_for(available, size)

    selected, strata = [], {}
    for label, pool in by_band.items():
        pool.sort(key=lambda r: _rank_key(seed, record_id(r)))
        for row in pool[:quotas[label]]:
            selected.append(copy.deepcopy(row))
            strata[record_id(row)] = label

    notes = []
    if len(rows) < size:
        notes.append(f"only {len(rows)} eligible record(s) for a sample of {size}")
    empty = [label for label, n in available.items() if n == 0]
    if empty:
        notes.append(f"no eligible records in band(s) {', '.join(empty)}")
    return {"kind": "drift_sample", "size": size, "seed": seed, "cuts": list(cuts),
            "funnel": funnel, "available": available, "quotas": quotas, "notes": notes,
            "strata": strata, "selected": selected}
