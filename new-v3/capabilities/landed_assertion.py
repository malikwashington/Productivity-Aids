"""Capability: confirm a write landed by reading the remote back, because a command that exited zero is
not evidence that anything arrived.

Design problem:
    An automated step writes somewhere it does not control -- pushes a branch, uploads an artifact,
    creates a record, posts a comment, updates a tag. The exit status is zero, so the script continues,
    and the next step assumes the write is there. Several ways it is not:

    - **The command succeeded locally and the remote refused.** A push to a protected branch, a hook that
      rejected it server-side, a quota that was full. Some tools report this on stderr with exit code 0,
      especially inside a wrapper.
    - **It went somewhere else.** A remote that points at a fork, a default branch that changed, a
      bucket resolved from a stale variable. The write succeeded perfectly, in the wrong place.
    - **It was overwritten before anything read it.** A concurrent run pushed after this one, so the ref
      exists and does not carry this run's content.
    - **The write was a no-op.** "Everything up-to-date" is success and also means nothing changed --
      which is correct for a retry and wrong when this run had something to say.

    The fix is not a better exit-code check. It is to read the remote back and compare it to what was
    sent: the ref resolves to *this* commit, the object has *this* digest, the record carries *this* id.
    Identity, not existence -- "the branch exists" is satisfied by someone else's branch.

    Two details make it hold. The read must go to the remote rather than to any local cache, since the
    local state is what was already believed. And "unchanged because it was already correct" has to be a
    distinct outcome from "landed", so an idempotent re-run is not reported as having published
    something.

Shape:
    LANDED / UNCHANGED / MISSING / DIVERGED
    Landing(outcome, expected, actual, reason)
      .ok
    confirm(expected, *, observed, previous=None) -> Landing
    confirm_all(expectations, *, observe) -> list[Landing]

Deliberately not:
    - It does not perform the write or the read. Both are tool-specific; this is the comparison, which is
      the part that gets skipped.
    - It does not retry. A DIVERGED result usually means another run won, and whether to retry or stop is
      the caller's.
    - It does not know about refs, digests or ids specifically. Any identity that can be compared for
      equality works, which is what makes one rule cover a push, an upload and a record creation.
    - It does not wait for eventual consistency. A store that needs a settle before the read is the
      caller's problem to bound -- `settle` covers it.

Evidence:
    Failure class 1 (something that did not happen reporting success). Drawn from a survey where a
    push-landed assertion survived two independent audits as a real gap -- a step that pushed and
    continued on exit status alone, in an estate that separately produced "a vendor patch step that is
    green whether or not it worked" and "a human keystroke recorded as a completed stage".
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, List, Mapping, NamedTuple, Optional

__all__ = ["LANDED", "UNCHANGED", "MISSING", "DIVERGED", "Landing", "confirm", "confirm_all"]

#: The remote carries exactly what was sent.
LANDED = "landed"
#: The remote already carried it before this run. An idempotent no-op, not a publication.
UNCHANGED = "unchanged"
#: Nothing is there. The write did not arrive.
MISSING = "missing"
#: Something is there and it is not this. Another run won, or the write went elsewhere.
DIVERGED = "diverged"


class Landing(NamedTuple):
    """What the remote actually says, compared with what was sent.

    `expected` and `actual` are identities -- a commit sha, a digest, a record id -- not contents. An
    identity comparison is what distinguishes "the branch exists" from "the branch is mine".
    """

    outcome: str
    expected: Any
    actual: Any
    reason: str

    @property
    def ok(self) -> bool:
        """LANDED or UNCHANGED. Both mean the remote is now correct; only one means this run put it there."""
        return self.outcome in (LANDED, UNCHANGED)

    @property
    def published(self) -> bool:
        """LANDED only -- this run is the one that changed the remote.

        Separate from `ok` because a step that reports "published" for an idempotent no-op makes every
        downstream notification and changelog entry a lie.
        """
        return self.outcome == LANDED


def confirm(expected: Any, *, observed: Any, previous: Optional[Any] = None) -> Landing:
    """Compare what the remote now holds against what was sent.

    `observed` is read back **from the remote**, not from a local cache -- the local state is what was
    already believed, so comparing against it proves nothing. None means nothing is there.

    `previous` is what the remote held before the write, when the caller knows it. Supplying it is what
    separates LANDED from UNCHANGED: without it, a write that was already correct reports as LANDED, and
    every notification downstream claims a publication that did not happen.

    Raises ValueError for an expected identity of None, since "nothing was sent" cannot be confirmed and
    is almost always an unset variable.
    """
    if expected is None:
        raise ValueError(
            "expected identity is None; there is nothing to confirm, which usually means the identity "
            "was never captured from the write"
        )

    if observed is None:
        return Landing(
            outcome=MISSING,
            expected=expected,
            actual=None,
            reason="the remote holds nothing; the write did not arrive",
        )

    if observed != expected:
        return Landing(
            outcome=DIVERGED,
            expected=expected,
            actual=observed,
            reason=(
                "the remote holds something else; another run won, or the write went somewhere other "
                "than the place being read"
            ),
        )

    if previous is not None and previous == expected:
        return Landing(
            outcome=UNCHANGED,
            expected=expected,
            actual=observed,
            reason="the remote already held this before the write; nothing was published",
        )

    return Landing(
        outcome=LANDED,
        expected=expected,
        actual=observed,
        reason="the remote carries exactly what was sent",
    )


def confirm_all(
    expectations: Mapping[str, Any],
    *,
    observe: Callable[[str], Any],
    previous: Optional[Mapping[str, Any]] = None,
) -> List[Landing]:
    """Confirm several writes, reading each back through `observe`.

    Iterates the expectations rather than whatever the remote lists, so a write that produced nothing at
    all is reported as MISSING instead of simply not appearing -- the same census rule that applies to
    any population.

    Returned in the order the expectations were given, because that is usually the order the writes
    happened and the first failure is the interesting one.
    """
    before = previous or {}
    return [
        confirm(expected, observed=observe(key), previous=before.get(key))
        for key, expected in expectations.items()
    ]


def unlanded(landings: Iterable[Landing]) -> List[Landing]:
    """Those that are not safely on the remote: MISSING and DIVERGED."""
    return [landing for landing in landings if not landing.ok]
