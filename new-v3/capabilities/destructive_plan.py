"""Capability: the preconditions a destructive operation needs before its first delete -- account
assertion, a typed phrase, allowlist-by-group where an unrecognised match is left alone, ordered
phases, and stop-at-first-failure.

Design problem:
    A cleanup, teardown, migration or purge is the most dangerous code in a repository and usually the
    least ceremonious -- a loop over a prefix with a `--yes` flag. The incidents all have the same five
    shapes:

    - **It ran against the wrong account.** A terminal with stale credentials, a default profile, a
      variable that was not exported. The target was named correctly and resolved somewhere else. Nothing
      about the output says which account, because nothing asserted it.
    - **The confirmation was reflexive.** `-y` is in shell history, and `[y/N]` is answered by muscle
      memory. A typed phrase that names the specific target cannot be answered reflexively, because it
      has to be read to be typed.
    - **The allowlist matched something unexpected.** Resources are selected by prefix and one matches
      the prefix without belonging to any known group -- created by hand, by another team, by an older
      convention. Deleting it is the worst available outcome; skipping it silently is the second worst.
      It must be left alone *and reported*.
    - **Phases ran out of dependency order.** The thing that references was deleted after the thing it
      referenced, so half the deletes fail and the estate is left in a state nobody designed.
    - **A failure did not stop the run.** The loop continued, so one permissions error became forty
      partial deletions, and the recovery problem is now "which forty".

    These are preconditions, not a deletion engine: each is checkable before anything is destroyed, and
    checking them is the difference between a bad afternoon and an incident.

Shape:
    Target(name, group)                           -- group is None for "matched but unrecognised"
    Plan(phases, targets, account, phrase)
    Refused                                       -- carries .reason
    Review(ordered, unrecognised, phrase_required)
    review(targets, *, phases, expect_account, actual_account, known_groups) -> Review
    confirm(typed, *, expected) -> None

Deliberately not:
    - It does not delete anything, and it takes no deleter. The whole point is that it runs before.
    - It does not discover targets or accounts. Both are API calls; this is the gate in front.
    - It does not undo. An undo hint is text the caller prints; actually reversing a deletion is not
      something a library can promise.
    - It does not decide the phase order. Dependency order is domain knowledge and declaring it is the
      reviewable artifact.

Evidence:
    Failure class 4 (an automated write destroying work). Named in a survey as "account assertion, typed
    confirmation phrase, allowlist-by-group where 'matches the prefix but belongs to no known group'
    means leave alone and report, dependency-ordered phases, stop at first failure with the reason, and
    an undo hint printed."
"""
from __future__ import annotations

from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence

__all__ = ["Target", "Review", "Refused", "review", "confirm", "undo_hint"]


class Target(NamedTuple):
    """One thing selected for destruction.

    `group` is the known group it belongs to, or None when it matched the selection and belongs to no
    recognised group. That None is the important value: it means something nobody expected is in scope,
    and the only safe handling is to leave it and say so.
    """

    name: str
    group: Optional[str] = None
    phase: str = ""


class Review(NamedTuple):
    """What the plan would do, after the preconditions.

    `unrecognised` is reported separately and is never in `ordered`: those targets are excluded from the
    run, not quietly dropped from the report.
    """

    ordered: List[Target]
    unrecognised: List[Target]
    phrase_required: str

    @property
    def count(self) -> int:
        return len(self.ordered)


class Refused(Exception):
    """A precondition failed. `.reason` is a short slug for logging and counting."""

    def __init__(self, reason: str, detail: str) -> None:
        self.reason = reason
        super().__init__(f"{reason}: {detail}")


def review(
    targets: Iterable[Target],
    *,
    phases: Sequence[str],
    expect_account: str,
    actual_account: str,
    known_groups: Sequence[str],
) -> Review:
    """Check every precondition and return the plan, or raise Refused.

    Account first, because every other check is meaningless against the wrong estate -- and because it
    is the cheapest check and the one that has caused the most damage when skipped.

    Targets are then grouped: a target whose group is None, or is not in `known_groups`, is moved to
    `unrecognised` and excluded from the run. It matched the selection and belongs to nothing anyone
    declared, so deleting it is the worst outcome and skipping it silently is the second worst.

    Remaining targets are ordered by `phases`, which declares dependency order -- referencing things
    before referenced ones. A target whose phase is not declared raises: an undeclared phase has no
    position in the order, so running it anywhere is a guess.

    The returned `phrase_required` names the account and the count, so it cannot be typed from memory.
    """
    if not str(expect_account).strip():
        raise Refused("no_expected_account", "the plan does not state which account it is for")
    if str(actual_account).strip() != str(expect_account).strip():
        raise Refused(
            "wrong_account",
            f"this plan is for {expect_account!r} and the session is on {actual_account!r}",
        )
    if not phases:
        raise Refused("no_phases", "declare the dependency order; running in any order is a guess")

    known = set(known_groups)
    position = {phase: index for index, phase in enumerate(phases)}

    recognised: List[Target] = []
    unrecognised: List[Target] = []
    for target in targets:
        if target.group is None or target.group not in known:
            unrecognised.append(target)
            continue
        if target.phase not in position:
            raise Refused(
                "undeclared_phase",
                f"{target.name} is in phase {target.phase!r}, which is not one of "
                f"{', '.join(phases)}; it has no position in the dependency order",
            )
        recognised.append(target)

    recognised.sort(key=lambda item: (position[item.phase], item.name))
    return Review(
        ordered=recognised,
        unrecognised=sorted(unrecognised, key=lambda item: item.name),
        phrase_required=f"delete {len(recognised)} from {expect_account}",
    )


def confirm(typed: str, *, expected: str) -> None:
    """Require the exact phrase. Raises Refused on anything else.

    Compared exactly, after trimming surrounding whitespace only. Not case-insensitively and not
    loosely: the phrase exists to be read before it is typed, and any leniency makes it answerable from
    habit, which is the property being removed.
    """
    if str(typed).strip() != str(expected).strip():
        raise Refused(
            "not_confirmed",
            f"expected the phrase {expected!r}; a flag or a single letter cannot confirm this",
        )


def undo_hint(review_result: Review, *, restore_command: str = "") -> str:
    """The line to print before starting, so the operator has the recovery path in their scrollback.

    Before starting, not after failing: an operator who needs this is usually looking at a terminal
    where the useful part has already scrolled past.
    """
    parts = [f"about to destroy {review_result.count} target(s)"]
    if review_result.unrecognised:
        parts.append(
            f"leaving {len(review_result.unrecognised)} unrecognised target(s) alone: "
            + ", ".join(target.name for target in review_result.unrecognised)
        )
    parts.append(
        f"to undo: {restore_command}" if restore_command else "no undo path is recorded for this plan"
    )
    return "; ".join(parts)
