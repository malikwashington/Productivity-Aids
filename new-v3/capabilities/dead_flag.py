"""Find configuration keys that are written by somebody and read by nobody.

Capability
    Separate the places a configuration key is *written* from the places it is
    *read*, exclude the key's own tests from the read side, and report the keys
    that are set and never consulted -- and the keys that are read and never set.

Design problem
    A flag or setting is added, read somewhere, and later the read is removed
    while the writes stay.  Deployments keep setting it, documentation keeps
    describing it, and operators keep tuning it, and it has no effect at all.
    The cost is not the dead key: it is that somebody will change it in a crisis
    and conclude from the absence of any change in behaviour that the problem is
    elsewhere.

    A lint that counts "references" cannot see this, for two reasons that
    reinforce each other:

      * it does not distinguish a write from a read.  A key written in three
        deployment files and read nowhere has three references and looks alive.
      * it includes the key's own tests.  A flag whose only reader is the test
        that was written beside it reads as live forever, and that is the exact
        shape a removed feature leaves behind.

    So the two sides have to be collected separately, and the test tree has to be
    excluded from the read side -- not from the scan, because a flag read *only*
    by tests is the finding.

Shape
    Site(path, key, kind)  -- kind is WRITE or READ
    audit(sites, *, test_path_markers=("test",)) -> Report

    A Report carries write-only keys, read-only keys, and the keys whose only
    non-test reader does not exist, each with the paths involved.

Deliberately not
    Does not scan source -- the caller supplies the sites, because what counts as
    a write differs per stack and burying a regex here makes the check wrong
    everywhere but one repository.  Does not delete anything.  Does not treat a
    read in a test as no read at all: it is recorded and reported as test-only,
    which is a different finding from dead.

Evidence
    Failure class 2 (a bound that does not bind) and class 1.  Observed where a
    flag's only remaining reference was the test written alongside it, and a
    reference-counting lint reported it as live.
"""

from __future__ import annotations

from typing import Iterable, Mapping, NamedTuple, Sequence, Tuple

WRITE = "write"
READ = "read"

WRITE_ONLY = "written-never-read"
READ_ONLY = "read-never-written"
TEST_ONLY_READER = "read-only-by-tests"


class Site(NamedTuple):
    path: str
    key: str
    kind: str


class Finding(NamedTuple):
    kind: str
    key: str
    write_paths: Tuple[str, ...]
    read_paths: Tuple[str, ...]
    detail: str


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    keys_examined: int

    @property
    def ok(self) -> bool:
        return not self.findings

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


def _is_test_path(path: str, markers: Sequence[str]) -> bool:
    lowered = path.lower()
    return any(marker.lower() in lowered for marker in markers)


def audit(
    sites: Iterable[Site],
    *,
    test_path_markers: Sequence[str] = ("test",),
) -> Report:
    """Partition the sites per key and report the keys with a dead side."""
    writes: Mapping[str, list] = {}
    reads: Mapping[str, list] = {}
    test_reads: Mapping[str, list] = {}

    for site in sites:
        if site.kind not in (WRITE, READ):
            raise ValueError(
                "site %r carries kind %r; expected %r or %r"
                % (site.path, site.kind, WRITE, READ)
            )
        if site.kind == WRITE:
            writes.setdefault(site.key, []).append(site.path)
        elif _is_test_path(site.path, test_path_markers):
            test_reads.setdefault(site.key, []).append(site.path)
        else:
            reads.setdefault(site.key, []).append(site.path)

    keys = sorted(set(writes) | set(reads) | set(test_reads))
    findings = []

    for key in keys:
        written = tuple(sorted(writes.get(key, ())))
        read = tuple(sorted(reads.get(key, ())))
        tested = tuple(sorted(test_reads.get(key, ())))

        if written and not read and not tested:
            findings.append(
                Finding(
                    WRITE_ONLY,
                    key,
                    written,
                    (),
                    "set in %d place(s) and read nowhere; somebody will change it in a "
                    "crisis and conclude the problem is elsewhere" % len(written),
                )
            )
            continue

        if written and not read and tested:
            findings.append(
                Finding(
                    TEST_ONLY_READER,
                    key,
                    written,
                    tested,
                    "its only reader is a test (%s); this is the shape a removed "
                    "feature leaves behind" % ", ".join(tested),
                )
            )
            continue

        if not written and (read or tested):
            findings.append(
                Finding(
                    READ_ONLY,
                    key,
                    (),
                    read + tested,
                    "read in %d place(s) and set nowhere, so it always takes its "
                    "fallback" % len(read + tested),
                )
            )

    return Report(tuple(findings), len(keys))


def assert_no_dead_flags(
    sites: Iterable[Site], *, test_path_markers: Sequence[str] = ("test",)
) -> Report:
    """Raise when any key is written without being read, or read without being set."""
    report = audit(sites, test_path_markers=test_path_markers)
    if report.findings:
        lines = "\n".join("  [%s] %s: %s" % (f.kind, f.key, f.detail) for f in report.findings)
        raise ValueError(
            "%d of %d key(s) have a dead side:\n%s"
            % (len(report.findings), report.keys_examined, lines)
        )
    return report
