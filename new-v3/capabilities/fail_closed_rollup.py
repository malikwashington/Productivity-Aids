"""Allow only when every expected rule ran and every one allowed.

Capability
    Combine rule results into one decision that allows only if the full expected
    set ran and each allowed; an unknown result denies, and an empty result list
    is not-evaluated rather than allow.

Design problem
    A set of rules each return allow or deny, and the combination is written as
    "deny if any denied".  That is correct about the rules that ran and silent
    about the rules that did not, which is where the decision actually goes
    wrong:

      * a rule failed to load, so it contributed nothing, and nothing is not a
        denial;
      * a rule returned a value the combiner does not recognise -- an error
        string, None, a new status added upstream -- and the ``== "deny"``
        comparison is false, so it allows;
      * no rules ran at all, and "any denied" over an empty list is false, so the
        combination allows everything.

    Each of those is the same mistake: the absence of a denial being treated as a
    permission.  Failing closed means the decision must be derived from the
    *expected* set, with the results matched into it, so a missing result is as
    loud as a denial.

Shape
    Result(rule, decision, detail)
    combine(results, *, expected) -> Verdict

    Decisions: ALLOW, DENY.  Verdicts: ALLOW, DENY, NOT_EVALUATED.

Deliberately not
    Does not run a rule.  Does not default the expected set.  Does not map an
    unrecognised decision to either outcome by position in an enum -- it denies
    and names the value.  Does not weight, score, or let a majority outvote a
    denial.

Evidence
    Failure class 1 (silent success) and class 2.  Observed where a rollup over
    an empty result list returned the permissive outcome, and where a rule that
    failed to load simply did not appear.
"""

from __future__ import annotations

from typing import NamedTuple, Sequence, Tuple

ALLOW = "allow"
DENY = "deny"
NOT_EVALUATED = "not-evaluated"


class Result(NamedTuple):
    rule: str
    decision: str
    detail: str = ""


class Verdict(NamedTuple):
    outcome: str
    denied_by: Tuple[str, ...]
    missing: Tuple[str, ...]
    unrecognised: Tuple[str, ...]
    unexpected: Tuple[str, ...]
    reason: str

    @property
    def allowed(self) -> bool:
        return self.outcome == ALLOW


def combine(results: Sequence[Result], *, expected: Sequence[str]) -> Verdict:
    """Combine results against the expected rule set.

    A rule in ``expected`` with no result is as loud as a denial, because the
    absence of a denial is not a permission.
    """
    if expected is None:
        raise ValueError(
            "the expected rule set is required; combining only the results that "
            "arrived treats a rule that failed to load as silent consent"
        )

    expectation = tuple(expected)
    by_rule = {}
    for result in results:
        by_rule.setdefault(result.rule, result)

    if not expectation:
        return Verdict(
            NOT_EVALUATED,
            (),
            (),
            (),
            (),
            "no rules were expected; a decision over an empty rule set is not a "
            "permission",
        )

    denied = []
    missing = []
    unrecognised = []

    for rule in expectation:
        result = by_rule.get(rule)
        if result is None:
            missing.append(rule)
            continue
        if result.decision == DENY:
            denied.append("%s (%s)" % (rule, result.detail or "no detail"))
        elif result.decision != ALLOW:
            unrecognised.append("%s returned %r" % (rule, result.decision))

    unexpected = tuple(sorted(set(by_rule) - set(expectation)))

    if denied or missing or unrecognised:
        parts = []
        if denied:
            parts.append("%d rule(s) denied: %s" % (len(denied), "; ".join(denied)))
        if missing:
            parts.append(
                "%d expected rule(s) produced no result (%s), which is as loud as a "
                "denial" % (len(missing), ", ".join(missing))
            )
        if unrecognised:
            parts.append(
                "%d rule(s) returned a decision this combiner does not recognise (%s); "
                "an unrecognised value denies" % (len(unrecognised), "; ".join(unrecognised))
            )
        return Verdict(
            DENY,
            tuple(denied),
            tuple(missing),
            tuple(unrecognised),
            unexpected,
            "; ".join(parts),
        )

    if unexpected:
        return Verdict(
            DENY,
            (),
            (),
            (),
            unexpected,
            "%d result(s) came from rules that were not expected (%s); the rule set "
            "and the results disagree, so the decision is not the one that was "
            "configured" % (len(unexpected), ", ".join(unexpected)),
        )

    return Verdict(
        ALLOW,
        (),
        (),
        (),
        (),
        "all %d expected rule(s) ran and allowed" % len(expectation),
    )


def require_allowed(results: Sequence[Result], *, expected: Sequence[str]) -> Verdict:
    """Raise unless every expected rule ran and allowed."""
    verdict = combine(results, expected=expected)
    if not verdict.allowed:
        raise ValueError("%s: %s" % (verdict.outcome, verdict.reason))
    return verdict
