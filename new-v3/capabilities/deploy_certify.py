"""Certify a deployment from the live object's own settled state, not an exit code.

Capability
    Decide whether a deployment may be certified: the live object must hold a
    terminal-good state continuously for a settle window, must report a
    last-change time at or after a clock taken before submission, and must carry
    at least one non-scaffolding element.

Design problem
    A deploy command exits zero and the deployment is declared done.  The exit
    code describes the *submission*, not the result, and the gap between the two
    holds every interesting failure: the submission was accepted and the rollout
    stalled; it succeeded and was immediately rolled back; it succeeded against
    the previous revision because the new one never uploaded.

    Polling the live object is the obvious fix and has three failure modes of its
    own, each of which produces a confident pass:

      * reading a good state once.  A rollout passes through good states on its
        way to failing, so a single sample is a coin toss.  The state has to hold
        continuously, and *any* transition restarts the clock -- including a
        transition from good to good, which usually means a new attempt began.
      * accepting a good state that predates this run.  The object was already
        healthy, and it is still the old one.  A clock written before submission
        plus a last-change time at or after it is what distinguishes "this run
        changed it" from "it was fine already".
      * accepting an empty object.  A deployment that created only scaffolding is
        structurally valid, verifies, and serves nothing.

    And an unreadable state must keep polling rather than certifying or failing:
    it is the absence of an observation.

Shape
    Observation(state, last_change_at, element_count, scaffolding_only)
    certify(observations, *, submitted_at, settle_seconds, deadline_seconds,
            terminal_good, allow_unchanged=False) -> Certification

Deliberately not
    Does not poll, sleep, or call anything -- it folds observations the caller
    gathered.  Does not sample a clock.  Does not certify on an unreadable state.
    Does not allow an unchanged object unless the caller names it, and then says
    so in the reason.

Evidence
    Failure class 3 (evidence that does not describe what shipped) and class 6.
    Observed where a successful exit code certified a deployment whose live
    object had not changed in weeks.
"""

from __future__ import annotations

from typing import NamedTuple, Optional, Sequence

CERTIFIED = "certified"
NOT_SETTLED = "not-settled"
UNCHANGED = "unchanged"
EMPTY = "empty"
FAILED = "failed"
TIMED_OUT = "timed-out"
UNREADABLE = "unreadable"

POLL_SECONDS = 15.0
DEFAULT_SETTLE_SECONDS = 90.0
DEFAULT_DEADLINE_SECONDS = 1020.0


class Observation(NamedTuple):
    at: float
    state: Optional[str]  # None means unreadable
    last_change_at: Optional[float] = None
    element_count: int = 0
    scaffolding_only: bool = False


class Certification(NamedTuple):
    status: str
    settled_for: float
    observations: int
    reason: str

    @property
    def ok(self) -> bool:
        return self.status == CERTIFIED


def certify(
    observations: Sequence[Observation],
    *,
    submitted_at: float,
    terminal_good: Sequence[str],
    settle_seconds: float = DEFAULT_SETTLE_SECONDS,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
    terminal_bad: Sequence[str] = (),
    allow_unchanged: bool = False,
) -> Certification:
    """Fold a poll sequence into a certification verdict.

    ``submitted_at`` is the clock taken *before* submission.  A last-change time
    before it means the live object is the one that was already there.
    """
    if not terminal_good:
        raise ValueError("at least one terminal-good state must be named")
    if settle_seconds <= 0:
        raise ValueError("the settle window must be positive")
    if deadline_seconds <= settle_seconds:
        raise ValueError(
            "the deadline (%r) must exceed the settle window (%r), or the state can "
            "never hold long enough" % (deadline_seconds, settle_seconds)
        )
    if not observations:
        return Certification(
            NOT_SETTLED, 0.0, 0, "no observations; nothing was watched, so nothing is certified"
        )

    good = frozenset(terminal_good)
    bad = frozenset(terminal_bad)

    settle_start: Optional[float] = None
    previous_state: Optional[str] = None
    last_at = observations[0].at

    for observation in observations:
        last_at = observation.at

        if observation.state is None:
            # The absence of an observation, not a bad one.  Keep polling: the
            # settle clock restarts because continuity was broken.
            settle_start = None
            previous_state = None
            continue

        if observation.state in bad:
            return Certification(
                FAILED,
                0.0,
                len(observations),
                "the live object reported terminal state %r" % observation.state,
            )

        if observation.state not in good:
            settle_start = None
            previous_state = observation.state
            continue

        if previous_state != observation.state or settle_start is None:
            # Any transition restarts the clock, including good-to-good, which
            # usually means a new attempt began.
            settle_start = observation.at
        previous_state = observation.state

        held = observation.at - settle_start
        if held < settle_seconds:
            continue

        if observation.element_count <= 0 or observation.scaffolding_only:
            return Certification(
                EMPTY,
                held,
                len(observations),
                "the object held %r for %.0fs and carries no non-scaffolding element; "
                "it is structurally valid and serves nothing"
                % (observation.state, held),
            )

        if observation.last_change_at is None or observation.last_change_at < submitted_at:
            if not allow_unchanged:
                return Certification(
                    UNCHANGED,
                    held,
                    len(observations),
                    "the object is healthy and its last change (%s) predates this "
                    "submission (%.0f); it was fine already, and this run has not been "
                    "shown to have changed anything"
                    % (
                        "never recorded"
                        if observation.last_change_at is None
                        else "%.0f" % observation.last_change_at,
                        submitted_at,
                    ),
                )
            return Certification(
                CERTIFIED,
                held,
                len(observations),
                "certified with allow_unchanged: the object is healthy and this run "
                "was NOT shown to have changed it",
            )

        return Certification(
            CERTIFIED,
            held,
            len(observations),
            "held %r continuously for %.0fs, changed at %.0f after submission at %.0f, "
            "with %d element(s)"
            % (
                observation.state,
                held,
                observation.last_change_at,
                submitted_at,
                observation.element_count,
            ),
        )

    elapsed = last_at - submitted_at
    if elapsed >= deadline_seconds:
        return Certification(
            TIMED_OUT,
            0.0,
            len(observations),
            "the state never held %.0fs within the %.0fs deadline"
            % (settle_seconds, deadline_seconds),
        )

    if all(observation.state is None for observation in observations):
        return Certification(
            UNREADABLE,
            0.0,
            len(observations),
            "every observation was unreadable; that is the absence of an observation, "
            "and it can never certify",
        )

    return Certification(
        NOT_SETTLED,
        0.0,
        len(observations),
        "the state has not yet held %.0fs; keep polling" % settle_seconds,
    )
