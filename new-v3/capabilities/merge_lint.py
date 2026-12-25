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

    ``statements`` maps a label to statement text.  A statement whose text claims
    authority over the target ("full refresh", "mirror", "replace") raises the
    severity of a missing by-source arm, because that is the case where the
    omission contradicts the stated intent.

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
from typing import Mapping, NamedTuple, Sequence, Tuple

MISSING_BY_SOURCE_ARM = "missing-by-source-arm"
OVERWRITE_WITHOUT_COLUMNS = "overwrite-without-column-list"

_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_SINGLE_QUOTED = re.compile(r"'(?:''|[^'])*'", re.DOTALL)
_DOUBLE_QUOTED = re.compile(r'"(?:""|[^"])*"', re.DOTALL)

_MERGE = re.compile(r"\bmerge\s+into\b", re.IGNORECASE)
_BY_SOURCE = re.compile(r"\bnot\s+matched\s+by\s+source\b", re.IGNORECASE)
_OVERWRITE = re.compile(
    r"\b(?:insert\s+overwrite(?:\s+table)?|overwrite\s+into)\s+(?P<target>[A-Za-z0-9_.`\"\[\]]+)"
    r"(?P<tail>\s*\(?)",
    re.IGNORECASE,
)

AUTHORITY_CLAIMS = ("full refresh", "mirror", "replace", "authoritative", "source of truth")


class Finding(NamedTuple):
    kind: str
    label: str
    severity: str  # "high" when the text claims authority over the target
    detail: str


def strip_noise(sql: str) -> str:
    """Remove comments and string literals.

    Done first and always: a keyword inside a comment or a quoted string would
    otherwise satisfy the check, which is worse than no check because the gap is
    then believed covered.
    """
    text = _BLOCK_COMMENT.sub(" ", sql or "")
    text = _LINE_COMMENT.sub(" ", text)
    text = _SINGLE_QUOTED.sub("''", text)
    text = _DOUBLE_QUOTED.sub('""', text)
    return text


def _claims_authority(sql: str) -> bool:
    lowered = (sql or "").lower()
    return any(claim in lowered for claim in AUTHORITY_CLAIMS)


def lint(statements: Mapping[str, str]) -> Sequence[Finding]:
    """Lint every statement for the two omissions."""
    findings = []

    for label in sorted(statements):
        original = statements[label] or ""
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
            if "(" not in match.group("tail"):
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
    """Raise when any statement carries either omission."""
    findings = lint(statements)
    if findings:
        lines = "\n".join(
            "  [%s/%s] %s: %s" % (f.severity, f.kind, f.label, f.detail) for f in findings
        )
        raise ValueError("%d statement defect(s):\n%s" % (len(findings), lines))
