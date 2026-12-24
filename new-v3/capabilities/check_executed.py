"""Assert each required check actually ran, to completion, on this exact commit.

Capability
    Match a set of required check names against a run history and require each to
    have a completed, non-cancelled, non-skipped run on the precise commit under
    review.

Design problem
    "Required checks passed" is assembled from whatever runs exist, and several
    different things produce the same green:

      * the check never ran.  It is required and absent, and an absent check has
        no failing status to report.
      * it ran on a different commit.  A run against the branch tip, or against
        the merge preview, or against the parent, is a run about different code.
      * it was skipped or cancelled.  Both terminate without a failure, so a
        status rollup that looks for failures finds none.
      * it is still in progress.  Not yet failed reads as not failing.

    A static check of the configuration cannot see any of this, because the
    configuration is correct -- the check *is* required.  Only the run history
    answers it, which is why this takes the history as input rather than trying
    to infer anything.

Shape
    Run(name, commit, status, conclusion)
    audit(runs, *, required, commit) -> Report

    Statuses: COMPLETED, IN_PROGRESS, QUEUED.  Conclusions: SUCCESS, FAILURE,
    CANCELLED, SKIPPED, NEUTRAL.

Deliberately not
    Does not fetch a history or call anything.  Does not accept a run on another
    commit, however recent.  Does not treat skipped, cancelled or neutral as
    success.  Does not infer a required set from the runs that exist, which would
    make the check tautological.

Evidence
    Failure class 1 (silent success) and class 3.  Observed where a required
    check's only run was against a different commit and the review reported all
    checks green.
"""

from __future__ import annotations

from typing import NamedTuple, Sequence, Tuple

COMPLETED = "completed"
IN_PROGRESS = "in-progress"
QUEUED = "queued"

SUCCESS = "success"
FAILURE = "failure"
CANCELLED = "cancelled"
SKIPPED = "skipped"
NEUTRAL = "neutral"

NEVER_RAN = "never-ran"
WRONG_COMMIT = "wrong-commit"
NOT_COMPLETED = "not-completed"
NOT_SUCCESSFUL = "not-successful"


class Run(NamedTuple):
    name: str
    commit: str
    status: str
    conclusion: str = ""


class Defect(NamedTuple):
    kind: str
    check: str
    detail: str


class Report(NamedTuple):
    defects: Tuple[Defect, ...]
    satisfied: Tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.defects

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)


def audit(
    runs: Sequence[Run], *, required: Sequence[str], commit: str
) -> Report:
    """Check each required name against the history for ``commit``."""
    if not commit:
        raise ValueError(
            "the commit under review must be named; a check that ran on some commit "
            "is not a check that ran on this one"
        )
    if not required:
        raise ValueError(
            "no checks were required; deriving the required set from the runs that "
            "exist makes the assertion tautological"
        )

    defects = []
    satisfied = []

    for name in required:
        for_name = [run for run in runs if run.name == name]
        if not for_name:
            defects.append(
                Defect(
                    NEVER_RAN,
                    name,
                    "required and never ran; an absent check has no failing status to "
                    "report",
                )
            )
            continue

        on_commit = [run for run in for_name if run.commit == commit]
        if not on_commit:
            others = sorted({run.commit for run in for_name})
            defects.append(
                Defect(
                    WRONG_COMMIT,
                    name,
                    "ran on %s and not on %s; a run against other code is a run about "
                    "other code" % (", ".join(others), commit),
                )
            )
            continue

        # The most advanced run for this check on this commit decides.
        completed = [run for run in on_commit if run.status == COMPLETED]
        if not completed:
            states = sorted({run.status for run in on_commit})
            defects.append(
                Defect(
                    NOT_COMPLETED,
                    name,
                    "is %s on %s; not yet failed is not the same as not failing"
                    % (", ".join(states), commit),
                )
            )
            continue

        conclusions = {run.conclusion for run in completed}
        if SUCCESS not in conclusions:
            defects.append(
                Defect(
                    NOT_SUCCESSFUL,
                    name,
                    "completed on %s with conclusion(s) %s; %s terminate without a "
                    "failure and a failure-seeking rollup finds none"
                    % (
                        commit,
                        ", ".join(sorted(c or "<none>" for c in conclusions)),
                        "skipped and cancelled runs",
                    ),
                )
            )
            continue

        satisfied.append(name)

    return Report(tuple(defects), tuple(satisfied))


def assert_executed(
    runs: Sequence[Run], *, required: Sequence[str], commit: str
) -> Report:
    """Raise unless every required check ran and succeeded on this commit."""
    report = audit(runs, required=required, commit=commit)
    if report.defects:
        lines = "\n".join("  [%s] %s: %s" % (d.kind, d.check, d.detail) for d in report.defects)
        raise ValueError(
            "%d of %d required check(s) are not satisfied on %s:\n%s"
            % (len(report.defects), len(required), commit, lines)
        )
    return report
