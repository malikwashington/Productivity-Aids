"""Capability: a three-state verdict with declared bands and a worst-wins rollup.

Design problem:
    A binary pass/fail forces every small, bounded, persistent difference to be either ignored or
    blocking, so the check gets disabled or permanently waived. Real estates live in a middle band.
    Separately, a verdict initialised to pass means every path that forgets to set it reports
    success -- including the path that examined nothing at all.

    This capability gives a check three things it cannot safely improvise: an ordered status
    vocabulary, a way to map a measurement onto a band against edges the caller must declare, and a
    rollup that takes the worst status rather than an average. The rollup of nothing is
    INCONCLUSIVE, never PASS, which is what stops an empty run from reading as a clean one.

Shape:
    STATUSES                      -- the vocabulary, ordered least to most severe
    worst(statuses)               -- the most severe status in an iterable; INCONCLUSIVE if empty
    band(value, pass_within, observation_within, higher_is_better) -> str
    rollup(results)               -> (overall_status, {status: count})

Deliberately not:
    - It does not choose thresholds. Band edges are the caller's declared policy, and a check that
      picks its own edges has no policy at all.
    - It does not decide whether a status blocks. Severity and blocking are separate concerns: a
      write-time hook and a merge gate can share this vocabulary and disagree about what stops work.
    - It does not read, write, print or exit. It raises ValueError on incoherent edges; the caller
      decides that means exit 2.

Evidence:
    Failure class 1 (something that did not run reported success) and class 5 (a check asserting
    more than it can actually know). Argued by the pattern-library entries
    `verdict-defaults-to-pass`, `binary-pass-fail-band` and `green-stage-beside-zero-output`.
"""
from __future__ import annotations

from collections import Counter
from typing import Dict, Iterable, Sequence, Tuple

__all__ = ["STATUSES", "PASS", "OBSERVATION", "FAIL", "INCONCLUSIVE", "worst", "band", "rollup"]

PASS = "pass"
APPROVED_EXCLUSION = "approved-exclusion"
OBSERVATION = "observation"
RETEST_REQUIRED = "retest-required"
INCONCLUSIVE = "inconclusive"
FAIL = "fail"

#: Ordered least to most severe. "approved-exclusion" and "retest-required" stay distinct rather than
#: folding into pass or fail, because they carry different actions. "inconclusive" outranks a known
#: bounded difference -- not knowing is worse than knowing the gap is small -- but never outranks a
#: known failure.
STATUSES: Sequence[str] = (
    PASS,
    APPROVED_EXCLUSION,
    OBSERVATION,
    RETEST_REQUIRED,
    INCONCLUSIVE,
    FAIL,
)

_RANK: Dict[str, int] = {s: i for i, s in enumerate(STATUSES)}


def worst(statuses: Iterable[str]) -> str:
    """Return the most severe status present. Empty input is INCONCLUSIVE, never PASS.

    Raises ValueError on a status outside the vocabulary, so a typo cannot silently rank as PASS.
    """
    seen = list(statuses)
    unknown = sorted({s for s in seen if s not in _RANK})
    if unknown:
        raise ValueError(f"unknown status(es): {', '.join(unknown)}; expected one of {', '.join(STATUSES)}")
    if not seen:
        return INCONCLUSIVE
    return max(seen, key=lambda s: _RANK[s])


def band(
    value: float,
    *,
    pass_within: float,
    observation_within: float,
    higher_is_better: bool = False,
) -> str:
    """Map a measurement onto PASS / OBSERVATION / FAIL against two caller-declared edges.

    With higher_is_better=False (a drift or error rate, where less is better):
        value <= pass_within        -> PASS
        value <= observation_within -> OBSERVATION
        otherwise                   -> FAIL

    With higher_is_better=True (a match rate, where more is better):
        value >= pass_within        -> PASS
        value >  observation_within -> OBSERVATION
        otherwise                   -> FAIL

    Raises ValueError when the edges are the wrong way round, because silently accepting them would
    produce a band function that can never return OBSERVATION.
    """
    if higher_is_better:
        if not pass_within > observation_within:
            raise ValueError(
                f"with higher_is_better=True, pass_within ({pass_within}) must exceed "
                f"observation_within ({observation_within})"
            )
        if value >= pass_within:
            return PASS
        return OBSERVATION if value > observation_within else FAIL

    if not pass_within <= observation_within:
        raise ValueError(
            f"with higher_is_better=False, pass_within ({pass_within}) must not exceed "
            f"observation_within ({observation_within})"
        )
    if value <= pass_within:
        return PASS
    return OBSERVATION if value <= observation_within else FAIL


def rollup(results: Iterable[Tuple[str, str]]) -> Tuple[str, Dict[str, int]]:
    """Roll (name, status) pairs up to one overall status by taking the worst.

    Returns the overall status and a count per status, so the caller can print the distribution
    beside the verdict -- a single FAIL is never diluted by a hundred passes, and a rollup over zero
    results reports INCONCLUSIVE with an empty distribution rather than a clean bill of health.
    """
    pairs = list(results)
    counts = Counter(status for _, status in pairs)
    overall = worst(status for _, status in pairs)
    return overall, dict(counts)
