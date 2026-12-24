"""Report what a check actually evaluated, not just what it concluded.

Capability
    Carry an assertion outcome as pass / fail / unevaluated with the operand
    counts behind it, derive an exit code where unevaluated is non-zero, and
    summarise as ran-of-registered rather than as "N ok".

Design problem
    An assertion that could not run reports nothing, and "nothing" is read as
    "nothing wrong".  The shape appears at every grain:

      * a rule whose inputs were missing, so it never compared anything;
      * a rule that compared four operands when the expectation named sixteen;
      * a suite that registered forty checks and ran six.

    The summary line is where this becomes invisible.  "6 ok, 0 failed" is a true
    statement and a false impression, because the reader supplies the denominator
    from the context -- and the context says forty.  A summary that prints
    ran-of-registered cannot be misread that way, and one that prints comparisons
    made against comparisons intended catches the narrower case inside a single
    rule.

    The exit code has to follow.  If unevaluated maps to zero, every one of these
    ships green, and the status quo is restored no matter how good the summary is.

Shape
    Outcome(name, state, compared, expected)
    rollup(outcomes, *, registered) -> Summary
    exit_code(summary, *, unevaluated_is_failure=True) -> int

Deliberately not
    Does not run a check or know what one is.  Does not default ``registered``:
    the denominator is the thing being protected, so it must be supplied.  Does
    not map unevaluated to pass -- the flag exists so a caller can opt out
    loudly, never silently.  Does not weight by severity.

Evidence
    Failure class 1 (silent success) and class 3.  Observed where a rollup
    considered only error-severity results, so every rule that could not run
    contributed nothing to the verdict and nothing to the summary.
"""

from __future__ import annotations

from typing import NamedTuple, Optional, Sequence, Tuple

PASS = "pass"
FAIL = "fail"
UNEVALUATED = "unevaluated"


class Outcome(NamedTuple):
    name: str
    state: str
    compared: int = 0
    expected: Optional[int] = None  # None means the rule declares no operand count
    detail: str = ""

    @property
    def fully_compared(self) -> bool:
        return self.expected is None or self.compared >= self.expected


class Summary(NamedTuple):
    registered: int
    ran: int
    passed: int
    failed: int
    unevaluated: int
    short_comparisons: Tuple[str, ...]
    unregistered: Tuple[str, ...]

    @property
    def clean(self) -> bool:
        return (
            self.registered > 0
            and self.ran == self.registered
            and self.failed == 0
            and self.unevaluated == 0
            and not self.short_comparisons
            and not self.unregistered
        )

    def describe(self) -> str:
        line = "%d of %d registered check(s) ran: %d passed, %d failed, %d unevaluated" % (
            self.ran,
            self.registered,
            self.passed,
            self.failed,
            self.unevaluated,
        )
        if self.short_comparisons:
            line += "; %d compared fewer operands than intended (%s)" % (
                len(self.short_comparisons),
                ", ".join(self.short_comparisons),
            )
        if self.unregistered:
            line += "; %d result(s) from unregistered checks (%s)" % (
                len(self.unregistered),
                ", ".join(self.unregistered),
            )
        return line


def rollup(outcomes: Sequence[Outcome], *, registered: Sequence[str]) -> Summary:
    """Combine outcomes against the registered set.

    ``registered`` is required and is the denominator.  A check in the registry
    with no outcome is counted as unevaluated, which is the case a results-only
    rollup cannot see at all.
    """
    if registered is None:
        raise ValueError(
            "the registered set is required; without it the reader supplies the "
            "denominator from context and gets it wrong"
        )

    registry = tuple(registered)
    by_name = {outcome.name: outcome for outcome in outcomes}

    passed = failed = unevaluated = ran = 0
    short = []

    for name in registry:
        outcome = by_name.get(name)
        if outcome is None or outcome.state == UNEVALUATED:
            unevaluated += 1
            continue
        if outcome.state not in (PASS, FAIL):
            raise ValueError(
                "check %r reports state %r; expected %r, %r or %r"
                % (name, outcome.state, PASS, FAIL, UNEVALUATED)
            )
        ran += 1
        if outcome.state == PASS:
            passed += 1
            if not outcome.fully_compared:
                short.append(
                    "%s (%d of %d)" % (name, outcome.compared, outcome.expected)
                )
        else:
            failed += 1

    unregistered = tuple(sorted(set(by_name) - set(registry)))

    return Summary(
        registered=len(registry),
        ran=ran,
        passed=passed,
        failed=failed,
        unevaluated=unevaluated,
        short_comparisons=tuple(short),
        unregistered=unregistered,
    )


def exit_code(summary: Summary, *, unevaluated_is_failure: bool = True) -> int:
    """Derive an exit code.  Unevaluated is non-zero unless the caller opts out.

    Codes: 0 clean, 1 a real failure, 2 incomplete coverage.  The flag exists so
    opting out is a visible decision at the call site rather than a default.
    """
    if summary.registered == 0:
        return 2
    if summary.failed:
        return 1
    if summary.unevaluated or summary.short_comparisons or summary.unregistered:
        return 2 if unevaluated_is_failure else 0
    return 0


def require_clean(summary: Summary) -> Summary:
    """Raise unless every registered check ran, passed, and compared in full."""
    if not summary.clean:
        raise ValueError(summary.describe())
    return summary
