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
    lock_entries(items, *, digest_of=ground_rules.digest) -> {entry_id: digest}   (an entry id is an encode_parts string)
    check(current, locked) -> Report
    updated(current, locked) -> {key@version: digest}   (raises on an in-place change)

    An entry id is built with `ground_rules.encode_parts` over (key, version), so key `a@1` with
    version `2` and key `a` with version `1@2` are different entries.
    An empty `current` reads nothing, so it is INCONCLUSIVE whatever the lock holds: "everything was
    removed" and "nothing to check" are not a pass.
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

from ground_rules import canonical as _canonical
from ground_rules.errors import DuplicateName, InputError, Unsatisfied
from ground_rules.require import require_sequence_not_str
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

from ._inputs import require_mapping

__all__ = [
    "CHANGED_IN_PLACE",
    "ADDED",
    "REMOVED",
    "EMPTY_CURRENT",
    "VERDICT_OF",
    "Item",
    "Change",
    "Report",
    "lock_entries",
    "check",
    "updated",
    "assert_locked",
]

CHANGED_IN_PLACE = "changed-in-place"
ADDED = "added"
REMOVED = "removed"
#: Nothing current was read while the lock holds entries. Not a change a Change row can carry.
EMPTY_CURRENT = "empty-current"

VERDICT_OF = {CHANGED_IN_PLACE: FAIL, ADDED: PASS, REMOVED: PASS, EMPTY_CURRENT: INCONCLUSIVE}


class Item(NamedTuple):
    key: str
    version: str
    content: Any

    @property
    def entry_id(self) -> str:
        """The identity of this key and version, with no separator that a key or version could contain."""
        return _canonical.encode_parts((self.key, self.version)).decode("utf-8")


class Change(NamedTuple):
    kind: str
    entry_id: str
    locked_digest: str
    current_digest: str
    detail: str


class Report(NamedTuple):
    changes: Tuple[Change, ...]
    unchanged: int
    inconclusive: bool = False

    @property
    def ok(self) -> bool:
        """True when nothing changed in place and something was read. Additions and removals are fine."""
        return not self.inconclusive and not self.of_kind(CHANGED_IN_PLACE)

    @property
    def verdict(self) -> str:
        if self.of_kind(CHANGED_IN_PLACE):
            return FAIL
        return INCONCLUSIVE if self.inconclusive else PASS

    def of_kind(self, kind: str) -> Tuple[Change, ...]:
        return tuple(change for change in self.changes if change.kind == kind)


def lock_entries(
    items: Sequence[Item], *, digest_of: Callable[[Any], str] = _canonical.digest
) -> Mapping[str, str]:
    """Build the lock for a set of items.

    A repeated entry is refused when its content differs: two different contents under one
    identity is the condition the lock exists to make impossible, so it cannot be
    allowed to enter the lock in the first place.
    """
    if not callable(digest_of):
        raise InputError("digest_of must be callable")
    locked = {}
    for item in require_sequence_not_str(items, what="items"):
        if not isinstance(item, Item):
            raise InputError("every item is an Item, not %s" % type(item).__name__)
        for name, value in (("key", item.key), ("version", item.version)):
            if not isinstance(value, str) or not value:
                raise InputError("every item needs a key and a version, got %s %r" % (name, value))
        entry_id = item.entry_id
        candidate = digest_of(item.content)
        if entry_id in locked:
            if locked[entry_id] != candidate:
                raise DuplicateName(
                    "%s@%s appears twice with different content (%s and %s); one identity "
                    "cannot carry two contents" % (item.key, item.version, locked[entry_id], candidate),
                    names=[entry_id],
                )
            continue
        locked[entry_id] = candidate
    return locked


def _digests(value: Any, what: str) -> Mapping[str, str]:
    require_mapping(value, what=what)
    for entry_id, digest in value.items():
        if not isinstance(entry_id, str) or not isinstance(digest, str):
            raise InputError("%s maps an entry id to its digest, both strs; got %.80r: %.80r" % (what, entry_id, digest))
    return value


def check(
    current: Mapping[str, str], locked: Mapping[str, str]
) -> Report:
    """Compare the current digests against the lock.

    Only a changed digest under an existing identity is an error.  Additions and
    removals are reported in their own classes, because lumping them in makes
    every ordinary change look like a violation and gets the check turned off.

    An empty `current` is INCONCLUSIVE, not clean: nothing was read, so every locked entry reads as
    removed (b3 13), and with an empty lock there was nothing to check at all.
    """
    current = _digests(current, "current")
    locked = _digests(locked, "locked")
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
    return Report(tuple(changes), unchanged, inconclusive=not current)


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
        raise Unsatisfied(
            "%d entry(ies) changed in place; bump the version or revert:\n%s"
            % (len(violations), lines),
            result=report,
        )
    merged = dict(locked)
    for change in report.of_kind(ADDED):
        merged[change.entry_id] = change.current_digest
    return merged


def assert_locked(current: Mapping[str, str], locked: Mapping[str, str]) -> Report:
    """Raise Unsatisfied when anything changed under an existing identity, or nothing current was read."""
    report = check(current, locked)
    if report.of_kind(CHANGED_IN_PLACE):
        lines = "\n".join(
            "  %s: %s" % (c.entry_id, c.detail) for c in report.of_kind(CHANGED_IN_PLACE)
        )
        raise Unsatisfied("lock violated:\n%s" % lines, result=report)
    if report.inconclusive:
        raise Unsatisfied(
            "nothing current was read, so the lock was not checked; %d locked entries read as removed"
            % len(report.of_kind(REMOVED)),
            verdict=INCONCLUSIVE,
            result=report,
        )
    return report
