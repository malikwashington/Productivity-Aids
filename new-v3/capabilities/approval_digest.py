"""Capability: an approval that is invalidated by the content changing AND by anything it depends on
changing -- without a hand-maintained list of "reset the approval when X happens".

Design problem:
    An approval recorded against a record's *identity* -- "plan 47 is approved" -- stays green after the
    plan changes. Everyone knows this, so the usual fix is a list of invalidating events: reset the
    approval when the amount changes, when the scope changes, when the date changes. That list is a
    future stale-green, because it is maintained by hand and a field added next quarter is not on it.

    Digesting the content fixes that half. The half nobody builds is the *upstream* half:

    - **An approval over content whose inputs moved.** The plan did not change; the price table it was
      computed from did. The approval is still a true statement about the plan and a false statement
      about the decision, because the decision was made on numbers that are gone. Content digests alone
      cannot see this -- the content really is unchanged.
    - **An approval that survives its own dependency being unapproved.** Step B was approved when step A
      was approved. Step A is now re-opened. B's approval is intact and means nothing.

    So an approval state is a function of three things: the digest it was given for, the digest now, and
    the state of whatever it depends on. Four outcomes rather than two -- approved, changed (the content
    moved), stale-upstream (something it rests on moved or re-opened), and unapproved (never given) --
    because the three failures want different responses: re-review the item, re-review the chain, or
    review it for the first time.

    And one thing that makes approvals survivable in practice: a field sitting at its declared default is
    omitted from the digest, so adding a defaulted field to the schema does not invalidate every stored
    approval. That is the difference between a mechanism teams keep and one they switch off.

Shape:
    APPROVED / CHANGED / STALE_UPSTREAM / UNAPPROVED
    Mark(digest, by, at, upstream)                -- what was recorded at approval time
    State(state, reason, digest)
      .ok
    digest_of(item, *, defaults=None) -> str
    state_of(mark, item, *, defaults=None, upstream=None) -> State

Deliberately not:
    - It does not store approvals or identify approvers. `by` and `at` are carried through untouched.
    - It does not decide what the upstream set is. Which things an approval rests on is domain knowledge,
      and inferring it would either miss one or include everything.
    - It does not re-approve or cascade. Invalidation is automatic; approval is a human act.
    - It does not canonicalise. It delegates to `ground_rules.canonical`, so one definition of "the same content"
      serves every digest in the kit.

Evidence:
    Failure class 3 (evidence that does not describe what was agreed to). Named in a survey as the best
    capability it found: "an approval recorded against a record's identity stays green after the content
    changes, and every 'reset the approval when X changes' is a future stale-green" -- with the same
    shape in a pipeline attestation, a dataset sign-off, an API contract acceptance and an agent's
    approved plan.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, NamedTuple, Optional, Sequence

import sys
from pathlib import Path

# Temporary: canonical_json moved to ground-rules (consolidation Task 1). Task 8 moves this file into
# content-pins, which depends on ground-rules, and deletes these two lines.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "libs" / "ground-rules"))  # path-lint: allow temporary, removed by consolidation Task 8
from ground_rules.canonical import digest as _canonical_digest  # noqa: E402

__all__ = [
    "APPROVED",
    "CHANGED",
    "STALE_UPSTREAM",
    "UNAPPROVED",
    "Mark",
    "State",
    "digest_of",
    "state_of",
]

#: The content is what was approved and everything it rests on still holds.
APPROVED = "approved"
#: The content has moved since approval. Re-review the item.
CHANGED = "changed"
#: The content is unchanged, and something it depends on moved or was re-opened. Re-review the chain.
STALE_UPSTREAM = "stale-upstream"
#: Never approved. Distinct from CHANGED because the work is different: a first review, not a re-review.
UNAPPROVED = "unapproved"


class Mark(NamedTuple):
    """What was recorded when the approval was given.

    `upstream` maps each dependency to the digest it had at approval time. It is the part that is
    normally missing, and it is what lets an unchanged item still be stale.
    """

    digest: str
    by: str = ""
    at: str = ""
    upstream: Mapping[str, str] = {}


class State(NamedTuple):
    """The approval's current standing, with the reason stated for a reviewer."""

    state: str
    reason: str
    digest: str

    @property
    def ok(self) -> bool:
        return self.state == APPROVED


def digest_of(item: Any, *, defaults: Optional[Mapping[str, Any]] = None) -> str:
    """The digest an approval is recorded against.

    `defaults` omits fields sitting at their declared default, so adding a defaulted field to the schema
    keeps existing approvals valid. Without that, a schema change invalidates every approval at once,
    which is how the whole mechanism gets switched off.
    """
    return _canonical_digest(item, defaults=defaults)


def state_of(
    mark: Optional[Mark],
    item: Any,
    *,
    defaults: Optional[Mapping[str, Any]] = None,
    upstream: Optional[Mapping[str, str]] = None,
    upstream_unapproved: Iterable[str] = (),
) -> State:
    """The approval's standing for `item` now.

    `mark` is None when nothing was ever approved. `upstream` is each dependency's digest *now*, and
    `upstream_unapproved` names dependencies whose own approval has lapsed -- either makes this one
    stale, because an approval resting on an unapproved thing is an approval of nothing.

    Checked in order: never approved, then content moved, then upstream moved. Content first because it
    is the more direct finding -- reporting a stale dependency for an item that has itself changed sends
    a reviewer to the wrong place.
    """
    now = digest_of(item, defaults=defaults)

    if mark is None or not str(mark.digest or "").strip():
        return State(UNAPPROVED, "no approval has been recorded", now)

    if mark.digest != now:
        return State(
            CHANGED,
            f"the content has changed since it was approved (was {mark.digest}, now {now})",
            now,
        )

    lapsed = sorted(set(upstream_unapproved))
    if lapsed:
        return State(
            STALE_UPSTREAM,
            f"depends on {', '.join(lapsed)}, whose own approval has lapsed",
            now,
        )

    if upstream is not None:
        moved = sorted(
            name
            for name, was in mark.upstream.items()
            if upstream.get(name) != was
        )
        if moved:
            return State(
                STALE_UPSTREAM,
                (
                    f"the content is unchanged, but {', '.join(moved)} moved since approval; the "
                    "decision was made on inputs that are gone"
                ),
                now,
            )
        appeared = sorted(set(upstream) - set(mark.upstream))
        if appeared:
            return State(
                STALE_UPSTREAM,
                f"new dependencies since approval: {', '.join(appeared)}",
                now,
            )

    return State(APPROVED, f"approved by {mark.by or 'unknown'} at {mark.at or 'unknown'}", now)


def unresolved(states: Mapping[str, State]) -> Sequence[str]:
    """Names whose approval does not currently hold, sorted.

    Any state other than APPROVED, since all three failures mean the gate is unsatisfied -- what differs
    is who has to look and at what.
    """
    return sorted(name for name, state in states.items() if not state.ok)
