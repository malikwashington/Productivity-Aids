"""From a diff alone, find the companion edits a change was supposed to carry.

Capability
    Given the set of changed and added paths plus the index and currency metadata
    those paths carry, report the changes that did not propagate: content edited
    without its currency date moving, a new file absent from its index, and a new
    cross-reference that was not answered.

Design problem
    A change to one file implies edits elsewhere, and the implied edits are the
    ones that get forgotten -- not because anybody disagrees they are needed, but
    because the change itself is complete and testable without them.  Three
    specific cases recur:

      * content changed and its stated currency date did not.  The file now says
        something new and claims to have said it since an older date, so anybody
        deciding whether to re-read it decides wrongly.
      * a file was added and its index was not touched.  The content exists and
        nothing routes to it, which is indistinguishable from the file not
        existing for every consumer that arrives through the index.
      * a cross-reference was added and the far side was not.  The relationship
        exists from one direction only.

    All three are visible from the diff plus a little declared metadata, which
    matters because the check has to run where the change is, not as a later
    sweep over the whole tree: a sweep reports hundreds of pre-existing instances
    and gets muted, while a diff-scoped check reports exactly the ones this
    change introduced.

Shape
    Change(path, kind, currency_before, currency_after, indexed_by, references)
    inspect(changes, *, indexes_touched, existing_back_references=()) -> Report

    ``kind`` is ADDED or MODIFIED.  ``indexes_touched`` is the set of index paths
    the same change edited.  A Report carries the three classes separately.

Deliberately not
    Does not read the tree, resolve a path, or compute a diff -- it consumes one.
    Does not report pre-existing instances of any of the three classes; the
    scope is the change, which is what keeps it actionable.  Does not fix
    anything.  Does not require a currency date on a file that does not carry
    one -- but does report the pair where one existed and stopped moving.

Evidence
    Failure class 3 (evidence that does not describe what shipped) and class 1.
    Observed where a reference document was rewritten while its "current as of"
    line stayed two years old, and where added entries were unreachable from
    their own index for months.
"""

from __future__ import annotations

from typing import Iterable, NamedTuple, Optional, Sequence, Tuple

ADDED = "added"
MODIFIED = "modified"

STALE_CURRENCY = "stale-currency"
UNINDEXED = "unindexed"
UNANSWERED_REFERENCE = "unanswered-reference"


class Change(NamedTuple):
    path: str
    kind: str
    currency_before: Optional[str] = None
    currency_after: Optional[str] = None
    indexed_by: Optional[str] = None
    references: Tuple[str, ...] = ()


class Finding(NamedTuple):
    kind: str
    path: str
    detail: str


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    changes_inspected: int

    @property
    def ok(self) -> bool:
        return not self.findings

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


def inspect(
    changes: Sequence[Change],
    *,
    indexes_touched: Iterable[str] = (),
    existing_back_references: Iterable[Tuple[str, str]] = (),
) -> Report:
    """Inspect one change set.

    ``existing_back_references`` is the set of ``(from, to)`` pairs that already
    answer a reference, so a reference whose far side was already in place is not
    reported.  The pairs the change itself adds are taken from the changes.
    """
    touched = frozenset(indexes_touched)
    answered = set(existing_back_references)

    # A reference added in this change is answered if the far side's change also
    # references back.
    for change in changes:
        for target in change.references:
            answered.add((change.path, target))

    findings = []

    for change in changes:
        if change.kind not in (ADDED, MODIFIED):
            raise ValueError(
                "change %r carries kind %r; expected %r or %r"
                % (change.path, change.kind, ADDED, MODIFIED)
            )

        if change.kind == MODIFIED:
            if (
                change.currency_before is not None
                and change.currency_after is not None
                and change.currency_before == change.currency_after
            ):
                findings.append(
                    Finding(
                        STALE_CURRENCY,
                        change.path,
                        "the content changed and the currency date stayed at %s, so the "
                        "file claims to have said this since then"
                        % change.currency_before,
                    )
                )

        if change.kind == ADDED and change.indexed_by:
            if change.indexed_by not in touched:
                findings.append(
                    Finding(
                        UNINDEXED,
                        change.path,
                        "added, and its index %r was not touched by the same change; "
                        "every consumer arriving through the index cannot tell this "
                        "from the file not existing" % change.indexed_by,
                    )
                )

        for target in change.references:
            if (target, change.path) not in answered:
                findings.append(
                    Finding(
                        UNANSWERED_REFERENCE,
                        change.path,
                        "references %r and %r does not reference back in this change; "
                        "the relationship exists from one direction only"
                        % (target, target),
                    )
                )

    return Report(tuple(findings), len(changes))


def assert_propagated(
    changes: Sequence[Change],
    *,
    indexes_touched: Iterable[str] = (),
    existing_back_references: Iterable[Tuple[str, str]] = (),
) -> Report:
    """Raise when a change did not carry its companion edits."""
    report = inspect(
        changes,
        indexes_touched=indexes_touched,
        existing_back_references=existing_back_references,
    )
    if report.findings:
        lines = "\n".join(
            "  [%s] %s: %s" % (f.kind, f.path, f.detail) for f in report.findings
        )
        raise ValueError(
            "%d companion edit(s) missing across %d change(s):\n%s"
            % (len(report.findings), report.changes_inspected, lines)
        )
    return report
