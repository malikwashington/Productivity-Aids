"""Flag a merge with no by-source arm and an overwrite with no column list.

Capability
    Lint set-modifying statements for two specific omissions: a merge that has no
    arm for rows present only in the source, and an overwrite that names no
    target column list.  Comments and string literals are stripped first.

Design problem
    Two omissions in set-modifying statements are invisible in review and
    produce silent, partial, permanent results:

      * a merge with no not-matched-by-source arm.  Rows that exist in the target
        and not in the source are left exactly as they were, which is correct for
        an upsert and wrong for a statement whose file claims to make the target
        a copy of the source.  Nothing fails; the target is simply a union of
        every version it has ever had.
      * an overwrite with no parenthesised column list.  The statement depends on
        positional correspondence with the select, so inserting a column anywhere
        upstream shifts every value one place.  The types usually still match,
        which is why it ships.

    Both are easy to lint and almost never linted, and both need the text
    stripped of comments and literals first -- otherwise a keyword mentioned in a
    comment or inside a quoted string satisfies the check, which is worse than no
    check because the gap is now believed covered.

Shape
    strip_noise(sql) -> str
    lint(statements) -> [Finding]
    assert_clean(statements) -> None

    ``statements`` maps a label to statement text and may not be empty, and no
    statement may be blank.  A statement whose text claims authority over the
    target ("full refresh", "mirror", "replace", as whole words) raises the
    severity of a missing by-source arm, because that is the case where the
    omission contradicts the stated intent.  `strip_noise` reads comments and
    string literals in one left-to-right pass, so a ``--`` inside a string is not
    a comment and a quote inside a comment does not open a string (b2 D11).  An
    overwrite may name a ``PARTITION (...)`` clause before its column list.

Deliberately not
    Does not parse SQL into a tree -- a lexical check over stripped text is what
    makes this portable across dialects, and the two patterns are lexical.  Does
    not execute anything.  Does not rewrite a statement.  Does not judge whether
    the by-source arm's *action* is right.

Evidence
    Failure class 1 (silent wrong result).  Observed as a merge whose file header
    described it as a full refresh and which had no by-source arm, leaving a
    target that accumulated every row it had ever held.
"""

from __future__ import annotations

import re
from typing import List, Mapping, NamedTuple, Optional, Sequence, Tuple

from ground_rules.errors import EmptyInput, InputError, Unsatisfied
from ground_rules.verdict import FAIL

from ._inputs import require_mapping

__all__ = ["MISSING_BY_SOURCE_ARM", "OVERWRITE_WITHOUT_COLUMNS", "AUTHORITY_CLAIMS", "VERDICT_OF",
           "Finding", "StatementDefects", "strip_noise", "lint", "assert_clean"]

MISSING_BY_SOURCE_ARM = "missing-by-source-arm"
OVERWRITE_WITHOUT_COLUMNS = "overwrite-without-column-list"

# Both omissions are defects, whatever the severity.
VERDICT_OF = {MISSING_BY_SOURCE_ARM: FAIL, OVERWRITE_WITHOUT_COLUMNS: FAIL}

_MERGE = re.compile(r"\bmerge\s+into\b", re.IGNORECASE)
_BY_SOURCE = re.compile(r"\bnot\s+matched\s+by\s+source\b", re.IGNORECASE)
_OVERWRITE = re.compile(
    r"\b(?:insert\s+overwrite(?:\s+table)?|overwrite\s+into)\s+(?P<target>[A-Za-z0-9_.`\"\[\]]+)",
    re.IGNORECASE,
)
_PARTITION = re.compile(r"\s*partition\s*\(", re.IGNORECASE)
_QUERY_START = re.compile(r"\s*(?:select|with|values|table|from)\b", re.IGNORECASE)

# Whole words only: "mirrored" and "replacement" make no claim about the target.
AUTHORITY_CLAIMS = ("full refresh", "mirror", "replace", "authoritative", "source of truth")
_AUTHORITY = re.compile(
    r"\b(?:%s)\b" % "|".join(r"\s+".join(map(re.escape, claim.split())) for claim in AUTHORITY_CLAIMS),
    re.IGNORECASE,
)


class Finding(NamedTuple):
    kind: str
    label: str
    severity: str  # "high" when the text claims authority over the target
    detail: str


class StatementDefects(Unsatisfied):
    """A statement carries a defect. `.result` is the findings."""


