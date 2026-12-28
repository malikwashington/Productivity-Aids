"""Check a register of exceptions against reality in both directions, with cardinality.

Capability
    Compare a register of documented exceptions -- forks of a frozen module,
    waivers, pinned versions, known workarounds -- against the things it claims
    to describe, reporting entries that name nothing and things that no entry
    names, and requiring exactly one entry per thing.

Design problem
    Any register of exceptions decays in two directions at once, and each
    direction hides the other:

      * an entry naming something that no longer exists.  The fork was removed,
        the waiver's subject was fixed, the pin was dropped.  The entry stays,
        and anybody reading the register believes the exception is still in
        force -- so nobody re-examines the thing, because the register says it is
        already understood.
      * a thing existing that no entry names.  A new fork, an undocumented
        waiver.  Reading the register finds nothing wrong, because the register
        is complete with respect to itself.

    One-directional checking is the normal state and it reliably produces a
    register that is internally perfect and describes a different world.

    Cardinality is the part that is usually missing even from a both-directions
    check.  Two entries describing one fork is not a duplicate-id problem -- the
    ids are different, the records are different, and they can give contradictory
    reasons for the same exception.  So the requirement is exactly one, not at
    least one.

Shape
    Entry(id, subject, status, fields)
    check(entries, subjects, *, required_fields=(), live_statuses=...) -> Report
    assert_register(...) -> Report         -- raises Unsatisfied on any defect

    ``subjects`` is the set of things that actually exist, supplied by the
    caller.  A Report separates dangling entries, unregistered subjects,
    over-cited subjects and entries missing a required field.

Deliberately not
    Does not read a tree, parse a register file, or compare signatures.  Does not
    write or repair.  Does not treat a retired entry as describing a live
    exception -- a retired entry whose subject still exists is its own finding,
    because the exception is in force and the register says it is not.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed
    where a register of forks was internally consistent while naming two forks
    that had been deleted and missing one that had been added.
"""

from __future__ import annotations

from typing import Iterable, Mapping, NamedTuple, Sequence, Tuple

from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_names, require_sequence_not_str, require_unique_names
from ground_rules.verdict import FAIL, PASS, from_counts

__all__ = ["DANGLING_ENTRY", "UNREGISTERED_SUBJECT", "OVER_CITED_SUBJECT", "MISSING_FIELD",
           "RETIRED_BUT_PRESENT", "VERDICT_OF", "Entry", "Defect", "Report", "check", "assert_register"]

DANGLING_ENTRY = "dangling-entry"
UNREGISTERED_SUBJECT = "unregistered-subject"
OVER_CITED_SUBJECT = "over-cited-subject"
MISSING_FIELD = "missing-field"
RETIRED_BUT_PRESENT = "retired-but-present"

# Every kind is a disagreement between the register and what exists.
VERDICT_OF = {DANGLING_ENTRY: FAIL, UNREGISTERED_SUBJECT: FAIL, OVER_CITED_SUBJECT: FAIL,
              MISSING_FIELD: FAIL, RETIRED_BUT_PRESENT: FAIL}

ACTIVE = "active"
RETIRED = "retired"

DEFAULT_LIVE_STATUSES: Tuple[str, ...] = (ACTIVE,)


class Entry(NamedTuple):
    id: str
    subject: str
    status: str = ACTIVE
    fields: Mapping[str, str] = {}


class Defect(NamedTuple):
    kind: str
    subject: str
    entry_ids: Tuple[str, ...]
    detail: str


class Report(NamedTuple):
    defects: Tuple[Defect, ...]
    matched: int

    @property
    def verdict(self) -> str:
        """FAIL on any defect; INCONCLUSIVE when nothing was matched or found wrong (an empty register
        of nothing); else PASS."""
        return from_counts(checked=self.matched + len(self.defects), failed=len(self.defects))

    @property
    def ok(self) -> bool:
        return self.verdict == PASS

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)


def check(
    entries: Sequence[Entry],
    subjects: Iterable[str],
    *,
    required_fields: Sequence[str] = (),
    live_statuses: Sequence[str] = DEFAULT_LIVE_STATUSES,
) -> Report:
    """Compare the register against the subjects that exist.

    ``live_statuses`` names the statuses that assert the exception is in force.
    An entry outside them whose subject still exists is reported, because the
    exception exists and the register denies it.
    """
    present = set(require_sequence_not_str(subjects, what="subjects"))
    live = frozenset(require_names(live_statuses, what="live_statuses"))
    required_fields = require_names(required_fields, what="required_fields", allow_empty=True)
    entries = require_sequence_not_str(entries, what="entries")
    for entry in entries:
        if not isinstance(entry, Entry):
            raise InputError("entries must hold Entry rows, not %s" % type(entry).__name__)
        if not entry.id:
            raise InputError("every register entry needs an id")
    require_unique_names(entries, what="entry ids", name_of=lambda entry: entry.id)

    by_subject = {}
    defects = []

    for entry in entries:
        by_subject.setdefault(entry.subject, []).append(entry)

        for field in required_fields:
            if not (entry.fields or {}).get(field):
                defects.append(
                    Defect(
                        MISSING_FIELD,
                        entry.subject,
                        (entry.id,),
                        "the entry carries no %r; an exception with no %s cannot be "
                        "re-examined later" % (field, field),
                    )
                )

    matched = 0

    for subject in sorted(by_subject):
        cited = by_subject[subject]
        ids = tuple(entry.id for entry in cited)

        if subject not in present:
            defects.append(
                Defect(
                    DANGLING_ENTRY,
                    subject,
                    ids,
                    "the register describes this and it does not exist; readers believe "
                    "the exception is still in force and stop re-examining it",
                )
            )
            continue

        if len(cited) > 1:
            defects.append(
                Defect(
                    OVER_CITED_SUBJECT,
                    subject,
                    ids,
                    "%d entries describe the same thing and can give contradictory "
                    "reasons for one exception" % len(cited),
                )
            )
            continue

        entry = cited[0]
        if entry.status not in live:
            defects.append(
                Defect(
                    RETIRED_BUT_PRESENT,
                    subject,
                    ids,
                    "the entry is %r and the subject still exists; the exception is in "
                    "force and the register denies it" % entry.status,
                )
            )
            continue

        matched += 1

    for subject in sorted(present - set(by_subject)):
        defects.append(
            Defect(
                UNREGISTERED_SUBJECT,
                subject,
                (),
                "this exists and no entry names it; the register is complete with "
                "respect to itself and describes a different world",
            )
        )

    return Report(tuple(defects), matched)


def assert_register(
    entries: Sequence[Entry],
    subjects: Iterable[str],
    *,
    required_fields: Sequence[str] = (),
    live_statuses: Sequence[str] = DEFAULT_LIVE_STATUSES,
) -> Report:
    """Raise Unsatisfied on any disagreement between the register and reality, and on nothing to compare."""
    report = check(
        entries,
        subjects,
        required_fields=required_fields,
        live_statuses=live_statuses,
    )
    if report.defects:
        lines = "\n".join(
            "  [%s] %s%s: %s"
            % (
                d.kind,
                d.subject,
                " (" + ", ".join(d.entry_ids) + ")" if d.entry_ids else "",
                d.detail,
            )
            for d in report.defects
        )
        raise Unsatisfied(
            "%d register defect(s), %d subject(s) correctly registered:\n%s"
            % (len(report.defects), report.matched, lines),
            result=report,
        )
    if report.verdict != PASS:
        raise Unsatisfied("nothing to compare: no entries and no subjects", verdict=report.verdict,
                          result=report)
    return report
