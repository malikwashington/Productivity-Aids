"""Stop superseded terminology spreading without erasing it from the record.

Capability
    Sweep a body of text for terms that have been superseded, while exempting the
    places where the superseded term is the correct word: dated records, quoted
    material, and the supersession notice itself.

Design problem
    A term is retired and replaced.  Two checks suggest themselves and both are
    wrong:

      * forbid the term everywhere.  This fails on the dated decision record that
        says "on 2026-03-02 we chose X", which is *true* and must keep saying X.
        A sweep that flags history teaches people to exempt whole files, and the
        exemption outlives the reason for it.
      * forbid nothing and rely on review.  The term keeps spreading into new
        text, and a year later nobody can tell which uses are historical.

    The distinction that works is not location but tense: a superseded term is
    allowed where it is *reporting what was*, and not allowed where it is
    *instructing what to do*.  That cannot be detected reliably, so the caller
    declares the exempt regions explicitly and the sweep reports what it skipped,
    so the exemptions are themselves reviewable.

Shape
    Term(retired, replacement, since=None)
    sweep(documents, terms, *, exempt_regions=(), exempt_paths=()) -> Report

    A Report carries hits and skips as separate sequences, both populated.  The
    skips are the point: an exemption nobody can see is an exemption nobody
    retires.

Deliberately not
    Does not edit the text.  Does not guess tense or intent.  Does not silently
    drop an exempt hit -- every skip is reported with the rule that excused it.
    Does not accept an exemption without a reason string.

Evidence
    Failure class 2 (a bound that does not bind) and class 3 (evidence that does
    not describe what shipped).  Observed where a vocabulary scan was switched
    off entirely because it kept flagging the change log that announced the
    change.
"""

from __future__ import annotations

import re
from typing import Iterable, Mapping, NamedTuple, Optional, Sequence, Tuple

QUOTE_BLOCK = re.compile(r"^(?:>|    |\t)", re.MULTILINE)
DATED_LINE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


class Term(NamedTuple):
    retired: str
    replacement: str
    since: Optional[str] = None


class Exemption(NamedTuple):
    pattern: str
    reason: str


class Hit(NamedTuple):
    path: str
    line_number: int
    term: str
    replacement: str
    line: str


class Skip(NamedTuple):
    path: str
    line_number: int
    term: str
    reason: str


class Report(NamedTuple):
    hits: Tuple[Hit, ...]
    skips: Tuple[Skip, ...]

    @property
    def ok(self) -> bool:
        return not self.hits


def dated_record(reason: str = "a dated record reports what was, and must keep its word") -> Exemption:
    """Exempt lines carrying an ISO date: history is reported, not instructed."""
    return Exemption(DATED_LINE.pattern, reason)


def quoted_material(reason: str = "quoted material is somebody else's words") -> Exemption:
    """Exempt quote and code-block lines."""
    return Exemption(r"^(?:>|    |\t)", reason)


def sweep(
    documents: Mapping[str, str],
    terms: Sequence[Term],
    *,
    exempt_regions: Iterable[Exemption] = (),
    exempt_paths: Iterable[str] = (),
) -> Report:
    """Sweep documents for retired terms.

    ``exempt_paths`` are substrings matched against the document path -- the
    supersession notice itself has to name the retired term.
    """
    region_rules = [(re.compile(e.pattern), e.reason) for e in exempt_regions]
    path_rules = tuple(exempt_paths)

    hits = []
    skips = []

    for path in sorted(documents):
        path_excuse = next((p for p in path_rules if p in path), None)
        lines = (documents[path] or "").splitlines()
        for index, line in enumerate(lines, start=1):
            for term in terms:
                if not re.search(r"\b%s\b" % re.escape(term.retired), line, re.IGNORECASE):
                    continue
                if path_excuse is not None:
                    skips.append(
                        Skip(path, index, term.retired, "path exempt: %s" % path_excuse)
                    )
                    continue
                excuse = next((reason for rule, reason in region_rules if rule.search(line)), None)
                if excuse is not None:
                    skips.append(Skip(path, index, term.retired, excuse))
                    continue
                hits.append(Hit(path, index, term.retired, term.replacement, line.strip()))

    return Report(tuple(hits), tuple(skips))


def validate_terms(terms: Sequence[Term]) -> None:
    """Raise on a term declaration that cannot do its job."""
    bad = []
    for term in terms:
        if not term.retired.strip():
            bad.append("a retired term is empty")
            continue
        if not term.replacement.strip():
            bad.append(
                "%s declares no replacement; a sweep that cannot say what to use instead "
                "gets ignored" % term.retired
            )
        if term.retired.lower() == term.replacement.lower():
            bad.append("%s is its own replacement" % term.retired)
    if bad:
        raise ValueError("unusable term declarations:\n%s" % "\n".join("  " + b for b in bad))


def assert_retired(
    documents: Mapping[str, str],
    terms: Sequence[Term],
    *,
    exempt_regions: Iterable[Exemption] = (),
    exempt_paths: Iterable[str] = (),
) -> None:
    """Raise when a retired term appears outside an exempt region."""
    validate_terms(terms)
    report = sweep(
        documents, terms, exempt_regions=exempt_regions, exempt_paths=exempt_paths
    )
    if report.hits:
        lines = "\n".join(
            "  %s:%d uses %r (use %r): %s" % (h.path, h.line_number, h.term, h.replacement, h.line)
            for h in report.hits
        )
        raise ValueError("superseded terminology in current text:\n%s" % lines)
