"""Capability: decide that something is ready only when every positive signal is present, every
busy signal is absent, and it has stayed that way for consecutive samples.

Design problem:
    "Is it ready yet" is asked of a page, a service, a deployment, a container, a cluster. Almost
    every implementation checks one signal, and one signal is never enough, because readiness fails
    in two directions:

    - **Present but not populated.** The document reports loaded, the health endpoint returns 200,
      the pod is Running -- while the body is empty, the dependency pool is still filling, the first
      request has not been served. Positive signals are necessary and never sufficient. You need all
      of them: it responds, *and* it has content, *and* the content is the kind you expected.
    - **Populated but busy.** Everything positive is true and a spinner is on screen, a migration is
      mid-flight, a readiness gate is still false. The busy signal is the one that actually matters,
      and it is invisible to any check that only looks for good news. Required signals and forbidden
      signals are separate lists, and a thing is ready only when the first are all present and the
      second are all absent.

    And then the third failure, which is the one that makes a test suite flaky rather than wrong:

    - **A single sample.** Readiness flickers. A framework re-renders, a load balancer rotates to a
      cold instance, a spinner appears a beat after the content. Sampling once catches a true
      momentary ready state and proceeds into a page that is about to be replaced. The answer is
      consecutive agreement: ready only when the last N samples were all ready, reset to zero by any
      sample that was not. It is the same reasoning as a stability window on arriving data -- do not
      act on a state that is still moving -- expressed in samples instead of seconds.

    Reporting which group failed matters as much as the verdict. "Not ready" sends someone looking at
    the wrong thing; "ready except that a spinner is present" does not, and the two have completely
    different causes.

Shape:
    Verdict(ready, missing, blocking)
      .reason -> one line naming what failed
    Readiness(required, forbidden)
      .check(observed)     -> Verdict          (one sample)
      .settled(samples, consecutive) -> bool   (N consecutive ready samples)
    first_settled_index(samples, ...) -> int | None

Deliberately not:
    - It does not observe anything, poll, sleep or time out. Gathering the signals is the caller's;
      this is the rule for interpreting them, so it works identically for a DOM, an HTTP probe and a
      cluster status.
    - It does not decide how many samples or how far apart. Cadence belongs to whatever is doing the
      polling and differs by orders of magnitude between a UI and a deployment.
    - It does not rank signals or weight them. A required signal is required; something that only
      sometimes matters is not a readiness signal, it is a different check.
    - It does not retry or raise. It returns a verdict; failing the build is the caller's.

Evidence:
    Failure class 2 (a check that does not check what it claims). Drawn from a UI test harness whose
    page-readiness state is a composite -- document ready state, a body present, text present -- and
    which additionally refuses readiness while any element matching a busy/spinner selector is
    visible, rather than trusting the load event alone.
"""
from __future__ import annotations

from typing import Any, Iterable, List, Mapping, NamedTuple, Optional, Sequence

__all__ = ["Verdict", "Readiness", "first_settled_index"]


class Verdict(NamedTuple):
    """One sample's judgement, split by which group failed.

    `missing` are required signals that were absent or falsy. `blocking` are forbidden signals that
    were present. Reported separately because "it has not finished starting" and "it is busy doing
    something" are different situations with different waits.
    """

    ready: bool
    missing: List[str]
    blocking: List[str]

    @property
    def reason(self) -> str:
        """One line naming what failed, or that nothing did."""
        if self.ready:
            return "ready"
        parts = []
        if self.missing:
            parts.append(f"missing: {', '.join(self.missing)}")
        if self.blocking:
            parts.append(f"blocked by: {', '.join(self.blocking)}")
        return "; ".join(parts)


class Readiness:
    """A readiness rule: which signals must be present, and which must not.

    `required` and `forbidden` are names the caller observes into a mapping. A name in neither list is
    ignored, so a caller can collect more diagnostics than it gates on -- which is usually the right
    thing to do, since the extra signals are what explain a failure.
    """

    def __init__(self, required: Sequence[str], forbidden: Sequence[str] = ()) -> None:
        if not required and not forbidden:
            raise ValueError(
                "declare at least one required or forbidden signal; a readiness rule with neither "
                "is satisfied by anything, including a thing that is not there"
            )
        overlap = set(required) & set(forbidden)
        if overlap:
            raise ValueError(
                f"{', '.join(sorted(overlap))} cannot be both required and forbidden; "
                "that rule can never be satisfied"
            )
        self.required: List[str] = list(required)
        self.forbidden: List[str] = list(forbidden)

    def check(self, observed: Mapping[str, Any]) -> Verdict:
        """Judge one sample.

        A required signal that is absent from `observed` counts as missing -- not as "unknown, assume
        fine". An unobserved signal is the commonest way a readiness check silently stops checking
        anything, usually because a selector or a field name changed upstream.
        """
        missing = [name for name in self.required if not observed.get(name)]
        blocking = [name for name in self.forbidden if observed.get(name)]
        return Verdict(ready=not missing and not blocking, missing=missing, blocking=blocking)

    def settled(self, samples: Iterable[Mapping[str, Any]], *, consecutive: int = 2) -> bool:
        """Whether the last `consecutive` samples were all ready.

        Any sample that is not ready resets the run to zero, so a flicker does not accumulate towards
        a pass. `consecutive=1` reduces this to a single sample, which is the behaviour this exists to
        improve on -- so it is allowed, but it should be a deliberate choice.
        """
        if consecutive < 1:
            raise ValueError(f"consecutive must be at least 1, got {consecutive}")
        run = 0
        for sample in samples:
            run = run + 1 if self.check(sample).ready else 0
            if run >= consecutive:
                return True
        return False

    def first_settled(
        self, samples: Sequence[Mapping[str, Any]], *, consecutive: int = 2
    ) -> Optional[int]:
        """The index of the sample at which `consecutive` ready samples completed, or None.

        Useful for reporting how long something took to settle, which is the number that tells you
        whether a timeout is generous or marginal.
        """
        return first_settled_index(samples, self, consecutive=consecutive)

    def explain(self, samples: Sequence[Mapping[str, Any]]) -> str:
        """Why a sequence never settled: the reason from the last sample.

        The last sample is the right one to report -- an early failure is usually just "still
        starting", and the final state is what someone has to act on.
        """
        if not samples:
            return "no samples were taken"
        return self.check(samples[-1]).reason


def first_settled_index(
    samples: Sequence[Mapping[str, Any]], rule: Readiness, *, consecutive: int = 2
) -> Optional[int]:
    """Index of the sample completing the first run of `consecutive` ready samples, or None."""
    if consecutive < 1:
        raise ValueError(f"consecutive must be at least 1, got {consecutive}")
    run = 0
    for index, sample in enumerate(samples):
        run = run + 1 if rule.check(sample).ready else 0
        if run >= consecutive:
            return index
    return None
