"""Assert each required check actually ran, to completion, on this exact commit.

Capability
    Match a set of required check names against a run history and require each to
    have a completed, non-cancelled, non-skipped run on the precise commit under
    review, the latest run of each check being the one that decides.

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
      * an old success hides a newer failure.  A check that passed at ten o'clock and
        failed on the rerun at eleven is failing, whatever the history also holds.

    A static check of the configuration cannot see any of this, because the
    configuration is correct -- the check *is* required.  Only the run history
    answers it, which is why this takes the history as input rather than trying
    to infer anything.

Shape
    Run(name, commit, status, started_at, conclusion="")
    audit(runs, *, required, commit, now=None) -> Report
    assert_executed(runs, *, required, commit, now=None) -> Report

    Statuses: COMPLETED, IN_PROGRESS, QUEUED.  Conclusions: SUCCESS, FAILURE,
    CANCELLED, SKIPPED, NEUTRAL.  ``started_at`` is a finite number of seconds; of the runs
    of one check on the commit, the one with the greatest decides, so a rerun that is in
    progress gives NOT_COMPLETED.  Runs that started at the same instant must all agree: the
    worse of them decides.  When ``now`` is given, a run that starts after it is refused.

    A Report's ``verdict`` is the worst of its defects: never-ran and not-completed are
    INCONCLUSIVE, wrong-commit and not-successful are FAIL, none is PASS.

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

from typing import NamedTuple, Optional, Sequence, Tuple

from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_finite, require_names, require_sequence_not_str, time_fault
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS, worst

__all__ = ["COMPLETED", "IN_PROGRESS", "QUEUED", "SUCCESS", "FAILURE", "CANCELLED", "SKIPPED", "NEUTRAL",
           "NEVER_RAN", "WRONG_COMMIT", "NOT_COMPLETED", "NOT_SUCCESSFUL", "VERDICT_OF", "Run", "Defect",
           "Report", "audit", "assert_executed"]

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

# The run statuses and conclusions above are inputs, not judgements; these four are the states.
STATES = (NEVER_RAN, NOT_COMPLETED, WRONG_COMMIT, NOT_SUCCESSFUL)
VERDICT_OF = {NEVER_RAN: INCONCLUSIVE, NOT_COMPLETED: INCONCLUSIVE, WRONG_COMMIT: FAIL, NOT_SUCCESSFUL: FAIL}


class Run(NamedTuple):
    name: str
    commit: str
    status: str
    started_at: float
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

    @property
    def verdict(self) -> str:
        if not self.defects:
            return PASS
        return worst(VERDICT_OF[d.kind] for d in self.defects)

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)


def _history(runs: object, *, now: Optional[float]) -> Tuple[Run, ...]:
    """The runs, each a Run with a usable start time, or InputError."""
    found = require_sequence_not_str(runs, what="runs")
    stamps = []
    for run in found:
        if not isinstance(run, Run):
            raise InputError("every run must be a Run, got %s" % type(run).__name__)
        for field in ("name", "commit", "status"):
            if not isinstance(getattr(run, field), str):
                raise InputError("run %r has a %s that is not text" % (run.name, field))
        stamp = require_finite(run.started_at, what="started_at of run %r" % (run.name,))
        if now is not None and time_fault(stamp, now=now) == "future":
            raise InputError("run %r starts at %r, after now (%r); a run from the future cannot be the "
                             "latest" % (run.name, stamp, now))
        stamps.append(stamp)
    return tuple(run._replace(started_at=stamp) for run, stamp in zip(found, stamps))


def audit(
    runs: Sequence[Run], *, required: Sequence[str], commit: str, now: Optional[float] = None
) -> Report:
    """Check each required name against the history for ``commit``; the latest run of each decides."""
    if not isinstance(commit, str) or not commit.strip():
        raise InputError(
            "the commit under review must be named; a check that ran on some commit "
            "is not a check that ran on this one"
        )
    if now is not None:
        now = require_finite(now, what="now")
    names = require_names(required, what="required")
    history = _history(runs, now=now)

    defects = []
    satisfied = []

    for name in names:
        for_name = [run for run in history if run.name == name]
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

        # The latest run for this check on this commit decides; runs that began together all count.
        latest_start = max(run.started_at for run in on_commit)
        latest = [run for run in on_commit if run.started_at == latest_start]
        unfinished = [run for run in latest if run.status != COMPLETED]
        if unfinished:
            states = sorted({run.status for run in unfinished})
            defects.append(
                Defect(
                    NOT_COMPLETED,
                    name,
                    "is %s on %s; not yet failed is not the same as not failing"
                    % (", ".join(states), commit),
                )
            )
            continue

        conclusions = {run.conclusion for run in latest}
        if conclusions != {SUCCESS}:
            defects.append(
                Defect(
                    NOT_SUCCESSFUL,
                    name,
                    "its latest run on %s concluded %s; %s terminate without a "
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
    runs: Sequence[Run], *, required: Sequence[str], commit: str, now: Optional[float] = None
) -> Report:
    """Raise Unsatisfied unless every required check ran and succeeded on this commit."""
    report = audit(runs, required=required, commit=commit, now=now)
    if report.defects:
        lines = "\n".join("  [%s] %s: %s" % (d.kind, d.check, d.detail) for d in report.defects)
        raise Unsatisfied(
            "%d of %d required check(s) are not satisfied on %s:\n%s"
            % (len(report.defects), len(report.defects) + len(report.satisfied), commit, lines),
            verdict=report.verdict,
            result=report,
        )
    return report
