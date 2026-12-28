"""Require a machine-readable status on every plan item, and retire the deferrals.

Capability
    Check that each file in a plan tree declares a status token from a closed set
    plus an ISO date near the top, and -- the part that matters -- fail a deferred
    item whose own stated closure condition is now satisfied.

Design problem
    A plan tree accumulates items, each with a status.  Two failures run in
    parallel:

      * the status is unreadable.  It is prose, or it is absent, or it is a token
        nobody declared, and in all three cases no gate can act on it.  A plan
        whose statuses cannot be read is a plan nobody can report on, which is
        how a tree of fifty items becomes a tree nobody opens.
      * a deferral outlives its reason.  "Add a setup guide later" is honest when
        written and becomes a lie the day the guide ships -- and nothing notices,
        because the deferral names the thing it is waiting for and nothing ever
        re-reads that name.  Years later the plan still says the work is
        outstanding while the work is done, which makes every other claim in the
        plan suspect.

    The second is only checkable if the deferral states its closure condition in
    a form a machine can evaluate.  A deferral that says "later" states nothing
    and is itself a finding -- not because the intent is wrong, but because it
    can never be retired.

Shape
    Declaration(status, date, closes_when)
    parse(text, *, header_lines=10) -> Declaration | None
    check(files, *, resolves, today, statuses=DEFAULT_STATUSES) -> Report

    ``resolves(condition)`` answers whether a deferral's stated closure condition
    now holds.  ``today`` is a ``datetime.date``, passed in, never sampled; a
    file's ``date:`` is parsed with ``date.fromisoformat`` and compared as a
    date.  The status may be written ``status: open`` or ``**Status:** open``.
    No files is ``EmptyInput``.

Deliberately not
    Does not sample a clock or read a tree -- both are injected.  Does not accept
    a status outside the declared set.  Does not treat a missing status as any
    default.  Does not close an item by itself: a satisfied closure condition is
    reported so a person closes it, because the plan is the record and rewriting
    it automatically removes the only trace that it was ever wrong.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed as
    a deferral still claiming a setup guide was outstanding years after the guide
    shipped.
"""

from __future__ import annotations

import datetime as _dt
import re
from collections.abc import Mapping as _Mapping
from typing import Callable, Mapping, NamedTuple, Optional, Sequence, Tuple

from ground_rules.errors import EmptyInput, InputError, Unsatisfied
from ground_rules.require import require_count, require_names
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS, worst

__all__ = ["MISSING_STATUS", "UNKNOWN_STATUS", "MISSING_DATE", "FUTURE_DATE", "UNRETIRABLE_DEFERRAL",
           "DEFERRAL_SATISFIED", "VERDICT_OF", "Declaration", "Finding", "Report", "parse", "check",
           "assert_plan_current"]

OPEN = "open"
IN_PROGRESS = "in-progress"
DEFERRED = "deferred"
DONE = "done"
DROPPED = "dropped"

DEFAULT_STATUSES: Tuple[str, ...] = (OPEN, IN_PROGRESS, DEFERRED, DONE, DROPPED)

MISSING_STATUS = "missing-status"
UNKNOWN_STATUS = "unknown-status"
MISSING_DATE = "missing-date"
FUTURE_DATE = "future-date"
UNRETIRABLE_DEFERRAL = "unretirable-deferral"
DEFERRAL_SATISFIED = "deferral-satisfied"

# A key may be bold, as in `**Status:** open`: the colon sits inside or outside the asterisks.
_STATUS = re.compile(r"^\s*(?:\*\*)?status(?::\*\*|\*\*:|:)\s*(?P<value>\S+)\s*$", re.IGNORECASE)
_DATE = re.compile(r"^\s*(?:\*\*)?date(?::\*\*|\*\*:|:)\s*(?P<value>\d{4}-\d{2}-\d{2})\s*$", re.IGNORECASE)
_CLOSES = re.compile(r"^\s*(?:\*\*)?closes[-_ ]when(?::\*\*|\*\*:|:)\s*(?P<value>.+?)\s*$", re.IGNORECASE)

# A "closure condition" that states nothing a machine can ever evaluate. Matched as whole words, so
# "docs/monsoon.md" is not "soon" and "tbdx" is not "tbd".
_VAGUE = re.compile(
    r"(?<!\w)(?:later|eventually|soon|someday|tbd|when we can|in future)(?!\w)", re.IGNORECASE
)

# Every finding blocks. A satisfied deferral is the one that is not a failure of the file: the
# condition holds and a person must close the item, so it is INCONCLUSIVE rather than FAIL.
VERDICT_OF = {MISSING_STATUS: FAIL, UNKNOWN_STATUS: FAIL, MISSING_DATE: FAIL, FUTURE_DATE: FAIL,
              UNRETIRABLE_DEFERRAL: FAIL, DEFERRAL_SATISFIED: INCONCLUSIVE}


class Declaration(NamedTuple):
    status: Optional[str]
    date: Optional[str]
    closes_when: Optional[str]


