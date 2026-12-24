"""Recount an artifact's own members from a declared anchor, with no source parsing.

Capability
    An artifact declares how many things it contains.  This recomputes that count
    from the artifact itself against a caller-declared anchor kind, and reports
    SKIPPED -- never a pass -- when the anchor is not one it recognises.

Design problem
    A ledger says "41 rows".  Nothing recomputes it, so a list that silently
    shrank to 38 reads as correct forever.  Checking it against the *source*
    moves the problem rather than solving it: the source may have shrunk too, and
    re-reading the source is the expensive step the ledger existed to avoid.  The
    cheap, honest check is to recount the artifact's own members.

    Two further things matter, both learned the hard way:

      * an unrecognised anchor must not read as a pass.  A typo in the anchor
        name is the most likely way this gate dies, and dying as a pass is worse
        than not existing.
      * rows and columns must be declared separately.  A ledger can balance on
        row count while the decision-bearing columns have been dropped, and a
        row-only check calls that intact.

Shape
    recount(text, anchor) -> int | None
    check(text, *, anchor, rows, columns=None) -> Result

    Anchors: ``table`` (data rows of the largest contiguous pipe-table block),
    ``list`` (top-level bullet items), ``heading`` (ATX headings), ``id:<prefix>``
    (unique tokens starting with a prefix), ``re:<pattern>`` (unique whole
    matches).  ``None`` from ``recount`` means "not recognised".

Deliberately not
    Does not parse the source the artifact was built from.  Does not repair a
    mismatch.  Does not accept the declared count as a default when it cannot
    recount.  Does not use ``findall``: a pattern carrying a capture group makes
    ``findall`` return the *group*, which silently collapses the count -- so this
    uses ``finditer`` and ``group(0)`` throughout.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  The two
    implementation traps are observed, not hypothetical: the ``findall`` capture
    collapse, and a pattern arriving double-escaped from a configuration file, so
    both the collapsed and the literal form are tried.
"""

from __future__ import annotations

import re
from typing import NamedTuple, Optional, Sequence

PASS = "pass"
FAIL = "fail"
SKIPPED = "skipped"

TABLE = "table"
LIST = "list"
HEADING = "heading"
ID_PREFIX = "id:"
REGEX = "re:"

_RULE = frozenset("|-: ")
_BULLET = re.compile(r"^(?:[-*+]|\d+[.)])\s+\S")
_ATX = re.compile(r"^#{1,6}\s+\S", re.MULTILINE)
_TOKEN = re.compile(r"[A-Za-z0-9_.:-]+")


class Result(NamedTuple):
    status: str
    reason: str
    declared_rows: Optional[int]
    counted_rows: Optional[int]
    declared_columns: Optional[int]
    counted_columns: Optional[int]


def _count_distinct(pattern: str, text: str) -> Optional[int]:
    try:
        compiled = re.compile(pattern)
    except re.error:
        return None
    # group(0), never findall: a capture group makes findall return the group,
    # which silently collapses the count.
    return len({match.group(0) for match in compiled.finditer(text)})


def _unique_matches(pattern: str, text: str) -> Optional[int]:
    """Count distinct whole matches, allowing for a double-escaped pattern.

    A pattern that travelled through a configuration file often arrives with its
    backslashes doubled.  The doubled form usually still *compiles* -- ``\\\\d``
    is a valid pattern matching a literal backslash -- so it fails by matching
    nothing rather than by raising, and a count of zero reads as "the artifact is
    empty" instead of "the pattern was mangled".

    So the collapsed form is tried only when the pattern contains a doubled
    backslash and the literal form found nothing.  A genuine zero is still
    reported as zero: if the collapsed form also finds nothing, nothing is what
    comes back.
    """
    literal = _count_distinct(pattern, text)
    if literal:
        return literal
    collapsed = pattern.replace("\\\\", "\\")
    if collapsed != pattern:
        recovered = _count_distinct(collapsed, text)
        if recovered:
            return recovered
        if literal is None:
            return recovered
    return literal


def _largest_table(text: str) -> Sequence[Sequence[str]]:
    """Return the cells of the largest contiguous pipe-table block, header included."""
    best: list = []
    current: list = []
    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            current.append(line)
        else:
            if len(current) > len(best):
                best = current
            current = []
    if len(current) > len(best):
        best = current
    return [[cell.strip() for cell in row.strip().strip("|").split("|")] for row in best]


def count_table_rows(text: str) -> int:
    """Data rows of the largest pipe-table block: header and rule line excluded."""
    rows = _largest_table(text)
    data = 0
    for index, row in enumerate(rows):
        if index == 0:
            continue
        joined = "".join(row)
        if index == 1 and joined and set(joined) <= _RULE and "-" in joined:
            continue
        data += 1
    return data


def count_table_columns(text: str) -> int:
    """Columns declared by the header of the largest pipe-table block."""
    rows = _largest_table(text)
    return len(rows[0]) if rows else 0


def recount(text: str, anchor: str) -> Optional[int]:
    """Recount the artifact's members.  None means the anchor was not recognised."""
    name = (anchor or "").strip()
    if not name:
        return None
    if name == TABLE:
        return count_table_rows(text)
    if name == LIST:
        return sum(1 for line in text.splitlines() if _BULLET.match(line))
    if name == HEADING:
        return len(_ATX.findall(text))
    if name.startswith(ID_PREFIX):
        prefix = name[len(ID_PREFIX):]
        if not prefix:
            return None
        return len({t for t in _TOKEN.findall(text) if t.startswith(prefix)})
    if name.startswith(REGEX):
        return _unique_matches(name[len(REGEX):], text)
    return None


def check(
    text: str,
    *,
    anchor: str,
    rows: int,
    columns: Optional[int] = None,
) -> Result:
    """Compare declared counts against recounted ones.

    ``columns`` is separate on purpose: a ledger can balance on rows while the
    decision-bearing columns are gone.
    """
    counted = recount(text, anchor)
    if counted is None:
        return Result(
            SKIPPED,
            "anchor %r not recognised; an unrecognised anchor is not a pass" % anchor,
            rows,
            None,
            columns,
            None,
        )

    counted_columns = count_table_columns(text) if anchor == TABLE else None

    if counted != rows:
        return Result(
            FAIL,
            "declared %d member(s), recounted %d from anchor %r" % (rows, counted, anchor),
            rows,
            counted,
            columns,
            counted_columns,
        )

    if columns is not None:
        if counted_columns is None:
            return Result(
                SKIPPED,
                "columns were declared but anchor %r carries no column dimension" % anchor,
                rows,
                counted,
                columns,
                None,
            )
        if counted_columns != columns:
            return Result(
                FAIL,
                "rows balance at %d but declared %d column(s) and recounted %d; "
                "a ledger can balance on rows while the deciding columns are gone"
                % (counted, columns, counted_columns),
                rows,
                counted,
                columns,
                counted_columns,
            )

    return Result(PASS, "recount agrees", rows, counted, columns, counted_columns)
