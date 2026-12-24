"""Publish a set to a revision-addressed prefix and move the pointer last.

Capability
    Sequence a publish so consumers only ever see a complete set: write every
    member under a revision-addressed prefix, verify the set, then move the
    pointer -- and refuse to move a pointer backwards.

Design problem
    A set of artifacts is published and a pointer tells consumers where to read
    it.  Writing in the obvious order breaks in several ways that all look like a
    successful publish:

      * writing over the live prefix.  Consumers read a half-written set, and
        there is no moment at which the thing they read is wrong enough to alarm
        anybody -- it is merely incomplete.
      * moving the pointer first.  The pointer names a prefix that is still
        filling, so the window between pointer and completion is a window of
        partial reads.
      * deleting the previous set on success.  A publish that is later found to
        be bad cannot be rolled back, because the thing to roll back to is gone.
      * two publishes racing.  An older revision finishing after a newer one
        overwrites the pointer with the older prefix, and nothing about that is
        an error -- both publishes succeeded, and the newer one is simply no
        longer pointed at.

    The last one is the reason a publish needs an ordering key rather than just a
    name: without one, "is this pointer update going backwards" is unanswerable.

Shape
    Plan(revision, prefix, members, order_key)
    plan_publish(revision, members, *, prefix_for, order_key) -> Plan
    advance(current_pointer, plan) -> Pointer      (raises on a backwards move)
    verify_complete(plan, *, present) -> Report

    All I/O is the caller's.  This decides the order, the prefix, and whether a
    pointer move is allowed.

Deliberately not
    Does not write, copy or delete anything.  Does not delete the previous set --
    retention is what makes a rollback possible, and the lifetime is a policy
    decision elsewhere.  Does not let a refused publish go unrecorded: a refusal
    is returned, so it can be put on a health surface rather than only a log.
    Does not compare timestamps -- the ordering key is supplied, because clock
    skew between publishers is exactly the condition this guards against.

Evidence
    Failure class 1 (silent wrong result) and class 6.  Observed where a slow
    publish of an older revision finished last and repointed consumers at it,
    with both publishes reporting success.
"""

from __future__ import annotations

from typing import Callable, Mapping, NamedTuple, Optional, Sequence, Tuple

COMPLETE = "complete"
INCOMPLETE = "incomplete"
UNEXPECTED_MEMBER = "unexpected-member"


class Plan(NamedTuple):
    revision: str
    prefix: str
    members: Tuple[str, ...]
    order_key: int

    def paths(self) -> Tuple[str, ...]:
        return tuple("%s/%s" % (self.prefix.rstrip("/"), member) for member in self.members)


class Pointer(NamedTuple):
    revision: str
    prefix: str
    order_key: int


class Refusal(NamedTuple):
    revision: str
    reason: str


class Report(NamedTuple):
    status: str
    missing: Tuple[str, ...]
    unexpected: Tuple[str, ...]

    @property
    def ok(self) -> bool:
        return self.status == COMPLETE


class BackwardsPointer(ValueError):
    """A pointer move that would take consumers to an older revision."""


def plan_publish(
    revision: str,
    members: Sequence[str],
    *,
    prefix_for: Callable[[str], str],
    order_key: int,
) -> Plan:
    """Decide where this revision's set goes.

    The prefix is derived from the revision, so a publish never writes over the
    set a consumer is currently reading.
    """
    if not revision:
        raise ValueError("a publish must name its revision")
    if not members:
        raise ValueError(
            "a publish with no members is not a publish; refusing to point consumers "
            "at an empty set"
        )
    if len(set(members)) != len(members):
        raise ValueError("the member list repeats a name")

    prefix = prefix_for(revision)
    if not prefix:
        raise ValueError("the prefix for revision %r is empty" % revision)

    return Plan(revision, prefix, tuple(members), order_key)


def verify_complete(plan: Plan, *, present: Sequence[str]) -> Report:
    """Check every member landed under the prefix before the pointer moves.

    An unexpected member is reported too: a leftover from a previous attempt at
    the same revision means the set is not what this plan describes.
    """
    expected = set(plan.paths())
    observed = set(present)

    missing = tuple(sorted(expected - observed))
    unexpected = tuple(sorted(observed - expected))

    if missing:
        return Report(INCOMPLETE, missing, unexpected)
    if unexpected:
        return Report(UNEXPECTED_MEMBER, (), unexpected)
    return Report(COMPLETE, (), ())


def advance(current: Optional[Pointer], plan: Plan) -> Pointer:
    """Return the new pointer, refusing a move that goes backwards.

    Equal order keys are refused too: two publishes claiming the same position
    cannot be ordered, and picking either is a coin toss that decides what
    consumers read.
    """
    if current is None:
        return Pointer(plan.revision, plan.prefix, plan.order_key)

    if plan.order_key < current.order_key:
        raise BackwardsPointer(
            "refusing to point at %s (key %d): the pointer is already at %s (key %d), "
            "and a slower older publish must not overwrite a newer one"
            % (plan.revision, plan.order_key, current.revision, current.order_key)
        )
    if plan.order_key == current.order_key and plan.revision != current.revision:
        raise BackwardsPointer(
            "refusing to point at %s: it claims the same position (key %d) as %s, so "
            "the two cannot be ordered"
            % (plan.revision, plan.order_key, current.revision)
        )

    return Pointer(plan.revision, plan.prefix, plan.order_key)


def publish(
    current: Optional[Pointer],
    plan: Plan,
    *,
    present: Sequence[str],
) -> Tuple[Optional[Pointer], Optional[Refusal]]:
    """Decide the outcome of one publish: a new pointer, or a recorded refusal.

    Exactly one of the two is returned.  A refusal is a value rather than an
    exception here so it can be put on a health surface -- a refused publish
    nobody can see is indistinguishable from one that never started.
    """
    report = verify_complete(plan, present=present)
    if not report.ok:
        detail = []
        if report.missing:
            detail.append("missing %d member(s): %s" % (len(report.missing), ", ".join(report.missing)))
        if report.unexpected:
            detail.append(
                "%d unexpected member(s) under the prefix: %s"
                % (len(report.unexpected), ", ".join(report.unexpected))
            )
        return None, Refusal(plan.revision, "; ".join(detail))

    try:
        return advance(current, plan), None
    except BackwardsPointer as exc:
        return None, Refusal(plan.revision, str(exc))


def retained_prefixes(
    history: Sequence[Pointer], *, keep: int = 2
) -> Tuple[str, ...]:
    """The prefixes that must survive for a rollback to be possible.

    ``keep`` is at least two: the current set and the one to roll back to.  A
    publish that deletes the previous set cannot be rolled back, which is the
    point at which a bad publish becomes permanent.
    """
    if keep < 2:
        raise ValueError(
            "at least two sets must be retained: the current one and the one to roll "
            "back to"
        )
    ordered = sorted(history, key=lambda pointer: pointer.order_key, reverse=True)
    return tuple(pointer.prefix for pointer in ordered[:keep])
