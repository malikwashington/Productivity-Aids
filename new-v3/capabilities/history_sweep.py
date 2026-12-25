"""Sweep history rather than the working tree, and prove the sweep completed.

Capability
    Adjudicate a scan over historical revisions: require the declared revision
    range to have been covered, treat any revision that could not be read as a
    hard failure rather than a gap, and report findings as path and kind only.

Design problem
    A secret removed from the working tree is still in the history, and a scanner
    pointed at the working tree reports clean -- correctly, and uselessly.  The
    credential is in every clone.

    Scanning history introduces a failure the working-tree scan does not have, and
    it is worse: the scan is long, it touches thousands of objects, and *any* one
    of them failing to read produces an incomplete scan that reports zero
    findings.  Zero findings from a scan that covered 40% of history is
    indistinguishable in its output from zero findings over all of it, and it is
    the output everybody quotes.

    Two things therefore have to be in the verdict rather than in a log:

      * which revisions were attempted and which were covered.  A coverage number
        over the revisions the scan *managed* to read is the circular measure
        this exists to prevent, so the denominator is the declared range.
      * every unreadable object, by identity.  An unreadable blob is a hole, and a
        hole is a finding about the scan, not an absence of findings about the
        content.

    The output also has to be printable.  A finding that reproduces the secret
    cannot be pasted into a ticket, mailed to an owner, or kept in a report -- so
    it carries the path and the kind and never the value.

Shape
    Finding(revision, path, kind)
    adjudicate(findings, *, declared_revisions, scanned_revisions,
               unreadable=()) -> Verdict

    Verdicts: CLEAN, FOUND, INCOMPLETE.  INCOMPLETE outranks CLEAN always, and is
    reported even when findings exist, because the two answer different questions.

Deliberately not
    Does not scan, read a repository, or run a subprocess.  Never reproduces a
    matched value -- there is no field for it.  Does not estimate coverage from
    what it managed to read.  Does not rewrite history or propose a rewrite;
    that decision has consequences for every clone and belongs with a person.

Evidence
    Failure class 4 (identity in artifacts that outlive their access controls)
    and class 3.  Observed where one unreadable object returned a false all-clear
    over an entire repository's history.
"""

from __future__ import annotations

from typing import Iterable, NamedTuple, Sequence, Tuple

CLEAN = "clean"
FOUND = "found"
INCOMPLETE = "incomplete"


class Finding(NamedTuple):
    revision: str
    path: str
    kind: str  # what sort of secret shape matched -- never the value


class Unreadable(NamedTuple):
    revision: str
    object_id: str
    error: str


class Verdict(NamedTuple):
    status: str
    findings: Tuple[Finding, ...]
    unreadable: Tuple[Unreadable, ...]
    declared: int
    covered: int
    reason: str

    @property
    def ok(self) -> bool:
        return self.status == CLEAN

    @property
    def coverage(self) -> float:
        """Covered over *declared* revisions, never over what the scan managed."""
        if self.declared <= 0:
            return 0.0
        return self.covered / self.declared

    def describe(self) -> str:
        return "%s: %d of %d revision(s) covered (%.1f%%), %d finding(s), %d unreadable. %s" % (
            self.status,
            self.covered,
            self.declared,
            self.coverage * 100,
            len(self.findings),
            len(self.unreadable),
            self.reason,
        )


def adjudicate(
    findings: Iterable[Finding],
    *,
    declared_revisions: Sequence[str],
    scanned_revisions: Iterable[str],
    unreadable: Iterable[Unreadable] = (),
) -> Verdict:
    """Decide the verdict for one history sweep.

    ``declared_revisions`` is the range the sweep was asked to cover and is the
    denominator.  A revision in ``scanned_revisions`` that was never declared is
    an error: a sweep that covered something outside its own range was not
    scoped, and its coverage figure means nothing.
    """
    if not declared_revisions:
        raise ValueError(
            "no revision range was declared; a history sweep with no stated scope "
            "cannot report coverage"
        )

    declared = tuple(declared_revisions)
    declared_set = frozenset(declared)
    scanned = frozenset(scanned_revisions)

    outside = sorted(scanned - declared_set)
    if outside:
        raise ValueError(
            "revisions outside the declared range were scanned (%s); the sweep was "
            "not scoped, so its coverage figure means nothing" % ", ".join(outside)
        )

    collected = tuple(findings)
    holes = tuple(unreadable)
    covered = len(scanned & declared_set)
    missing = sorted(declared_set - scanned)

    if holes or missing:
        parts = []
        if missing:
            parts.append(
                "%d declared revision(s) were never scanned (%s)"
                % (len(missing), ", ".join(missing[:5]) + ("..." if len(missing) > 5 else ""))
            )
        if holes:
            parts.append(
                "%d object(s) could not be read; each is a hole, and a hole is a "
                "finding about the scan rather than an absence of findings about the "
                "content" % len(holes)
            )
        return Verdict(
            INCOMPLETE,
            collected,
            holes,
            len(declared),
            covered,
            "; ".join(parts),
        )

    if collected:
        kinds = sorted({finding.kind for finding in collected})
        return Verdict(
            FOUND,
            collected,
            holes,
            len(declared),
            covered,
            "%d finding(s) of kind(s) %s across the full declared range"
            % (len(collected), ", ".join(kinds)),
        )

    return Verdict(
        CLEAN,
        (),
        (),
        len(declared),
        covered,
        "every declared revision was scanned and nothing matched",
    )


def report_lines(verdict: Verdict) -> Tuple[str, ...]:
    """Printable lines: path and kind only, safe to paste into a ticket."""
    lines = []
    for finding in verdict.findings:
        lines.append("%s: %s (%s)" % (finding.revision, finding.path, finding.kind))
    for hole in verdict.unreadable:
        lines.append("%s: object %s unreadable (%s)" % (hole.revision, hole.object_id, hole.error))
    return tuple(lines)


def require_clean(verdict: Verdict) -> Verdict:
    """Raise unless the sweep covered its whole range and found nothing."""
    if not verdict.ok:
        body = "\n".join("  " + line for line in report_lines(verdict))
        raise ValueError("%s%s" % (verdict.describe(), "\n" + body if body else ""))
    return verdict
