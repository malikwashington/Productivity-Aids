"""Every committed fixture says where it came from, and a sensitive-shaped one must.

Capability
    Require a provenance declaration for each committed fixture -- origin,
    whether it is synthetic, and who vouched for it -- and fail when a fixture
    whose shape suggests real data carries none.

Design problem
    A fixture is committed because a test needed data, and nothing records where
    the data came from.  Later nobody can answer the only question that matters:
    is this real?

    The question has consequences in both directions:

      * if it is real and nobody knew, a data extract is in the repository, in
        the history, and in every clone -- and it was reviewed as a test fixture
        rather than as a disclosure.
      * if it is synthetic and nobody knows, it gets treated as real evidence.  A
            fixture that was invented to exercise a branch becomes the example
        everybody cites for how the system behaves.

    The check cannot be "every fixture needs a declaration" alone, because that
    produces a hundred declarations of ``synthetic`` and stops being read.  The
    useful rule is shape-sensitive: a fixture whose content looks like real data
    -- names, addresses, identifiers in a known format -- must carry a declaration
    naming a person, and the rest may carry a short one.

Shape
    Provenance(origin, synthetic, vouched_by, note)
    audit(fixtures, *, declarations, sensitive_markers=...) -> Report

    ``fixtures`` maps a path to content; ``declarations`` maps a path to its
    Provenance.

Deliberately not
    Does not read the filesystem.  Does not classify content as personal data --
    it detects *shapes* that warrant a human declaration, which is a different
    and weaker claim, and it says so.  Does not generate a declaration.  Does not
    quote matched content in a finding.

Evidence
    Failure class 4 (identity in artifacts that outlive their access controls)
    and class 5.  Observed where fixtures of unknown origin were cited as
    evidence of real behaviour.
"""

from __future__ import annotations

import re
from typing import Mapping, NamedTuple, Sequence, Tuple

NO_DECLARATION = "no-declaration"
SENSITIVE_WITHOUT_VOUCHER = "sensitive-without-voucher"
INCOMPLETE_DECLARATION = "incomplete-declaration"
DECLARATION_WITHOUT_FIXTURE = "declaration-without-fixture"

# Shapes that warrant a human declaration.  Detecting a shape is not a claim that
# the content IS personal data -- it is a claim that somebody should say.
SENSITIVE_SHAPES: Tuple[Tuple[str, str], ...] = (
    ("email-shaped", r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    ("phone-shaped", r"(?<!\d)(?:\+?\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)"),
    ("long-identifier", r"(?<!\d)\d{9,}(?!\d)"),
    ("postal-shaped", r"\b\d{1,5}\s+[A-Z][a-z]+\s+(?:Street|Road|Avenue|Lane|Drive)\b"),
    ("name-field", r"\b(?:first_name|last_name|full_name|surname|given_name)\b"),
    ("birthdate-field", r"\b(?:date_of_birth|dob|birth_date)\b"),
)


class Provenance(NamedTuple):
    origin: str  # where it came from, in words
    synthetic: bool
    vouched_by: str = ""  # a person, required for sensitive-shaped fixtures
    note: str = ""


class Finding(NamedTuple):
    kind: str
    path: str
    shape: str
    detail: str


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    fixtures: int
    declared: int

    @property
    def ok(self) -> bool:
        return not self.findings

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


def sensitive_shapes(
    text: str, *, shapes: Sequence[Tuple[str, str]] = SENSITIVE_SHAPES
) -> Tuple[str, ...]:
    """Names of the shapes present.  No matched content is returned."""
    found = []
    for name, pattern in shapes:
        if re.search(pattern, text or ""):
            found.append(name)
    return tuple(found)


def audit(
    fixtures: Mapping[str, str],
    *,
    declarations: Mapping[str, Provenance],
    shapes: Sequence[Tuple[str, str]] = SENSITIVE_SHAPES,
) -> Report:
    """Check every fixture for a provenance declaration appropriate to its shape."""
    findings = []
    declared = 0

    for path in sorted(fixtures):
        present = sensitive_shapes(fixtures[path], shapes=shapes)
        provenance = declarations.get(path)

        if provenance is None:
            if present:
                findings.append(
                    Finding(
                        SENSITIVE_WITHOUT_VOUCHER,
                        path,
                        ", ".join(present),
                        "the content carries %s and no provenance declaration; a shape "
                        "is not proof the data is real, which is exactly why somebody "
                        "has to say" % ", ".join(present),
                    )
                )
            else:
                findings.append(
                    Finding(
                        NO_DECLARATION,
                        path,
                        "",
                        "no provenance declaration; a fixture of unknown origin gets "
                        "cited as evidence of real behaviour",
                    )
                )
            continue

        declared += 1

        if not provenance.origin.strip():
            findings.append(
                Finding(
                    INCOMPLETE_DECLARATION,
                    path,
                    "",
                    "the declaration names no origin",
                )
            )

        if present and not provenance.vouched_by.strip():
            findings.append(
                Finding(
                    SENSITIVE_WITHOUT_VOUCHER,
                    path,
                    ", ".join(present),
                    "the content carries %s and the declaration names nobody who "
                    "vouched for it" % ", ".join(present),
                )
            )

    for path in sorted(set(declarations) - set(fixtures)):
        findings.append(
            Finding(
                DECLARATION_WITHOUT_FIXTURE,
                path,
                "",
                "a provenance declaration for a fixture that is not present",
            )
        )

    return Report(tuple(findings), len(fixtures), declared)


def assert_declared(
    fixtures: Mapping[str, str],
    *,
    declarations: Mapping[str, Provenance],
    shapes: Sequence[Tuple[str, str]] = SENSITIVE_SHAPES,
) -> Report:
    """Raise when a fixture's origin is undeclared or insufficiently vouched for."""
    report = audit(fixtures, declarations=declarations, shapes=shapes)
    if report.findings:
        lines = "\n".join("  [%s] %s: %s" % (f.kind, f.path, f.detail) for f in report.findings)
        raise ValueError(
            "%d of %d fixture(s) lack adequate provenance:\n%s"
            % (len(report.findings), report.fixtures, lines)
        )
    return report
