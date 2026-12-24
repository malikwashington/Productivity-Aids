"""Capability: escalate through fallbacks until the goal state is OBSERVED, and report which rung
achieved it -- so reaching the goal only by a last resort is visible rather than silent.

Design problem:
    A fallback ladder tries the clean way, then a workaround, then a last resort. Written the obvious
    way it has two defects, and they compound.

    - **The attempt's own completion is treated as the verdict.** If an attempt returns without
      raising, the ladder stops and reports success. But "the call returned" is not "the goal is
      true": the call may have been a no-op, may have acted on the wrong object, may have had its
      exception swallowed by a helper two frames down. Only re-reading the state answers the
      question, and that read has to be the sole thing that ends the ladder. An attempt's exception
      is not the verdict either -- a rung may legitimately fail and the next one succeed, and a rung
      may *raise* and still have achieved the goal.
    - **A goal reached by the last resort looks identical to a clean pass.** This is the expensive
      one. The ladder exists because the first rung sometimes fails; once it fails *always*, every
      run quietly uses the workaround, the success rate stays at 100%, and nothing reports that the
      primary path is dead. It surfaces months later when the last resort also breaks and there is
      nothing underneath. Declaring which rung is the last acceptable one makes the degradation an
      event instead of a silence.

    There is a third thing the obvious version omits: a settle step between acting and checking.
    Many goals become true asynchronously -- a write propagates, a cache invalidates, a UI
    re-renders -- so a check run immediately reads the old state and the ladder escalates past a rung
    that actually worked. Settling is injected rather than a sleep, because the right wait is
    domain-specific and a sleep hard-coded here would be wrong everywhere.

Shape:
    NotVerified                                   -- carries .attempted and .degraded
    ALREADY                                       -- the goal was already true
    escalate(check, rungs, *, settle=None, strict_rung=None) -> str

    check() -> bool             : observes the goal. The only thing that ends the ladder.
    rungs: [(name, action)]     : tried in order, best first.

Deliberately not:
    - It does not decide what the postcondition is. `check` is the caller's, and it must read the
      world rather than a variable the action set.
    - It does not retry a rung, schedule, or back off. One attempt per rung; repetition belongs to the
      caller's retry policy, which has different inputs.
    - It does not log. It returns the rung that worked and raises with the ones that did not, so the
      caller records it with its own correlation id.
    - It does not treat an attempt's exception as information. Deliberately: a swallowed exception is
      how the original bug hides, and inspecting it would reintroduce "the attempt said it worked".

Evidence:
    Failure class 1 (something that did not happen reporting success). Drawn from a survey of a UI
    automation estate where a fallback ladder "logs success when an attempt completes", so it cannot
    distinguish a working path from a swallowed exception, and where a goal reached only by a
    last-resort rung was indistinguishable from a clean pass -- in a suite whose overall verdict was
    already "the script reached the end", not "the application was right".
"""
from __future__ import annotations

from typing import Callable, Iterable, List, Optional, Sequence, Tuple

__all__ = ["NotVerified", "ALREADY", "escalate"]

#: Returned when the goal was already true before any rung was tried. Distinct from a rung's name so
#: a caller can tell "nothing needed doing" from "the first rung fixed it" -- they have different
#: meanings for whether the primary path works.
ALREADY = "already"


class NotVerified(Exception):
    """The goal state was never observed, or was reached only past the acceptable rung.

    Callers must not treat this as success. `.attempted` lists the rungs tried in order, and
    `.degraded` is True when the goal *was* reached but only by a rung beyond `strict_rung` -- which
    is a working outcome that still has to fail, because a silently degraded path is the failure.
    """

    def __init__(self, message: str, attempted: Sequence[str], degraded: bool = False) -> None:
        self.attempted = list(attempted)
        self.degraded = degraded
        super().__init__(message)


def escalate(
    check: Callable[[], bool],
    rungs: Iterable[Tuple[str, Callable[[], None]]],
    *,
    settle: Optional[Callable[[], None]] = None,
    strict_rung: Optional[str] = None,
) -> str:
    """Try each rung until `check()` observes the goal. Return the name of the rung that achieved it.

    `rungs` are ordered best first. After each attempt, `settle` runs (if given) and then `check` is
    consulted -- and only `check` decides. An attempt that raises is not a failure of the ladder; an
    attempt that returns cleanly is not a success.

    `strict_rung` names the last rung whose use is acceptable without a fuss. If the goal is reached
    by a rung *after* it, NotVerified is raised with `.degraded` set: the goal is true, and the
    primary path is dead, and the second fact is the one that needs attention. Pass None to accept
    any rung.

    Raises NotVerified when no rung achieves the goal. Raises ValueError for an empty rung list, for
    duplicate rung names, or for a `strict_rung` that is not among them -- a strictness setting
    naming a rung that does not exist silently accepts everything.
    """
    ladder: List[Tuple[str, Callable[[], None]]] = list(rungs)
    if not ladder:
        raise ValueError("escalate needs at least one rung")
    names = [name for name, _ in ladder]
    if len(set(names)) != len(names):
        raise ValueError(f"rung names must be unique, got: {names}")
    if strict_rung is not None and strict_rung not in names:
        raise ValueError(
            f"strict_rung {strict_rung!r} is not one of the rungs {names}; a strictness setting "
            "naming a rung that does not exist accepts every rung silently"
        )

    if check():
        return ALREADY

    limit = names.index(strict_rung) if strict_rung is not None else None
    attempted: List[str] = []

    for position, (name, action) in enumerate(ladder):
        try:
            action()
        except Exception:  # noqa: BLE001 - an attempt may legitimately fail; only check() decides
            pass
        if settle is not None:
            settle()
        attempted.append(name)

        if check():
            if limit is not None and position > limit:
                raise NotVerified(
                    f"goal reached, but only via rung {name!r}, past the acceptable rung "
                    f"{strict_rung!r}; the primary path is not working",
                    attempted,
                    degraded=True,
                )
            return name

    raise NotVerified(
        f"goal not observed after trying every rung ({', '.join(attempted)})", attempted
    )
