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
    require_set(record, observed) -> Report        (raises Unsatisfied unless the set verifies)

    ``observed`` is what the consumer actually has, as the same Member shape, each name once.
    A Report separates missing, extra, altered, empty and colliding members, and says whether the
    record itself still hashes to its own ``set_digest``.  Its verdict: any missing, extra, altered,
    colliding or tampered finding is FAIL, an empty member is INCONCLUSIVE, a set with every member
    intact is PASS.

Deliberately not
    Does not hash archives -- member digests are computed by whatever already
    attests each archive, and recomputing them here would mean reading the
    archives, which is a different capability.  The one digest it does compute
    is the set digest over the record's own fields.  Does not open or unpack an archive.  Does
    not accept a set with no members, and does not treat an empty member as a
    pass.  Does no I/O.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed
    where every archive in a release verified and one of them had never been
    uploaded.
"""

from __future__ import annotations

from typing import Mapping, NamedTuple, Sequence, Tuple

from ground_rules.canonical import bytes_digest
from ground_rules.errors import DuplicateName, EmptyInput, InputError, Unsatisfied
from ground_rules.require import require_count, require_nonempty, require_sequence_not_str, require_unique_names
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS, from_counts, worst

__all__ = ["MISSING", "EXTRA", "ALTERED", "EMPTY", "COLLIDING", "TAMPERED", "VERDICT_OF", "Member",
           "SetRecord", "Defect", "Report", "build", "verify", "require_set"]

MISSING = "missing"
EXTRA = "extra"
ALTERED = "altered"
EMPTY = "empty"
COLLIDING = "colliding-source-path"
#: The record's own set_digest does not match its fields: it was edited after it was built.
TAMPERED = "tampered-record"

VERDICT_OF = {MISSING: FAIL, EXTRA: FAIL, ALTERED: FAIL, COLLIDING: FAIL, TAMPERED: FAIL, EMPTY: INCONCLUSIVE}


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
    def verdict(self) -> str:
        """FAIL on any failing defect, INCONCLUSIVE on an empty member or when nothing verified, else PASS."""
        found = worst(VERDICT_OF[d.kind] for d in self.defects)
        if self.defects:
            return found
        return from_counts(checked=self.verified, failed=0)

    @property
    def ok(self) -> bool:
        return self.verdict == PASS

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)


def _set_digest(set_id: str, built_from: str, members: Sequence[Member]) -> str:
    """A digest over the whole set, stable under member ordering. Bare hex, as stored in a record."""
    body = "\n".join(
        sorted(
            "%s\t%s\t%d\t%s" % (m.name, m.digest, m.entries, m.source_path)
            for m in members
        )
    )
    return bytes_digest(("%s\n%s\n%s" % (set_id, built_from, body)).encode("utf-8")).split(":", 1)[1]


def _members(items: object, *, what: str) -> Tuple[Member, ...]:
    """The items as Members with usable fields; anything else is InputError."""
    found = require_sequence_not_str(items, what=what)
    for item in found:
        if not isinstance(item, Member):
            raise InputError("%s must hold Member values, not %s" % (what, type(item).__name__))
        for field in ("name", "digest", "source_path"):
            if not isinstance(getattr(item, field), str):
                raise InputError("%s: member %r has a %s that is not a string" % (what, item.name, field))
        require_count(item.entries, what="entries of member %r" % (item.name,))
    return found


def _no_shared_source(members: Sequence[Member], what: str) -> None:
    """DuplicateName when two members claim one source path."""
    owners = {}
    for member in members:
        owners.setdefault(member.source_path, []).append(member.name)
    shared = {path: names for path, names in owners.items() if len(names) > 1}
    if shared:
        path, names = next(iter(shared.items()))
        raise DuplicateName(
            "%s: members %s both claim source path %r; one silently wins wherever the set is unpacked"
            % (what, " and ".join(repr(n) for n in names), path),
            names=list(shared),
        )


def build(
    members: Sequence[Member], *, set_id: str, built_from: str
) -> SetRecord:
    """Build the set record.

    Refuses an empty set and a duplicated name or source path: a set record whose
    own members collide cannot tell a consumer what they should have.
    """
    if not isinstance(set_id, str) or not set_id:
        raise InputError("a set record must carry a set id")
    if not isinstance(built_from, str) or not built_from:
        raise InputError(
            "a set record must say what it was built from; a set with no stated "
            "origin cannot be matched to the tree that produced it"
        )
    found = require_sequence_not_str(members, what="members")
    if not found:
        raise EmptyInput(
            "a set with no members is not a published set; refusing to attest an "
            "empty collection as a successful one"
        )
    found = _members(found, what="members")
    for member in found:
        if not member.name:
            raise InputError("every member must carry a name")
    require_unique_names(found, what="member names", name_of=lambda m: m.name)
    _no_shared_source(found, "members")

    ordered = tuple(sorted(found, key=lambda m: m.name))
    return SetRecord(
        set_id=set_id,
        built_from=built_from,
        members=ordered,
        set_digest=_set_digest(set_id, built_from, ordered),
    )


def verify(record: SetRecord, observed: Sequence[Member]) -> Report:
    """Compare what a consumer has against what the set record says they should.

    The record is checked first: its ``set_digest`` is recomputed from its own fields, so a record
    edited after it was built is a TAMPERED defect rather than a trusted description.  ``observed``
    is read by name, and a name that repeats is refused (DuplicateName): keyed into a dict, the last
    copy would win and a bad member could hide behind a good one of the same name.

    A member whose digest, entry count or source path differs is ALTERED.  An empty member is its
    own defect even when its digest matches: a correctly attested empty archive is the one failure a
    digest cannot distinguish from success.  Observed members that share a source path are reported
    COLLIDING, because one of them silently wins wherever the set is unpacked.
    """
    if not isinstance(record, SetRecord):
        raise InputError("record must be a SetRecord, not %s" % type(record).__name__)
    recorded = _members(require_nonempty(record.members, what="the record's members"), what="the record's members")
    seen = _members(observed, what="observed members")
    require_unique_names(seen, what="observed member names", name_of=lambda m: m.name)

    expected: Mapping[str, Member] = {m.name: m for m in recorded}
    present: Mapping[str, Member] = {m.name: m for m in seen}

    defects = []
    verified = 0

    if record.set_digest != _set_digest(record.set_id, record.built_from, recorded):
        defects.append(
            Defect(
                TAMPERED,
                record.set_id,
                "the record's set digest %s does not match its own fields; it was edited after it was built"
                % (record.set_digest,),
            )
        )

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
        if want.source_path != got.source_path:
            defects.append(
                Defect(
                    ALTERED,
                    name,
                    "the digest matches but the source path does not: %r expected, "
                    "%r observed" % (want.source_path, got.source_path),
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

    owners = {}
    for member in seen:
        owners.setdefault(member.source_path, []).append(member.name)
    for path in sorted(owners):
        names = sorted(owners[path])
        if len(names) > 1:
            for name in names:
                defects.append(
                    Defect(
                        COLLIDING,
                        name,
                        "shares source path %r with %s; one silently wins wherever the set is unpacked"
                        % (path, ", ".join(repr(other) for other in names if other != name)),
                    )
                )

    return Report(tuple(defects), verified)


def require_set(record: SetRecord, observed: Sequence[Member]) -> Report:
    """Raise Unsatisfied unless every member of the set is present, intact and non-empty."""
    report = verify(record, observed)
    if report.verdict != PASS:
        lines = "\n".join("  [%s] %s: %s" % (d.kind, d.name, d.detail) for d in report.defects)
        raise Unsatisfied(
            "set %s does not verify (%d of %d member(s) intact):\n%s"
            % (record.set_id, report.verified, len(record.members), lines),
            verdict=report.verdict,
            result=report,
        )
    return report
