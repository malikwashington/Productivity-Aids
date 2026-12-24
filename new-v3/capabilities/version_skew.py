"""Check today's content against the revision that is actually deployed.

Capability
    Plan and adjudicate a skew check: load the content a change produces using
    the *deployed* revision's code, not the current one, and report the pairs
    that only the deployed side rejects.

Design problem
    Content and the code that reads it are released on different clocks.  A
    change to content is validated by today's loader, merged, and then read by
    whatever is deployed -- which may be weeks behind and may not understand a
    field that today's loader added last Tuesday.

    Every check in the usual set is blind to this by construction, because they
    all run against one revision:

      * a schema check validates content against today's schema;
      * a contract check compares two snapshots taken by the same code;
      * a change detector reports what changed, not who can read it.

    The failure is one-directional, which is what makes it easy to miss: today's
    loader reading older content is the case everybody tests, because that is
    what happens locally.  The deployed loader reading newer content is the case
    that breaks, and it only happens in the one environment nobody has a copy of.

    So the check needs both revisions present at once, and it needs to report
    which side rejected what -- a pair that both sides reject is a content bug,
    and a pair only the deployed side rejects is skew.

Shape
    Pair(name, content)
    audit(pairs, *, load_current, load_deployed, deployed_revision) -> Report

    Both loaders are injected: materialising the deployed revision is the
    caller's job, and keeping it out of here is what makes this testable without
    a checkout.

Deliberately not
    Does not fetch or materialise a revision.  Does not import anything.  Does not
    treat "the deployed loader raised" as a content error -- that is the finding.
    Does not pass when no pairs were checked: a skew check over nothing is not a
    clean skew check.

Evidence
    Failure class 6 (trusting a channel that does not carry the guarantee) and
    class 3.  Observed where content using a newly-added field was merged and the
    deployed reader rejected every file in the set.
"""

from __future__ import annotations

from typing import Any, Callable, NamedTuple, Optional, Sequence, Tuple

SKEW = "skew"
CONTENT_ERROR = "content-error"
REGRESSION = "regression"
DIVERGENT_RESULT = "divergent-result"

PROVEN = "proven"
FOUND = "found"
NOT_CHECKED = "not-checked"


class Pair(NamedTuple):
    name: str
    content: Any


class Finding(NamedTuple):
    kind: str
    name: str
    detail: str


class Report(NamedTuple):
    status: str
    findings: Tuple[Finding, ...]
    checked: int
    deployed_revision: str
    reason: str

    @property
    def ok(self) -> bool:
        return self.status == PROVEN

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


def _attempt(loader: Callable[[Any], Any], content: Any):
    try:
        return loader(content), None
    except Exception as exc:  # noqa: BLE001 -- the rejection is the observation
        return None, "%s: %s" % (type(exc).__name__, exc)


def audit(
    pairs: Sequence[Pair],
    *,
    load_current: Callable[[Any], Any],
    load_deployed: Callable[[Any], Any],
    deployed_revision: str,
    compare_results: bool = False,
) -> Report:
    """Load every pair with both revisions and classify the disagreements.

    ``compare_results=True`` additionally reports pairs both loaders accept while
    producing different values -- a quieter skew than a rejection and a worse one,
    because nothing fails.
    """
    if not deployed_revision:
        raise ValueError(
            "the deployed revision must be named; a skew report that cannot say what "
            "it compared against is not evidence"
        )

    findings = []

    for pair in pairs:
        current, current_error = _attempt(load_current, pair.content)
        deployed, deployed_error = _attempt(load_deployed, pair.content)

        if current_error and deployed_error:
            findings.append(
                Finding(
                    CONTENT_ERROR,
                    pair.name,
                    "both revisions reject this, so it is a content defect rather than "
                    "skew (current: %s)" % current_error,
                )
            )
            continue

        if deployed_error:
            findings.append(
                Finding(
                    SKEW,
                    pair.name,
                    "today's loader accepts this and the deployed revision %s rejects "
                    "it: %s" % (deployed_revision, deployed_error),
                )
            )
            continue

        if current_error:
            findings.append(
                Finding(
                    REGRESSION,
                    pair.name,
                    "the deployed revision %s accepts this and today's loader rejects "
                    "it: %s" % (deployed_revision, current_error),
                )
            )
            continue

        if compare_results and current != deployed:
            findings.append(
                Finding(
                    DIVERGENT_RESULT,
                    pair.name,
                    "both revisions accept this and produce different values; nothing "
                    "fails, and the deployed behaviour is the one that ships",
                )
            )

    if not pairs:
        return Report(
            NOT_CHECKED,
            (),
            0,
            deployed_revision,
            "no pairs were checked; a skew check over nothing is not a clean one",
        )

    if findings:
        return Report(
            FOUND,
            tuple(findings),
            len(pairs),
            deployed_revision,
            "%d finding(s) across %d pair(s) against %s"
            % (len(findings), len(pairs), deployed_revision),
        )

    return Report(
        PROVEN,
        (),
        len(pairs),
        deployed_revision,
        "%d pair(s) load identically under today's code and %s"
        % (len(pairs), deployed_revision),
    )


def require_no_skew(
    pairs: Sequence[Pair],
    *,
    load_current: Callable[[Any], Any],
    load_deployed: Callable[[Any], Any],
    deployed_revision: str,
    compare_results: bool = False,
) -> Report:
    """Raise unless every pair is readable by the deployed revision."""
    report = audit(
        pairs,
        load_current=load_current,
        load_deployed=load_deployed,
        deployed_revision=deployed_revision,
        compare_results=compare_results,
    )
    if not report.ok:
        lines = "\n".join("  [%s] %s: %s" % (f.kind, f.name, f.detail) for f in report.findings)
        raise ValueError("%s\n%s" % (report.reason, lines) if lines else report.reason)
    return report


def skew_only(report: Report) -> Tuple[Finding, ...]:
    """Just the findings that are skew, for a caller that fixes content separately."""
    return report.of_kind(SKEW)
