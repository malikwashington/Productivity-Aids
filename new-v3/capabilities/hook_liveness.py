"""Capability: a guard whose health signal is independent of the thing it guards, so a guard that
stopped running cannot report clean.

Design problem:
    A backstop -- a pre-commit hook, a policy gate, a nightly sweep, an alerting rule -- is installed to
    catch something. Its output when working correctly and its output when not installed at all are the
    same: nothing. So the two states are indistinguishable, and the second is indefinitely stable,
    because nothing ever prompts anyone to check.

    The ways a guard stops running are all mundane and all silent:

    - A fresh clone never ran the install step, so the hooks directory is empty.
    - The hook path was reconfigured, or a tool rewrote it.
    - The guard's own dependency is missing, so it exits non-zero early and the wrapper swallows it.
    - The rule's filter stopped matching after a rename, so it evaluates nothing.
    - It was disabled during an incident and never re-enabled.

    The one signal that is always available and always wrong to use is *the absence of findings from the
    guard*. A guard that finds nothing and a guard that is not there both produce silence, so silence
    cannot distinguish them. This is the same mistake as a backstop whose only health signal is the thing
    it backstops.

    What works is a heartbeat the guard emits because it *ran*, independent of what it found, plus a
    declared interval -- so "has not reported in" becomes expressible. Add the guard's identity and
    version to the heartbeat and a silently replaced or downgraded guard is visible too. And make the
    staleness check fail closed: a heartbeat that cannot be read is the same as one that is absent,
    because the thing being established is that the guard is demonstrably alive.

Shape:
    LIVE / STALE / NEVER / UNREADABLE
    Heartbeat(name, version, at, ran_checks)
    Health(state, name, age_seconds, reason)
      .ok
    check(heartbeat, *, now, max_age_seconds, expect_version=None) -> Health
    check_all(heartbeats, *, expected, now, max_age_seconds) -> list[Health]

Deliberately not:
    - It does not run the guard, store the heartbeat, or know where it lives. Writing and reading it are
      the caller's.
    - It does not infer liveness from findings. That is the failure; a heartbeat is emitted because the
      guard ran, not because it found something.
    - It does not alert. It returns the state; routing it is the caller's.
    - It does not verify the guard did its job correctly -- only that it ran. Correctness needs a canary,
      which is `blind_scanner`.

Evidence:
    Failure class 1 (something that did not run reporting success). Drawn from a survey listing "a
    backstop whose only health signal is the thing it backstops", "a safety layer that was never
    installed, reporting clean for months", "a required check that is a name with no file behind it", and
    "a safeguard asserted by grepping for its own name" -- four variants of the same silence, in one
    estate.
"""
from __future__ import annotations

from typing import Any, Iterable, List, Mapping, NamedTuple, Optional, Sequence

__all__ = ["LIVE", "STALE", "NEVER", "UNREADABLE", "Heartbeat", "Health", "check", "check_all"]

#: Reported within the declared interval.
LIVE = "live"
#: Reported, but too long ago. It ran once and has stopped.
STALE = "stale"
#: No heartbeat at all. It may never have been installed.
NEVER = "never"
#: A heartbeat exists but cannot be read or is malformed. Fails closed.
UNREADABLE = "unreadable"


class Heartbeat(NamedTuple):
    """Proof that a guard ran, emitted because it ran rather than because it found anything.

    `ran_checks` is how many subjects it examined this run. Zero is worth distinguishing from absent: a
    guard that runs and examines nothing is alive and useless, which is a third state the usual
    installed/not-installed pair cannot express.

    `version` makes a silently replaced or downgraded guard visible -- the heartbeat keeps arriving and
    the thing emitting it is not the thing that was reviewed.
    """

    name: str
    version: str
    at: float
    ran_checks: int = 0


class Health(NamedTuple):
    """One guard's state, with the reason spelled out for an alert that has to be actionable."""

    state: str
    name: str
    age_seconds: Optional[float]
    reason: str

    @property
    def ok(self) -> bool:
        """True only for LIVE. STALE, NEVER and UNREADABLE are all 'not demonstrably alive'."""
        return self.state == LIVE


def check(
    heartbeat: Optional[Heartbeat],
    *,
    now: float,
    max_age_seconds: float,
    expect_version: Optional[str] = None,
    name: str = "",
) -> Health:
    """Judge one guard's liveness from its heartbeat.

    `heartbeat` of None means nothing was found, which is NEVER -- the state that covers "was never
    installed", and the one the absence-of-findings signal can never detect.

    `max_age_seconds` is the declared interval plus whatever slack the schedule needs. It is required:
    without a declared interval, "has not reported in" cannot be expressed, which is the whole problem.

    `expect_version` catches a guard that is still emitting heartbeats and is no longer the guard that
    was reviewed. Mismatch is UNREADABLE rather than STALE, because the heartbeat is current and the
    thing behind it is unknown.

    A heartbeat timestamped in the future is UNREADABLE: a clock that far wrong means the age cannot be
    trusted in either direction, and treating it as live is the permissive reading.
    """
    if max_age_seconds <= 0:
        raise ValueError(
            f"max_age_seconds must be positive, got {max_age_seconds}; without a declared interval, "
            "'has not reported in' cannot be expressed"
        )

    if heartbeat is None:
        return Health(
            state=NEVER,
            name=name,
            age_seconds=None,
            reason="no heartbeat; the guard may never have been installed",
        )

    if not str(heartbeat.name).strip() or not str(heartbeat.version).strip():
        return Health(
            state=UNREADABLE,
            name=heartbeat.name or name,
            age_seconds=None,
            reason="the heartbeat carries no name or no version, so what ran is unknown",
        )

    age = now - heartbeat.at
    if age < 0:
        return Health(
            state=UNREADABLE,
            name=heartbeat.name,
            age_seconds=age,
            reason=(
                f"the heartbeat is {abs(age):.0f}s in the future; the age cannot be trusted in "
                "either direction"
            ),
        )

    if expect_version is not None and heartbeat.version != expect_version:
        return Health(
            state=UNREADABLE,
            name=heartbeat.name,
            age_seconds=age,
            reason=(
                f"version {heartbeat.version!r} is not the expected {expect_version!r}; something "
                "else is emitting this heartbeat"
            ),
        )

    if age > max_age_seconds:
        return Health(
            state=STALE,
            name=heartbeat.name,
            age_seconds=age,
            reason=f"last ran {age:.0f}s ago, interval is {max_age_seconds:.0f}s",
        )

    return Health(
        state=LIVE,
        name=heartbeat.name,
        age_seconds=age,
        reason=f"ran {age:.0f}s ago, examining {heartbeat.ran_checks} subject(s)",
    )


def check_all(
    heartbeats: Mapping[str, Optional[Heartbeat]],
    *,
    expected: Sequence[str],
    now: float,
    max_age_seconds: float,
) -> List[Health]:
    """Judge every expected guard, including the ones that reported nothing at all.

    `expected` is the declared set of guards. Iterating it rather than the heartbeats is the point: a
    guard that was never installed has no heartbeat, so iterating what arrived would skip exactly the
    case that matters. This is the census rule applied to liveness.

    Returned sorted by name, so a dashboard is stable.
    """
    return sorted(
        (
            check(
                heartbeats.get(name),
                now=now,
                max_age_seconds=max_age_seconds,
                name=name,
            )
            for name in expected
        ),
        key=lambda health: health.name,
    )