def strip_noise(sql: str) -> str:
    """Remove comments and string literals, in one pass from the left.

    Done first and always: a keyword inside a comment or a quoted string would
    otherwise satisfy the check, which is worse than no check because the gap is
    then believed covered. One pass, because the first of ``--``, ``/*`` and a
    quote decides what the rest is: ``'--'`` is a string, not a comment, and
    ``-- it's`` is a comment, not an unclosed string. A literal or block comment
    that never closes runs to the end. A backtick-quoted identifier is kept, and
    nothing inside it starts a comment.
    """
    if not isinstance(sql, str):
        raise InputError("sql must be a str, not %s" % type(sql).__name__)
    out: List[str] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if sql.startswith("--", i):
            end = sql.find("\n", i)
            out.append(" ")
            i = n if end < 0 else end
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            out.append(" ")
            i = n if end < 0 else end + 2
        elif c in "'\"":
            i = _skip_quoted(sql, i, c)
            out.append(c * 2)
        elif c == "`":
            end = sql.find("`", i + 1)
            end = n if end < 0 else end + 1
            out.append(sql[i:end])
            i = end
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _skip_quoted(sql: str, start: int, quote: str) -> int:
    """The index after the literal that opens at `start`; a doubled quote is an escaped quote."""
    i = start + 1
    while i < len(sql):
        if sql[i] == quote:
            if sql.startswith(quote, i + 1):
                i += 2
                continue
            return i + 1
        i += 1
    return len(sql)


def _claims_authority(sql: str) -> bool:
    return bool(_AUTHORITY.search(sql or ""))


def _balanced(text: str, start: int) -> Optional[Tuple[str, int]]:
    """The text inside the parenthesis that opens at `start`, and the index after it."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[start + 1:i], i + 1
    return None


def _has_column_list(text: str, position: int) -> bool:
    """Whether a column list follows the target at `position`, with PARTITION (...) allowed either side."""
    partition_seen = False
    while position < len(text):
        partition = _PARTITION.match(text, position)
        if partition and not partition_seen:
            closed = _balanced(text, partition.end() - 1)
            if closed is None:
                return False
            partition_seen, position = True, closed[1]
            continue
        rest = text[position:]
        stripped = rest.lstrip()
        if not stripped.startswith("("):
            return False
        closed = _balanced(text, position + len(rest) - len(stripped))
        # A parenthesis holding a query is the select, not a column list.
        return closed is not None and not _QUERY_START.match(closed[0])
    return False


def lint(statements: Mapping[str, str]) -> Sequence[Finding]:
    """Lint every statement for the two omissions.

    An empty mapping is EmptyInput, and a blank statement or one that is not a str is InputError: nothing
    linted must not read as clean.
    """
    require_mapping(statements, what="statements")
    if not statements:
        raise EmptyInput("statements is empty; nothing was linted")
    findings = []

    for label in sorted(statements, key=str):
        original = statements[label]
        if not isinstance(label, str) or not isinstance(original, str) or not original.strip():
            raise InputError("statements maps a label to a statement (a non-blank str); got %r: %r" % (label, original))
        text = strip_noise(original)
        authoritative = _claims_authority(original)

        if _MERGE.search(text) and not _BY_SOURCE.search(text):
            findings.append(
                Finding(
                    MISSING_BY_SOURCE_ARM,
                    label,
                    "high" if authoritative else "medium",
                    "a merge with no not-matched-by-source arm leaves target-only rows "
                    "untouched; nothing fails and the target becomes a union of every "
                    "version it has ever held"
                    + (
                        " -- and the statement's own text claims authority over the "
                        "target, which the omission contradicts"
                        if authoritative
                        else ""
                    ),
                )
            )

        for match in _OVERWRITE.finditer(text):
            if not _has_column_list(text, match.end()):
                findings.append(
                    Finding(
                        OVERWRITE_WITHOUT_COLUMNS,
                        label,
                        "high",
                        "the overwrite into %s names no column list, so it depends on "
                        "positional correspondence with the select; inserting a column "
                        "upstream shifts every value one place, and the types usually "
                        "still match" % match.group("target"),
                    )
                )

    return tuple(findings)


def assert_clean(statements: Mapping[str, str]) -> None:
    """Raise `StatementDefects` when any statement carries either omission."""
    findings = lint(statements)
    if findings:
        lines = "\n".join(
            "  [%s/%s] %s: %s" % (f.severity, f.kind, f.label, f.detail) for f in findings
        )
        raise StatementDefects("%d statement defect(s):\n%s" % (len(findings), lines), verdict=FAIL, result=findings)