class Finding(NamedTuple):
    kind: str
    path: str
    detail: str


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    counted: Mapping[str, int]

    @property
    def verdict(self) -> str:
        """The worst finding's verdict; PASS with none. `check` refuses an empty tree, so none means
        every file was read and was clean."""
        return worst(VERDICT_OF[f.kind] for f in self.findings) if self.findings else PASS

    @property
    def ok(self) -> bool:
        return self.verdict == PASS

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


def parse(text: str, *, header_lines: int = 10) -> Declaration:
    """Pull the declaration out of the first ``header_lines`` lines.

    The header bound is deliberate: a status buried in the body is a status
    nobody reading the file sees first, and a scan over the whole file would
    match a status word quoted in prose.
    """
    status = date = closes = None
    for line in (text or "").splitlines()[:header_lines]:
        if status is None:
            match = _STATUS.match(line)
            if match:
                status = match.group("value").strip().lower()
                continue
        if date is None:
            match = _DATE.match(line)
            if match:
                date = match.group("value")
                continue
        if closes is None:
            match = _CLOSES.match(line)
            if match:
                closes = match.group("value").strip()
    return Declaration(status, date, closes)


def check(
    files: Mapping[str, str],
    *,
    resolves: Callable[[str], bool],
    today: _dt.date,
    statuses: Sequence[str] = DEFAULT_STATUSES,
    header_lines: int = 10,
) -> Report:
    """Check every file in a plan tree.

    ``resolves(condition)`` answers whether a deferral's closure condition now
    holds -- typically "does this path exist" or "is this capability present".
    ``today`` is supplied, so the same tree checked twice gives the same answer.
    """
    if not isinstance(files, _Mapping):
        raise InputError("files must map path to text, not %s" % type(files).__name__)
    if not files:
        raise EmptyInput("files is empty; a plan tree of nothing has no statuses to read")
    for path, text in files.items():
        if not isinstance(text, str):
            raise InputError("files[%r] must be text, not %s" % (path, type(text).__name__))
    if not isinstance(today, _dt.date) or isinstance(today, _dt.datetime):
        raise InputError("today must be a date, not %s" % type(today).__name__)
    header_lines = require_count(header_lines, what="header_lines", minimum=1)
    statuses = require_names(statuses, what="statuses")

    permitted = frozenset(statuses)
    findings = []
    counted = {status: 0 for status in statuses}

    for path in sorted(files):
        declaration = parse(files[path], header_lines=header_lines)

        if declaration.status is None:
            findings.append(
                Finding(
                    MISSING_STATUS,
                    path,
                    "no status in the first %d line(s); a plan item with no readable "
                    "status cannot be reported on" % header_lines,
                )
            )
            continue

        if declaration.status not in permitted:
            findings.append(
                Finding(
                    UNKNOWN_STATUS,
                    path,
                    "status %r is not in the declared set (%s)"
                    % (declaration.status, ", ".join(sorted(permitted))),
                )
            )
            continue

        counted[declaration.status] += 1

        if declaration.date is None:
            findings.append(
                Finding(MISSING_DATE, path, "the status carries no date, so it cannot age")
            )
        else:
            try:
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", declaration.date):
                    raise ValueError(declaration.date)   # 3.11+ fromisoformat reads more than 3.9's
                dated = _dt.date.fromisoformat(declaration.date)
            except ValueError:
                findings.append(
                    Finding(
                        MISSING_DATE,
                        path,
                        "%r is not a real date, so the status cannot age" % declaration.date,
                    )
                )
            else:
                if dated > today:
                    findings.append(
                        Finding(
                            FUTURE_DATE,
                            path,
                            "the status is dated %s, which is after %s"
                            % (declaration.date, today.isoformat()),
                        )
                    )

        if declaration.status == DEFERRED:
            condition = declaration.closes_when
            if not condition:
                findings.append(
                    Finding(
                        UNRETIRABLE_DEFERRAL,
                        path,
                        "deferred with no closure condition, so nothing can ever "
                        "retire it",
                    )
                )
            elif _VAGUE.search(condition):
                findings.append(
                    Finding(
                        UNRETIRABLE_DEFERRAL,
                        path,
                        "the closure condition %r states nothing a machine can "
                        "evaluate, so nothing can ever retire it" % condition,
                    )
                )
            elif resolves(condition):
                findings.append(
                    Finding(
                        DEFERRAL_SATISFIED,
                        path,
                        "still deferred, and its closure condition %r now holds; the "
                        "plan claims work is outstanding that is done" % condition,
                    )
                )

    return Report(tuple(findings), counted)


def assert_plan_current(
    files: Mapping[str, str],
    *,
    resolves: Callable[[str], bool],
    today: _dt.date,
    statuses: Sequence[str] = DEFAULT_STATUSES,
    header_lines: int = 10,
) -> Report:
    """Raise Unsatisfied when any plan item is unreadable or outlived its deferral."""
    report = check(
        files,
        resolves=resolves,
        today=today,
        statuses=statuses,
        header_lines=header_lines,
    )
    if report.findings:
        lines = "\n".join(
            "  [%s] %s: %s" % (f.kind, f.path, f.detail) for f in report.findings
        )
        raise Unsatisfied("%d plan defect(s):\n%s" % (len(report.findings), lines),
                          verdict=report.verdict, result=report)
    return report
