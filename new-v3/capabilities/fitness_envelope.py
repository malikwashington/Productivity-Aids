"""An unreadable response becomes a row, not a gap.

Capability
    Turn each response from an external source into a row -- including the ones
    that could not be read -- carrying an explicit no-claim marker, the exception
    by name, a size-capped excerpt of the raw envelope, and a coverage value that
    cannot be read as "absent".

Design problem
    A pass over many external responses produces a table of results, and the
    responses that could not be parsed produce nothing.  The table is then
    complete-looking and wrong in the way that matters most: the subjects whose
    data was unreadable are indistinguishable from subjects that were never
    looked at, and both are indistinguishable from subjects with no data.

    Three things have to be in the row for it to be honest:

      * an explicit no-claim marker.  Not a null, not a zero, not an empty
        string -- a value whose only meaning is "this was looked at and could not
        be read".  Nulls already mean several things in any real table.
      * the exception, by name.  A hundred rows failing with the same parse error
        is one bug; a hundred rows failing with a hundred different errors is a
        hundred subjects.  The distinction is free if the name is recorded and
        impossible afterwards if it is not.
      * a capped excerpt of what arrived.  Enough to diagnose the shape, bounded
        so one enormous response cannot make the output unusable.

    And the honesty rule: the coverage column's no-claim value must never be
    counted as absence.  A report saying "30 covered, 200,000 none" is only
    truthful if "none" means none and not "we could not tell".

Shape
    envelope(subject, *, payload=None, error=None, raw="",
             cap=512) -> Row
    coverage(rows) -> Coverage

    Coverage separates covered, genuinely-absent and no-claim as three counts.

Deliberately not
    Does not parse -- the caller parses and hands over either the payload or the
    exception.  Does not retry.  Does not drop a row.  Does not let the no-claim
    value participate in an absence count.  Does not log the raw envelope.

Evidence
    Failure class 1 (a silent wrong result) and class 3.  Observed where a
    payload recorded 30 subjects covered against 200,000 recorded as "none", with
    no way to tell how many of those were unreadable.
"""

from __future__ import annotations

from typing import Any, NamedTuple, Optional, Sequence

COVERED = "covered"
ABSENT = "absent"
NO_CLAIM = "no-claim"

DEFAULT_CAP = 512


class Row(NamedTuple):
    subject: str
    coverage: str  # COVERED, ABSENT or NO_CLAIM -- never a null
    payload: Optional[Any]
    error_type: str
    error_message: str
    raw_excerpt: str
    raw_length: int

    @property
    def claims_anything(self) -> bool:
        return self.coverage != NO_CLAIM


class Coverage(NamedTuple):
    covered: int
    absent: int
    no_claim: int

    @property
    def total(self) -> int:
        return self.covered + self.absent + self.no_claim

    @property
    def honest(self) -> bool:
        """True when nothing was unreadable, so 'absent' really means absent."""
        return self.no_claim == 0

    def describe(self) -> str:
        line = "%d covered, %d absent, %d no-claim of %d" % (
            self.covered,
            self.absent,
            self.no_claim,
            self.total,
        )
        if self.no_claim:
            line += (
                "; the absent count is only truthful once the %d no-claim row(s) are "
                "resolved, because 'none' and 'could not tell' are different answers"
                % self.no_claim
            )
        return line


def envelope(
    subject: str,
    *,
    payload: Optional[Any] = None,
    error: Optional[BaseException] = None,
    raw: str = "",
    cap: int = DEFAULT_CAP,
    absent: bool = False,
) -> Row:
    """Build one row.

    ``error`` present means unreadable: the row carries NO_CLAIM.  ``absent=True``
    with no error means the source answered and had nothing -- a different and
    stronger statement.
    """
    if not subject:
        raise ValueError("a row must name its subject")
    if cap < 1:
        raise ValueError("the excerpt cap must be at least 1")
    if error is not None and payload is not None:
        raise ValueError(
            "a row carries either a payload or an error, not both; both means the "
            "parse outcome is ambiguous"
        )

    text = raw or ""
    excerpt = text[:cap]
    if len(text) > cap:
        excerpt += "...[%d of %d characters]" % (cap, len(text))

    if error is not None:
        return Row(
            subject,
            NO_CLAIM,
            None,
            type(error).__name__,
            str(error),
            excerpt,
            len(text),
        )

    if absent:
        return Row(subject, ABSENT, None, "", "", excerpt, len(text))

    if payload is None:
        raise ValueError(
            "a row with no payload, no error and absent=False makes no statement; "
            "say which of the three it is"
        )

    return Row(subject, COVERED, payload, "", "", excerpt, len(text))


def coverage(rows: Sequence[Row]) -> Coverage:
    """Count the three outcomes separately.

    No-claim never joins the absent count: a report saying "30 covered, 200,000
    none" is only truthful if none means none.
    """
    covered = sum(1 for row in rows if row.coverage == COVERED)
    absent = sum(1 for row in rows if row.coverage == ABSENT)
    unreadable = sum(1 for row in rows if row.coverage == NO_CLAIM)

    unknown = [row.subject for row in rows if row.coverage not in (COVERED, ABSENT, NO_CLAIM)]
    if unknown:
        raise ValueError(
            "row(s) %s carry an unrecognised coverage value" % ", ".join(unknown[:5])
        )

    return Coverage(covered, absent, unreadable)


def error_classes(rows: Sequence[Row]) -> dict:
    """Unreadable rows grouped by exception type.

    A hundred rows failing with one error is one bug; a hundred rows failing with
    a hundred errors is a hundred subjects.
    """
    grouped: dict = {}
    for row in rows:
        if row.coverage == NO_CLAIM and row.error_type:
            grouped[row.error_type] = grouped.get(row.error_type, 0) + 1
    return grouped
