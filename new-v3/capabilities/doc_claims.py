"""Resolve the paths and recompute the counts a hand-written document asserts.

Capability
    Pull the path-shaped references and the declared counts out of a document,
    resolve each path against a supplied tree, and recompute each count from the
    population the document names -- now, not when it was written.

Design problem
    A document states facts about the tree it lives in: "see scripts/build.sh",
    "there are 23 modules", "all four connectors are listed below".  Every one of
    those is a claim with a short shelf life, and nothing checks any of them,
    because the document is prose and prose is not tested.

    Both halves fail in their own way:

      * a path reference breaks silently.  A reader follows it, finds nothing,
        and concludes the document is stale rather than that the path moved --
        which means the next reader distrusts the whole document.
      * a count goes stale in the one direction nobody notices.  Counts are
        written when a section is created and never revisited, so a document
        saying "four" while the tree holds sixteen is the normal end state, and
        the number is what gets quoted onward.

    Recomputing a count requires the document to say what it is counting.  A bare
    number in prose cannot be checked, which is why the count claim is written as
    a marker that names its own population -- the marker is the contract, and a
    count without one is reported as unverifiable rather than assumed correct.

Shape
    paths_claimed(text) -> [PathClaim]
    counts_claimed(text) -> [CountClaim]
    check(text, *, exists, population) -> Report

    ``exists(path)`` answers whether a path is in the tree.  ``population(name)``
    returns the current count for a named population, or None if the name is not
    one it knows -- which becomes an UNVERIFIABLE finding, never a pass.

Deliberately not
    Does not read the filesystem -- both resolvers are injected, so this is
    testable without a tree and honest about what it does not know.  Does not
    edit the document.  Does not guess what a bare number is counting.  Does not
    treat an unknown population name as zero.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed
    where a specification carried a fourfold-stale count of its own corpus,
    listed two fewer components than existed, and referenced setup paths that no
    longer resolved.
"""

from __future__ import annotations

import re
from typing import Callable, NamedTuple, Optional, Sequence, Tuple

BROKEN_PATH = "broken-path"
STALE_COUNT = "stale-count"
UNVERIFIABLE_COUNT = "unverifiable-count"
MALFORMED_CLAIM = "malformed-claim"

# A count claim names its own population, so it can be recomputed:
#   <!-- count: modules -->23<!-- /count -->   or   {count:modules=23}
COUNT_MARKER = re.compile(
    r"<!--\s*count:\s*(?P<name>[A-Za-z0-9_.\-]+)\s*-->\s*(?P<value>-?\d+)"
    r"|\{count:(?P<name2>[A-Za-z0-9_.\-]+)=(?P<value2>-?\d+)\}"
)

# A path-shaped reference: inline code or a link target with a separator in it.
PATH_REFERENCE = re.compile(
    r"`(?P<code>[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+)`"
    r"|\]\((?P<link>[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)*\.[A-Za-z0-9]+)\)"
)


class PathClaim(NamedTuple):
    path: str
    line_number: int


class CountClaim(NamedTuple):
    population: str
    declared: int
    line_number: int


class Finding(NamedTuple):
    kind: str
    subject: str
    line_number: int
    detail: str


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    paths_checked: int
    counts_checked: int

    @property
    def ok(self) -> bool:
        return not self.findings

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


def paths_claimed(text: str) -> Sequence[PathClaim]:
    """Every path-shaped reference the document makes, with its line."""
    claims = []
    for index, line in enumerate((text or "").splitlines(), start=1):
        for match in PATH_REFERENCE.finditer(line):
            path = match.group("code") or match.group("link")
            if path:
                claims.append(PathClaim(path, index))
    return tuple(claims)


def counts_claimed(text: str) -> Sequence[CountClaim]:
    """Every count claim that names its own population."""
    claims = []
    for index, line in enumerate((text or "").splitlines(), start=1):
        for match in COUNT_MARKER.finditer(line):
            name = match.group("name") or match.group("name2")
            value = match.group("value") or match.group("value2")
            claims.append(CountClaim(name, int(value), index))
    return tuple(claims)


def check(
    text: str,
    *,
    exists: Callable[[str], bool],
    population: Callable[[str], Optional[int]],
) -> Report:
    """Resolve every path claim and recompute every count claim.

    ``population(name)`` returning None means "I do not know that population",
    which is reported as unverifiable.  Returning 0 means the population is
    genuinely empty, which is a different thing and is checked normally.
    """
    findings = []

    path_claims = paths_claimed(text)
    for claim in path_claims:
        if not exists(claim.path):
            findings.append(
                Finding(
                    BROKEN_PATH,
                    claim.path,
                    claim.line_number,
                    "the document references this path and it does not resolve; a "
                    "reader who follows it distrusts the whole document",
                )
            )

    count_claims = counts_claimed(text)
    for claim in count_claims:
        if claim.declared < 0:
            findings.append(
                Finding(
                    MALFORMED_CLAIM,
                    claim.population,
                    claim.line_number,
                    "declares a negative count (%d)" % claim.declared,
                )
            )
            continue
        actual = population(claim.population)
        if actual is None:
            findings.append(
                Finding(
                    UNVERIFIABLE_COUNT,
                    claim.population,
                    claim.line_number,
                    "the claim names population %r, which cannot be recomputed here; "
                    "an unverifiable count is not a correct one" % claim.population,
                )
            )
            continue
        if actual != claim.declared:
            findings.append(
                Finding(
                    STALE_COUNT,
                    claim.population,
                    claim.line_number,
                    "the document says %d and the population holds %d"
                    % (claim.declared, actual),
                )
            )

    return Report(tuple(findings), len(path_claims), len(count_claims))


def assert_claims_hold(
    text: str,
    *,
    exists: Callable[[str], bool],
    population: Callable[[str], Optional[int]],
) -> Report:
    """Raise when a document's own paths or counts do not hold."""
    report = check(text, exists=exists, population=population)
    if report.findings:
        lines = "\n".join(
            "  line %d [%s] %s: %s" % (f.line_number, f.kind, f.subject, f.detail)
            for f in report.findings
        )
        raise ValueError(
            "%d claim(s) do not hold (%d path(s), %d count(s) checked):\n%s"
            % (len(report.findings), report.paths_checked, report.counts_checked, lines)
        )
    return report
