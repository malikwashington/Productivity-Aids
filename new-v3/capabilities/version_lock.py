"""Pin key@version to the digest of its content, so nothing changes in place.

Capability
    Maintain a lock mapping ``key@version`` to a digest of that version's
    canonical content, and fail when an existing entry's content changed without
    its version changing.

Design problem
    Content that callers depend on -- a prompt, a schema, a rule set, a model
    configuration -- is versioned, and the version is written by a person.  The
    version therefore means "somebody remembered", which is a weaker claim than
    anyone treats it as.

    What actually happens: a small correction is made, the version is left alone
    because the change is small, and every consumer that pinned that version is
    now getting different content under the same name.  Nothing failed.  Worse,
    anything that cached by version is serving a mix, and the two behaviours are
    indistinguishable in a log.

    The lock makes the version mean what people already believe it means.  A
    change under an existing version becomes an error with both digests in it, and
    the fix is a one-line decision: bump the version, or revert the edit.

    A lock has one failure of its own that has to be designed out.  If it can be
    regenerated wholesale, it will be, and a regenerated lock asserts nothing --
    so the update path adds and never silently rewrites, and an in-place change
    has to be resolved rather than absorbed.

Shape
    lock_entries(items, *, digest_of) -> {key@version: digest}
    check(current, locked) -> Report
    updated(current, locked) -> {key@version: digest}   (raises on an in-place change)

    A Report separates changed-in-place, added and removed entries, because only
    the first is an error and conflating them is how the check gets disabled.

Deliberately not
    Does not compute content digests itself -- the digest function is injected so
    the canonicalisation rule stays with the content type.  Does not bump a
    version.  Does not rewrite an existing entry, ever.  Does not treat a removed
    entry as an error: deleting a version is a decision, and reporting it is
    enough.

Evidence
    Failure class 3 (evidence that does not describe what shipped) and class 2.
    Observed where content was corrected in place under an unchanged version and
    consumers pinned to that version silently received different behaviour.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, NamedTuple, Sequence, Tuple

CHANGED_IN_PLACE = "changed-in-place"
ADDED = "added"
REMOVED = "removed"


class Item(NamedTuple):
    key: str
    version: str
    content: Any

    @property
    def entry_id(self) -> str:
        return "%s@%s" % (self.key, self.version)


class Change(NamedTuple):
    kind: str
    entry_id: str
    locked_digest: str
    current_digest: str
    detail: str


class Report(NamedTuple):
    changes: Tuple[Change, ...]
    unchanged: int

    @property
    def ok(self) -> bool:
        """True when nothing changed in place.  Additions and removals are fine."""
        return not self.of_kind(CHANGED_IN_PLACE)

    def of_kind(self, kind: str) -> Tuple[Change, ...]:
        return tuple(change for change in self.changes if change.kind == kind)


def lock_entries(
    items: Sequence[Item], *, digest_of: Callable[[Any], str]
) -> Mapping[str, str]:
    """Build the lock for a set of items.

    A repeated ``key@version`` is refused: two different contents under one
    identity is the condition the lock exists to make impossible, so it cannot be
    allowed to enter the lock in the first place.
    """
    locked = {}
    for item in items:
        if not item.key or not item.version:
            raise ValueError("every item needs a key and a version")
        entry_id = item.entry_id
        candidate = digest_of(item.content)
        if entry_id in locked:
            if locked[entry_id] != candidate:
                raise ValueError(
                    "%s appears twice with different content (%s and %s); one identity "
                    "cannot carry two contents" % (entry_id, locked[entry_id], candidate)
                )
            continue
        locked[entry_id] = candidate
    return locked


def check(
    current: Mapping[str, str], locked: Mapping[str, str]
) -> Report:
    """Compare the current digests against the lock.

    Only a changed digest under an existing identity is an error.  Additions and
    removals are reported in their own classes, because lumping them in makes
    every ordinary change look like a violation and gets the check turned off.
    """
    changes = []
    unchanged = 0

    for entry_id in sorted(locked):
        if entry_id not in current:
            changes.append(
                Change(
                    REMOVED,
                    entry_id,
                    locked[entry_id],
                    "",
                    "locked and no longer present; deleting a version is a decision, "
                    "not a violation",
                )
            )
            continue
        if current[entry_id] != locked[entry_id]:
            changes.append(
                Change(
                    CHANGED_IN_PLACE,
                    entry_id,
                    locked[entry_id],
                    current[entry_id],
                    "the content changed and the version did not; every consumer "
                    "pinned to this version now receives different content. Bump the "
                    "version or revert the edit",
                )
            )
            continue
        unchanged += 1

    for entry_id in sorted(current):
        if entry_id not in locked:
            changes.append(
                Change(
                    ADDED,
                    entry_id,
                    "",
                    current[entry_id],
                    "new identity, not yet locked",
                )
            )

    return Report(tuple(changes), unchanged)


def updated(
    current: Mapping[str, str], locked: Mapping[str, str]
) -> Mapping[str, str]:
    """Return the lock with new entries added, raising on any in-place change.

    Existing entries are never rewritten.  A lock that can be regenerated
    wholesale asserts nothing, so an in-place change has to be resolved by a
    person rather than absorbed by a refresh.
    """
    report = check(current, locked)
    violations = report.of_kind(CHANGED_IN_PLACE)
    if violations:
        lines = "\n".join(
            "  %s: locked %s, now %s" % (c.entry_id, c.locked_digest, c.current_digest)
            for c in violations
        )
        raise ValueError(
            "%d entry(ies) changed in place; bump the version or revert:\n%s"
            % (len(violations), lines)
        )

    merged = dict(locked)
    for change in report.of_kind(ADDED):
        merged[change.entry_id] = change.current_digest
    return merged


def assert_locked(current: Mapping[str, str], locked: Mapping[str, str]) -> Report:
    """Raise when anything changed under an existing identity."""
    report = check(current, locked)
    if not report.ok:
        lines = "\n".join(
            "  %s: %s" % (c.entry_id, c.detail) for c in report.of_kind(CHANGED_IN_PLACE)
        )
        raise ValueError("lock violated:\n%s" % lines)
    return report
