"""Capability: compare a candidate against the last ACCEPTED state, and never let a refused
candidate become the thing the next one is compared against.

Design problem:
    A pipeline that overwrites a published dataset each run needs a sanity gate: if this run's head
    count, row count or population moved more than plausibly possible, something upstream broke and
    publishing would be worse than publishing nothing.

    The gate itself is easy. What goes wrong is the *baseline*, and it goes wrong in a way that makes
    the gate actively harmful rather than merely useless:

    - **Baseline = the last run.** A corrupt run is refused, correctly. The next run compares against
      the corrupt one, finds a small difference -- corrupt to corrupt is a small step -- and passes.
      The gate now certifies the second corrupt run *because* the first was corrupt. One bad run and
      the gate inverts.
    - **Baseline = the last run, and the gate only warns.** Same shape, one run later.
    - **The override is permanent.** A real reorganisation trips the gate, someone sets
      `skip_sanity_check=true` to get the release out, and it is never unset. The gate is gone and
      nothing records that it went.

    So the rule is: the baseline is the last candidate that was *accepted and published*, never the
    last one seen. A refused run leaves the baseline untouched, which means a fault refused this run
    is refused next run too -- the gate keeps holding instead of eroding. And the override is scoped
    to one named candidate, so using it cannot silently cover the run after.

    The API is built so this cannot be got wrong by accident: `judge` returns a verdict and the
    baseline to carry forward, and that baseline is the old one on every refusal. There is no setter
    to misuse.

Shape:
    ACCEPT / REFUSE
    Judgement(verdict, reason, baseline)   -- `baseline` is what the NEXT run compares against
    judge(candidate, baseline, gates, *, override_for=None) -> Judgement
    moved_more_than(now, before, share) -> bool

    A gate is (reason, callable) where callable(candidate, baseline) -> True when it refuses.
    `baseline` is None for the very first run, and gates that need one are skipped.

Deliberately not:
    - It does not define the gates or their thresholds. What counts as an implausible move is the
      caller's declared policy; this owns only the ordering, the first-failure-wins rule, and the
      baseline discipline.
    - It does not read or write the baseline. Persisting it is the caller's, and keeping that
      separate is what lets the baseline live wherever the published artifact already lives.
    - It does not publish. The caller publishes on ACCEPT; a capability that both judged and shipped
      could not be used to dry-run.
    - It does not make the override durable or audited. Scoping it to one candidate is as far as a
      pasteable mechanism can go; recording who used it belongs to the caller's audit trail.

Evidence:
    Failure class 1 (a check that certifies the thing it exists to catch). Drawn from a weekly
    roll-up whose organisation-change gate compares against "the newest published week's tree, never a
    snapshot that was refused, so a fault refused one week is refused the next as well", and whose
    accept-the-change override names a single week.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, NamedTuple, Optional, Sequence, Tuple

__all__ = ["ACCEPT", "REFUSE", "Judgement", "judge", "moved_more_than"]

ACCEPT = "accept"
REFUSE = "refuse"

#: (reason, predicate). The predicate returns True to REFUSE. Reasons are short, stable slugs so a
#: dashboard can count them; they are returned, never raised.
Gate = Tuple[str, Callable[[Any, Any], bool]]


class Judgement(NamedTuple):
    """The verdict, why, and the baseline the NEXT run must be compared against.

    On REFUSE, `baseline` is the baseline that was passed in -- unchanged. That is the whole point:
    a refused candidate never becomes the standard against which the next one looks fine.
    """

    verdict: str
    reason: Optional[str]
    baseline: Any

    @property
    def accepted(self) -> bool:
        return self.verdict == ACCEPT


def judge(
    candidate: Any,
    baseline: Any,
    gates: Iterable[Gate],
    *,
    override_for: Optional[Any] = None,
    needs_baseline: Sequence[str] = (),
) -> Judgement:
    """Run `gates` in order against `candidate` and return the first refusal, or ACCEPT.

    `baseline` is the last accepted candidate, or None on the first run. A gate whose reason is
    listed in `needs_baseline` is skipped when `baseline` is None, because there is nothing to
    compare against -- and skipping is honest where inventing a baseline of zero is not.

    `override_for` waives the baseline-dependent gates, but only when it equals `candidate`: an
    override is granted for one named thing that a human looked at, so it cannot carry over to the
    next run. Gates outside `needs_baseline` are structural -- a cycle, a malformed id -- and no
    override waives them, because "I accept this reorganisation" is not a statement about whether the
    data parses.

    Gates run in the order given and the first refusal wins, so put the cheap structural checks
    first: there is no value in reporting a population shift in data that does not parse.
    """
    waived = override_for is not None and override_for == candidate
    for reason, predicate in gates:
        baseline_dependent = reason in needs_baseline
        if baseline_dependent and (baseline is None or waived):
            continue
        if predicate(candidate, baseline):
            # The baseline passed in is returned untouched.
            return Judgement(verdict=REFUSE, reason=reason, baseline=baseline)
    return Judgement(verdict=ACCEPT, reason=None, baseline=candidate)


def moved_more_than(now: float, before: float, share: float) -> bool:
    """Say whether `now` differs from `before` by more than `share` of `before`.

    The usual building block for a population gate. A `before` of zero is treated as a move whenever
    `now` is non-zero: there is no proportional change from nothing, and reporting "no movement"
    there would pass a run that appeared out of an empty baseline.
    """
    if share < 0:
        raise ValueError(f"share must not be negative, got {share}")
    if before == 0:
        return now != 0
    return abs(now - before) > share * abs(before)
