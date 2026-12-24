"""Roll N attested archives up into one record of the set that was published.

Capability
    Build and verify a set-level record listing each member archive's digest,
    entry count and source path, so a consumer can prove which collection they
    received rather than checking one archive at a time.

Design problem
    Each archive in a release is individually attested: it carries a checksum, an
    inventory, a provenance record.  Every one of them verifies.  And none of
    that answers the question a consumer actually has, which is whether they have
    *the set*.

    Three failures live only at the set level:

      * a member is missing.  Every archive present verifies perfectly, so
        per-archive verification is green on a half-published release.
      * a member is extra -- left over from a previous publish, or from another
        set entirely.  It verifies too, because it is a valid archive.
      * two members claim the same source path.  One of them silently wins
        wherever the set is unpacked, and which one depends on ordering.

    A set record also has to carry the entry counts, not just the digests.  A
    digest proves the bytes; the count is what a consumer can check against the
    thing they unpacked, and a count of zero -- a correctly-attested empty
    archive -- is the failure that digests alone cannot distinguish from success.

Shape
    Member(name, digest, entries, source_path)
    build(members, *, set_id, built_from) -> SetRecord
    verify(record, observed) -> Report

    ``observed`` is what the consumer actually has, as the same Member shape.
    A Report separates missing, extra, altered and empty members.

Deliberately not
    Does not hash anything -- digests are computed by whatever already attests
    each archive, and recomputing them here would mean reading the archives,
    which is a different capability.  Does not open or unpack an archive.  Does
    not accept a set with no members, and does not treat an empty member as a
    pass.  Does no I/O.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed
    where every archive in a release verified and one of them had never been
    uploaded.
"""

from __future__ import annotations

import hashlib
from typing import Mapping, NamedTuple, Sequence, Tuple

MISSING = "missing"
EXTRA = "extra"
ALTERED = "altered"
EMPTY = "empty"
COLLIDING = "colliding-source-path"


class Member(NamedTuple):
    name: str
    digest: str
    entries: int
    source_path: str


class SetRecord(NamedTuple):
    set_id: str
    built_from: str
    members: Tuple[Member, ...]
    set_digest: str

    @property
    def total_entries(self) -> int:
        return sum(member.entries for member in self.members)


class Defect(NamedTuple):
    kind: str
    name: str
    detail: str


class Report(NamedTuple):
    defects: Tuple[Defect, ...]
    verified: int

    @property
    def ok(self) -> bool:
        return not self.defects

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)


def _set_digest(set_id: str, built_from: str, members: Sequence[Member]) -> str:
    """A digest over the whole set, stable under member ordering."""
    body = "\n".join(
        sorted(
            "%s\t%s\t%d\t%s" % (m.name, m.digest, m.entries, m.source_path)
            for m in members
        )
    )
    return hashlib.sha256(
        ("%s\n%s\n%s" % (set_id, built_from, body)).encode("utf-8")
    ).hexdigest()


def build(
    members: Sequence[Member], *, set_id: str, built_from: str
) -> SetRecord:
    """Build the set record.

    Refuses an empty set and a duplicated name or source path: a set record whose
    own members collide cannot tell a consumer what they should have.
    """
    if not set_id:
        raise ValueError("a set record must carry a set id")
    if not built_from:
        raise ValueError(
            "a set record must say what it was built from; a set with no stated "
            "origin cannot be matched to the tree that produced it"
        )
    if not members:
        raise ValueError(
            "a set with no members is not a published set; refusing to attest an "
            "empty collection as a successful one"
        )

    seen_names = set()
    seen_paths = {}
    for member in members:
        if not member.name:
            raise ValueError("every member must carry a name")
        if member.name in seen_names:
            raise ValueError("member name %r appears more than once" % member.name)
        seen_names.add(member.name)
        if member.entries < 0:
            raise ValueError("member %r reports a negative entry count" % member.name)
        if member.source_path in seen_paths:
            raise ValueError(
                "members %r and %r both claim source path %r; one silently wins "
                "wherever the set is unpacked"
                % (seen_paths[member.source_path], member.name, member.source_path)
            )
        seen_paths[member.source_path] = member.name

    ordered = tuple(sorted(members, key=lambda m: m.name))
    return SetRecord(
        set_id=set_id,
        built_from=built_from,
        members=ordered,
        set_digest=_set_digest(set_id, built_from, ordered),
    )


def verify(record: SetRecord, observed: Sequence[Member]) -> Report:
    """Compare what a consumer has against what the set record says they should.

    An empty member is its own defect even when its digest matches: a correctly
    attested empty archive is the one failure a digest cannot distinguish from
    success.
    """
    expected: Mapping[str, Member] = {m.name: m for m in record.members}
    present: Mapping[str, Member] = {m.name: m for m in observed}

    defects = []
    verified = 0

    for name in sorted(expected):
        if name not in present:
            defects.append(
                Defect(
                    MISSING,
                    name,
                    "the set record lists this member and it is not present; every "
                    "archive that is present still verifies on its own",
                )
            )
            continue

        want, got = expected[name], present[name]
        if want.digest != got.digest:
            defects.append(
                Defect(
                    ALTERED,
                    name,
                    "digest %s was expected, %s was observed" % (want.digest, got.digest),
                )
            )
            continue
        if want.entries != got.entries:
            defects.append(
                Defect(
                    ALTERED,
                    name,
                    "the digest matches but the entry count does not: %d expected, "
                    "%d observed" % (want.entries, got.entries),
                )
            )
            continue
        if got.entries == 0:
            defects.append(
                Defect(
                    EMPTY,
                    name,
                    "the member verifies and carries no entries; a correctly attested "
                    "empty archive is not a published one",
                )
            )
            continue
        verified += 1

    for name in sorted(present):
        if name not in expected:
            defects.append(
                Defect(
                    EXTRA,
                    name,
                    "present and not in the set record; it may be left over from a "
                    "previous publish, and it verifies on its own",
                )
            )

    return Report(tuple(defects), verified)


def require_set(record: SetRecord, observed: Sequence[Member]) -> Report:
    """Raise unless every member of the set is present, intact and non-empty."""
    report = verify(record, observed)
    if report.defects:
        lines = "\n".join("  [%s] %s: %s" % (d.kind, d.name, d.detail) for d in report.defects)
        raise ValueError(
            "set %s does not verify (%d of %d member(s) intact):\n%s"
            % (record.set_id, report.verified, len(record.members), lines)
        )
    return report
