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

    The same digest also answers the document-review case: a contract or policy approved for one
    scope must not satisfy another, and a formatter must not revoke the approval. The scope is hashed
    with the content, so a dev sign-off cannot satisfy the production gate; `drop` removes declared
    cosmetic keys at any depth, and `collapse_whitespace` makes a reflowed description read as
    unchanged. List order is always kept, because the order of columns or steps is meaning.

Shape:
    APPROVED / CHANGED / STALE_UPSTREAM / UNAPPROVED
    Mark(digest, by, at, scope, upstream)          -- what was recorded at approval time
    State(state, reason, digest)
      .ok, .verdict
    digest_of(item, *, scope, defaults=None, drop=(), collapse_whitespace=False) -> str
    state_of(mark, item, *, scope, defaults=None, drop=(), collapse_whitespace=False,
             upstream=None, upstream_unapproved=()) -> State
    unresolved(states) -> names whose approval does not hold

Deliberately not:
    - It does not store approvals or identify approvers. `by` and `at` are carried through untouched.
    - It does not decide what the upstream set is. Which things an approval rests on is domain knowledge,
      and inferring it would either miss one or include everything.
    - It does not re-approve or cascade. Invalidation is automatic; approval is a human act.
    - It does not canonicalise. It delegates to `ground_rules.canonical`, so one definition of "the same content"
      serves every digest in the kit. Whitespace collapsing is this lib's policy, off unless asked for.
    - It does not decide which fields are cosmetic. `drop` is the caller's declared list, because that list
      IS the policy: inferring it would silently narrow what the approval covers.

Evidence:
    Failure class 3 (evidence that does not describe what was agreed to). Named in a survey as the best
    capability it found: "an approval recorded against a record's identity stays green after the content
    changes, and every 'reset the approval when X changes' is a future stale-green" -- with the same
    shape in a pipeline attestation, a dataset sign-off, an API contract acceptance and an agent's
    approved plan.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, NamedTuple, Optional, Sequence

from ground_rules import canonical as _canonical
from ground_rules.errors import InputError
from ground_rules.require import require_names
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

__all__ = [
    "APPROVED",
    "CHANGED",
    "STALE_UPSTREAM",
    "UNAPPROVED",
    "VERDICT_OF",
    "Mark",
    "State",
    "digest_of",
    "state_of",
    "unresolved",
]

#: The content is what was approved and everything it rests on still holds.
APPROVED = "approved"
#: The content has moved since approval. Re-review the item.
CHANGED = "changed"
#: The content is unchanged, and something it depends on moved or was re-opened. Re-review the chain.
STALE_UPSTREAM = "stale-upstream"
#: Never approved. Distinct from CHANGED because the work is different: a first review, not a re-review.
UNAPPROVED = "unapproved"

VERDICT_OF = {APPROVED: PASS, CHANGED: FAIL, STALE_UPSTREAM: FAIL, UNAPPROVED: INCONCLUSIVE}


class Mark(NamedTuple):
    """What was recorded when the approval was given.

    `upstream` maps each dependency to the digest it had at approval time. It is the part that is
    normally missing, and it is what lets an unchanged item still be stale. `scope` is carried
    through for the record; the digest already binds it.
    """

    digest: str
    by: str = ""
    at: str = ""
    scope: Any = ""
    upstream: Mapping[str, str] = {}


class State(NamedTuple):
    """The approval's current standing, with the reason stated for a reviewer."""

    state: str
    reason: str
    digest: str

    @property
    def ok(self) -> bool:
        return self.state == APPROVED

    @property
    def verdict(self) -> str:
        return VERDICT_OF[self.state]


def _require_scope(scope: Any) -> Any:
    if scope is None or (isinstance(scope, (str, bytes, list, tuple, dict, set, frozenset)) and not scope):
        raise InputError(
            "an approval must name its scope; pass an explicit value such as 'global' if the "
            "document is genuinely approved for every purpose"
        )
    if isinstance(scope, str) and not scope.strip():
        raise InputError("an approval must name its scope, not a blank string")
    return scope


def _collapse(value: Any) -> Any:
    """Strings with leading and trailing whitespace stripped and inner runs collapsed to one space."""
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, dict):
        return {key: _collapse(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_collapse(item) for item in value]
    return value


def digest_of(
    item: Any,
    *,
    scope: Any,
    defaults: Optional[Mapping[str, Any]] = None,
    drop: Iterable[str] = (),
    collapse_whitespace: bool = False,
) -> str:
    """The digest an approval is recorded against: this content, for this scope.

    `scope` is whatever makes the approval specific (an environment, a tenant, an audience, or a tuple
    of them) and is hashed with the content, so a digest that happens to match cannot be transplanted
    to another purpose. An empty scope raises InputError; pass an explicit `"global"` if that is meant.

    `defaults` omits top-level fields sitting at their declared default, so adding a defaulted field to
    the schema keeps existing approvals valid. `drop` removes cosmetic keys at any depth.
    `collapse_whitespace` strips string values and collapses their inner whitespace runs; keys are
    left alone.
    """
    _require_scope(scope)
    content = _canonical.canonical(item, defaults=defaults, drop=drop)
    if collapse_whitespace:
        content = _collapse(content)
    return _canonical.digest({"scope": scope, "content": content})


def state_of(
    mark: Optional[Mark],
    item: Any,
    *,
    scope: Any,
    defaults: Optional[Mapping[str, Any]] = None,
    drop: Iterable[str] = (),
    collapse_whitespace: bool = False,
    upstream: Optional[Mapping[str, str]] = None,
    upstream_unapproved: Iterable[str] = (),
) -> State:
    """The approval's standing for `item` now.

    `mark` is None when nothing was ever approved. `upstream` is each dependency's digest *now*, and
    `upstream_unapproved` names dependencies whose own approval has lapsed -- either makes this one
    stale, because an approval resting on an unapproved thing is an approval of nothing.

    A mark that recorded upstream digests cannot approve when `upstream` is not supplied: the caller
    did not say whether the inputs moved, so the answer is STALE_UPSTREAM, never APPROVED (b1 D5).

    Checked in order: never approved, then content moved, then upstream moved. Content first because it
    is the more direct finding -- reporting a stale dependency for an item that has itself changed sends
    a reviewer to the wrong place.
    """
    now = digest_of(item, scope=scope, defaults=defaults, drop=drop, collapse_whitespace=collapse_whitespace)
    lapsed = sorted(set(require_names(upstream_unapproved, what="upstream_unapproved", allow_empty=True)))
    if upstream is not None and not isinstance(upstream, Mapping):
        raise InputError("upstream must map each dependency to its digest, not %s" % type(upstream).__name__)

    if mark is None or not str(mark.digest or "").strip():
        return State(UNAPPROVED, "no approval has been recorded", now)

    recorded = str(mark.digest).strip()
    if recorded != now:
        return State(
            CHANGED,
            f"the content has changed since it was approved (was {recorded}, now {now})",
            now,
        )

    if lapsed:
        return State(
            STALE_UPSTREAM,
            f"depends on {', '.join(lapsed)}, whose own approval has lapsed",
            now,
        )

    if upstream is None:
        if mark.upstream:
            return State(
                STALE_UPSTREAM,
                (
                    f"the approval recorded digests for {', '.join(sorted(mark.upstream))} and the "
                    "current ones were not supplied; it cannot be called approved unchecked"
                ),
                now,
            )
    else:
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
    if not isinstance(states, Mapping):
        raise InputError("states must map a name to its State, not %s" % type(states).__name__)
    return sorted(name for name, state in states.items() if not state.ok)
