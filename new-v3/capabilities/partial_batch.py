"""Every planned action that did not happen gets a row saying why.

Capability
    Reconcile a planned batch against what was performed, producing a ledger row
    for every planned action -- including the ones that were blocked -- each with a
    blocked-class status and a reason, so a partial batch is reconstructable from
    the ledger alone.

Design problem
    A batch of actions runs, some succeed, some are prevented, and the ledger
    records the successes.  Everything else is an absence, and absences do not
    distinguish between:

      * blocked by a guard that was working as intended;
      * skipped because an earlier action failed;
      * never attempted because the run ended;
      * attempted and failed.

    All four leave the same empty space in the record, and reconstructing which
    is which afterwards means re-deriving the run from logs -- if they still
    exist, and if the run is recent enough.

    The second property matters as much: one blocked class must not fail the
    others.  A batch where a guard legitimately refused twelve actions out of
    four hundred is a batch that did its job; failing the whole run on that basis
    teaches operators to disable the guard.  Blocked rows are recorded, counted,
    and reported, and the run's own success is a separate question the caller
    answers with the ledger in hand.

Shape
    reconcile(planned, performed, *, blocks) -> Ledger

    ``blocks`` maps a planned action id to a ``Block(class, reason)``.  Any
    planned action that is neither performed nor explained becomes an
    UNACCOUNTED row, which is the one status that is always a defect.

Deliberately not
    Does not perform or retry anything.  Does not drop an action from the ledger.
    Does not fail a class because another class was blocked.  Does not invent a
    reason: an unexplained absence is recorded as unaccounted rather than guessed.

Evidence
    Failure class 3 (evidence that does not describe what shipped) and class 1.
    Observed where a partial batch's blocked actions left no trace and had to be
    re-derived from logs weeks later.
"""

from __future__ import annotations

from typing import Iterable, Mapping, NamedTuple, Sequence, Tuple

PERFORMED = "performed"
UNACCOUNTED = "blocked_unaccounted"

# Blocked classes.  Each is a different thing the operator does next.
BLOCKED_BY_GUARD = "blocked_by_guard"
BLOCKED_BY_DEPENDENCY = "blocked_by_dependency"
BLOCKED_BY_BUDGET = "blocked_by_budget"
BLOCKED_BY_ERROR = "blocked_by_error"
BLOCKED_NOT_ATTEMPTED = "blocked_not_attempted"

BLOCK_CLASSES = (
    BLOCKED_BY_GUARD,
    BLOCKED_BY_DEPENDENCY,
    BLOCKED_BY_BUDGET,
    BLOCKED_BY_ERROR,
    BLOCKED_NOT_ATTEMPTED,
)


class Block(NamedTuple):
    block_class: str
    reason: str


class Entry(NamedTuple):
    action: str
    status: str
    reason: str

    @property
    def happened(self) -> bool:
        return self.status == PERFORMED


class Ledger(NamedTuple):
    entries: Tuple[Entry, ...]

    @property
    def planned(self) -> int:
        return len(self.entries)

    @property
    def performed(self) -> int:
        return sum(1 for entry in self.entries if entry.happened)

    @property
    def unaccounted(self) -> Tuple[Entry, ...]:
        return tuple(entry for entry in self.entries if entry.status == UNACCOUNTED)

    @property
    def complete(self) -> bool:
        """True when every planned action is explained -- not when all succeeded."""
        return not self.unaccounted

    def by_class(self) -> Mapping[str, int]:
        counts: dict = {}
        for entry in self.entries:
            counts[entry.status] = counts.get(entry.status, 0) + 1
        return counts

    def of_class(self, block_class: str) -> Tuple[Entry, ...]:
        return tuple(entry for entry in self.entries if entry.status == block_class)

    def describe(self) -> str:
        counts = self.by_class()
        parts = ["%s=%d" % (status, counts[status]) for status in sorted(counts)]
        line = "%d planned: %s" % (self.planned, ", ".join(parts))
        if self.unaccounted:
            line += (
                "; %d action(s) are unaccounted for, which is the one status that is "
                "always a defect" % len(self.unaccounted)
            )
        return line


def reconcile(
    planned: Sequence[str],
    performed: Iterable[str],
    *,
    blocks: Mapping[str, Block],
) -> Ledger:
    """Produce a row for every planned action.

    Nothing is dropped: an action neither performed nor explained becomes an
    unaccounted row rather than an absence.
    """
    if not planned:
        raise ValueError(
            "nothing was planned; a ledger over an empty plan reconstructs an empty run"
        )
    if len(set(planned)) != len(planned):
        raise ValueError("the plan lists an action more than once")

    done = frozenset(performed)
    unknown = sorted(done - set(planned))
    if unknown:
        raise ValueError(
            "action(s) %s were performed and never planned; the ledger cannot explain "
            "what the plan did not contain" % ", ".join(unknown[:5])
        )

    for action, block in blocks.items():
        if block.block_class not in BLOCK_CLASSES:
            raise ValueError(
                "action %r cites block class %r; expected one of %s"
                % (action, block.block_class, ", ".join(BLOCK_CLASSES))
            )
        if not block.reason.strip():
            raise ValueError("action %r is blocked with no reason" % action)

    entries = []
    for action in planned:
        if action in done:
            if action in blocks:
                raise ValueError(
                    "action %r is recorded as both performed and blocked" % action
                )
            entries.append(Entry(action, PERFORMED, ""))
            continue

        block = blocks.get(action)
        if block is None:
            entries.append(
                Entry(
                    action,
                    UNACCOUNTED,
                    "planned, not performed, and not explained; an unexplained absence "
                    "is recorded rather than guessed at",
                )
            )
            continue

        entries.append(Entry(action, block.block_class, block.reason))

    return Ledger(tuple(entries))


def require_accounted(ledger: Ledger) -> Ledger:
    """Raise only when an action is unaccounted for.

    A legitimately-blocked class does not fail the run: failing on that basis
    teaches operators to disable the guard.
    """
    if ledger.unaccounted:
        lines = "\n".join("  %s: %s" % (e.action, e.reason) for e in ledger.unaccounted)
        raise ValueError("%s\n%s" % (ledger.describe(), lines))
    return ledger
