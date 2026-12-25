"""Catch a comment that still states the old value of the number beside it.

Capability
    Compare the numbers a comment states against the numbers in the code it
    annotates, and report the comments whose stated value no longer appears in
    the lines they describe.

Design problem
    A threshold is written with a comment explaining it: ``# 30 days: the
    retention window agreed with the data owner``.  The threshold changes to 90
    and the comment does not.  Nothing fails, and the comment is now the most
    confident wrong statement in the file -- more confident than no comment,
    because it carries a reason and a number, and the reason is still true.

    The next reader has to decide which is authoritative, and the comment usually
    wins, because the code is read as an implementation detail and the comment as
    the intent.  The decision is then made against a number nobody chose.

    The check has to be narrow to be usable.  Any number in any comment produces
    noise -- years, versions, issue numbers, counts of unrelated things.  What is
    checkable is the specific case where a comment states a number and the lines
    it annotates contain a *different* number of the same kind and none matching.
    That pairing is rarely coincidental, and it is exactly the stale-threshold
    shape.

Shape
    audit(files, *, window=2, ignore=DEFAULT_IGNORE) -> Report

    ``window`` is how many code lines after a comment it is taken to annotate.
    ``ignore`` holds the numeric patterns that are never thresholds -- years, a
    leading version, an issue reference.

Deliberately not
    Does not edit a comment.  Does not report a comment with no number, or code
    with no number: with nothing to compare, there is nothing to say.  Does not
    report a comment whose number appears anywhere in the window, even in a
    different role -- that is a false positive this cannot distinguish, and
    reporting it would get the check switched off.  Does not read files.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed as
    a threshold comment stating a value two changes behind the code, treated as
    authoritative in a review.
"""

from __future__ import annotations

import re
from typing import Mapping, NamedTuple, Sequence, Set, Tuple

STALE = "stale-comment"

_COMMENT = re.compile(r"#\s*(?P<text>.*)$")
_NUMBER = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w.])")

# Numbers that are never the threshold the comment is about.
DEFAULT_IGNORE: Tuple[str, ...] = (
    r"\b(?:19|20)\d{2}\b",  # a year
    r"#\d+",  # an issue reference
    r"\bv\d+(?:\.\d+)*\b",  # a version
)


class Finding(NamedTuple):
    kind: str
    path: str
    line_number: int
    comment: str
    stated: Tuple[str, ...]
    found: Tuple[str, ...]
    detail: str


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    comments_examined: int

    @property
    def ok(self) -> bool:
        return not self.findings


def _numbers(text: str, *, ignore: Sequence[str]) -> Set[str]:
    cleaned = text
    for pattern in ignore:
        cleaned = re.sub(pattern, " ", cleaned)
    return {match.group(1) for match in _NUMBER.finditer(cleaned)}


def _is_code(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def audit(
    files: Mapping[str, str],
    *,
    window: int = 2,
    ignore: Sequence[str] = DEFAULT_IGNORE,
) -> Report:
    """Compare each comment's numbers against the code lines it annotates."""
    if window < 1:
        raise ValueError("the window must cover at least one code line")

    findings = []
    examined = 0

    for path in sorted(files):
        lines = (files[path] or "").splitlines()

        for index, line in enumerate(lines):
            match = _COMMENT.search(line)
            if not match:
                continue

            stated = _numbers(match.group("text"), ignore=ignore)
            if not stated:
                continue
            examined += 1

            annotated = []
            cursor = index + 1
            while cursor < len(lines) and len(annotated) < window:
                if _is_code(lines[cursor]):
                    annotated.append(lines[cursor])
                elif annotated:
                    break
                cursor += 1

            if not annotated:
                continue

            found = _numbers(" ".join(annotated), ignore=ignore)
            if not found:
                continue
            if stated & found:
                continue

            findings.append(
                Finding(
                    STALE,
                    path,
                    index + 1,
                    match.group("text").strip(),
                    tuple(sorted(stated)),
                    tuple(sorted(found)),
                    "the comment states %s and the code it annotates uses %s; the "
                    "comment is the more confident of the two and usually wins a review"
                    % (", ".join(sorted(stated)), ", ".join(sorted(found))),
                )
            )

    return Report(tuple(findings), examined)


def assert_comments_current(
    files: Mapping[str, str],
    *,
    window: int = 2,
    ignore: Sequence[str] = DEFAULT_IGNORE,
) -> Report:
    """Raise when a comment's stated number is absent from the code beside it."""
    report = audit(files, window=window, ignore=ignore)
    if report.findings:
        lines = "\n".join(
            "  %s:%d %r -- %s" % (f.path, f.line_number, f.comment, f.detail)
            for f in report.findings
        )
        raise ValueError(
            "%d of %d numeric comment(s) disagree with their code:\n%s"
            % (len(report.findings), report.comments_examined, lines)
        )
    return report
