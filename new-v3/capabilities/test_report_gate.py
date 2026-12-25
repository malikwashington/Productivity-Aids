"""Capability: judge a test run by what actually ran, so a suite that collected nothing or skipped
everything cannot report green.

Design problem:
    A test command exits 0 when nothing failed. That is not the same as "the tests passed", and the
    gap is where a suite quietly stops protecting anything:

    - **Nothing was collected.** A path typo, a renamed directory, a selection expression matching
      no tests, a broken import in the only module that defines them. The runner reports "0 tests"
      and exits 0, and the pipeline is green. This can persist for months, because the stage is fast
      and passing -- the two properties that stop anyone looking at it.
    - **Everything was skipped.** A fixture that no longer applies, a platform guard inverted by a
      runner upgrade, a marker nobody registered. Skips are printed in a colour that means "fine",
      and the exit status agrees. The test that was skipped is the test that is no longer run, and
      nothing distinguishes a deliberate skip from a broken one at the exit-code level.
    - **Collection errored but some tests still ran.** Partial collection reports the tests it did
      gather, passes them, and mentions the error in a line above the summary. The status is 0.

    So the gate is not "did the command succeed" but "did at least `minimum` tests run, did none fail
    or error, and were no tests skipped that were not declared skippable". Skips are refused by
    default and allowed only by naming them, because the reason to tolerate one is specific and
    worth writing down -- and because a run where a declared skip *stopped* skipping is also worth
    knowing about.

    The counts have to come from the runner's own summary rather than from the exit status, which is
    the whole point: the exit status is the thing that is wrong.

Shape:
    Counts(passed, failed, errors, skipped, collected)
    Gate(minimum=1, allow_skipped=0, require_declared_skips=False)
      .judge(counts) -> Verdict(ok, reasons)
    parse_summary(text) -> Counts

Deliberately not:
    - It does not run tests or parse a full report format. It reads the counts from a summary line, or
      takes them directly; a JUnit XML reader is a different and larger job.
    - It does not know which tests were skipped, only how many. Deciding that a *particular* skip is
      acceptable needs the test ids, which the summary line does not carry -- so the policy here is a
      budget, and a per-test allowance belongs in the suite's own markers.
    - It does not fail the process. It returns a verdict; mapping that to an exit code is the caller's.
    - It does not set the minimum. One is a sensible floor and a terrible target; a suite that knows
      it has 400 tests should say so, because then deleting 390 of them is also caught.

Evidence:
    Failure class 1 (something that did not run reporting success). Drawn from a repository template
    whose CI step pipes the runner's output to a file and then greps it, failing the run with "skipped
    tests: every test must run" if any test was skipped -- because the template's own self-test is the
    only thing checking its routers, and a silent skip would leave it unprotected.
"""
from __future__ import annotations

import re
from typing import List, NamedTuple, Optional

__all__ = ["Counts", "Verdict", "Gate", "parse_summary"]


class Counts(NamedTuple):
    """What the runner reported. `collected` is how many tests it found, not how many it ran."""

    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    collected: Optional[int] = None

    @property
    def ran(self) -> int:
        """Tests that actually executed and reached a verdict."""
        return self.passed + self.failed


class Verdict(NamedTuple):
    """Whether the run may be treated as a pass, and every reason it may not.

    All reasons at once: a run that collected nothing *and* errored should say both, because fixing
    the first without the second leaves the stage green and still broken.
    """

    ok: bool
    reasons: List[str]

    @property
    def summary(self) -> str:
        return "test run accepted" if self.ok else "; ".join(self.reasons)


class Gate:
    """A policy for accepting a test run.

    `minimum` is the fewest tests that must have run. `allow_skipped` is the skip budget -- zero by
    default, so a skip has to be argued for rather than inherited. `require_declared_skips` additionally
    fails a run with *fewer* skips than the budget, which catches a declared skip that has silently
    started running (or been deleted) -- useful when the budget encodes a known, tracked exclusion.
    """

    def __init__(
        self,
        *,
        minimum: int = 1,
        allow_skipped: int = 0,
        require_declared_skips: bool = False,
    ) -> None:
        if minimum < 1:
            raise ValueError(
                f"minimum must be at least 1, got {minimum}; a gate that accepts zero tests "
                "accepts a suite that no longer exists"
            )
        if allow_skipped < 0:
            raise ValueError(f"allow_skipped must not be negative, got {allow_skipped}")
        self.minimum = minimum
        self.allow_skipped = allow_skipped
        self.require_declared_skips = require_declared_skips

    def judge(self, counts: Counts) -> Verdict:
        """Accept or reject the run, collecting every reason."""
        reasons: List[str] = []

        if counts.errors:
            reasons.append(
                f"{counts.errors} error(s): collection or setup failed, so an unknown number of "
                "tests never ran"
            )
        if counts.failed:
            reasons.append(f"{counts.failed} test(s) failed")
        if counts.collected == 0:
            reasons.append("0 tests collected: the selection matched nothing")
        if counts.ran < self.minimum:
            reasons.append(
                f"only {counts.ran} test(s) ran, expected at least {self.minimum}"
            )
        if counts.skipped > self.allow_skipped:
            reasons.append(
                f"{counts.skipped} test(s) skipped, budget is {self.allow_skipped}: "
                "a skipped test is a test that is not running"
            )
        if self.require_declared_skips and counts.skipped < self.allow_skipped:
            reasons.append(
                f"{counts.skipped} test(s) skipped but {self.allow_skipped} were declared: "
                "a tracked exclusion has changed or been deleted"
            )
        if (
            counts.collected is not None
            and counts.collected > counts.ran + counts.skipped
        ):
            reasons.append(
                f"{counts.collected} collected but only {counts.ran + counts.skipped} accounted "
                "for: some tests neither ran nor were skipped"
            )
        return Verdict(ok=not reasons, reasons=reasons)


_PATTERNS = {
    "passed": r"(\d+)\s+passed",
    "failed": r"(\d+)\s+failed",
    "errors": r"(\d+)\s+errors?",
    "skipped": r"(\d+)\s+skipped",
}
_COLLECTED = r"collected\s+(\d+)\s+items?"
_NO_TESTS = r"no tests ran|collected 0 items"


def parse_summary(text: str) -> Counts:
    """Read counts from a runner's summary output.

    Deliberately forgiving about the surrounding text and strict about one thing: a run whose output
    says no tests ran reports `collected=0`, so the gate fails it even when no other number appears.
    That phrasing is the only evidence an empty run leaves, and the exit status contradicts it.

    Absent counts are zero, which is correct for a clean run that prints only "5 passed". `collected`
    stays None when the output does not say, so the gate can tell "not reported" from "zero".
    """
    lowered = str(text).lower()
    values = {}
    for name, pattern in _PATTERNS.items():
        match = re.search(pattern, lowered)
        values[name] = int(match.group(1)) if match else 0

    collected: Optional[int] = None
    match = re.search(_COLLECTED, lowered)
    if match:
        collected = int(match.group(1))
    elif re.search(_NO_TESTS, lowered):
        collected = 0

    return Counts(
        passed=values["passed"],
        failed=values["failed"],
        errors=values["errors"],
        skipped=values["skipped"],
        collected=collected,
    )
