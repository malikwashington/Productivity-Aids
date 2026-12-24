"""Cut over in three stages -- off, parity, on -- where parity lets the old path decide.

Capability
    Run a replacement behind a three-stage switch: off runs the old path only;
    parity runs both, lets the *old* one decide, and records every disagreement
    including an exception from the new side; on runs the new path and raises
    rather than falling back.  An unbuilt stage raises at parse time.

Design problem
    A binary cutover has one intermediate state, and it is the dangerous one: new
    path with silent fallback to old.  It looks like caution and behaves like
    nothing -- the new path's failures are absorbed, so it is never observed
    failing, and the switch is flipped on the strength of an absence of evidence.

    Three stages fix it only if each one is exact about who decides:

      * parity must let the **old** path decide.  If the new one decides, parity
        is just "on" with extra logging, and a disagreement has already shipped.
      * a new-side *exception* is a disagreement, not an absence of one.  Catching
        it and comparing nothing is how parity reports zero mismatches over a path
        that threw on every call.
      * ``on`` must raise.  A fallback at ``on`` means the cutover never happened,
        and nobody can tell from the outside.

    Two further rules come from the failure modes of the switch itself: an
    undefined stage must raise at parse time -- resolving it to ``off`` means a
    typo silently disables the whole mechanism -- and an inner flag set to ``on``
    inside a ``parity`` pass must be downgraded with the reason recorded, because
    a flag that out-ranks the pass containing it makes the pass a lie.

Shape
    STAGES = (OFF, PARITY, ON)
    parse_stage(value, *, built) -> str
    run(stage, *, old, new, record) -> result
    resolve_inner(outer, inner) -> (stage, note)

Deliberately not
    Does not choose the stage or persist it.  Does not compare results itself
    beyond equality -- a caller needing tolerance supplies a comparer.  Does not
    swallow an exception at ``on``.  Does not record anything itself; the recorder
    is injected so the disagreement reaches wherever the caller keeps evidence.

Evidence
    Failure class 2 (a bound that does not bind) and class 1.  Sighted five
    independent times, against flag evaluation that resolved an undefined flag to
    off -- the exact opposite of raising.
"""

from __future__ import annotations

from typing import Any, Callable, NamedTuple, Optional, Sequence, Tuple

OFF = "off"
PARITY = "parity"
ON = "on"

STAGES: Tuple[str, ...] = (OFF, PARITY, ON)

# The stated release order: each step is earned by the one before it.
RELEASE_ORDER = (
    "off",
    "parity with zero mismatches in a non-production environment",
    "parity with zero mismatches in production",
    "on",
)


class Disagreement(NamedTuple):
    stage: str
    old_result: Any
    new_result: Any
    error: Optional[str]
    detail: str


class UnbuiltStage(ValueError):
    """A stage was named that this deployment does not implement."""


def parse_stage(value: str, *, built: Sequence[str] = STAGES) -> str:
    """Resolve a stage name, raising on anything unbuilt.

    Resolving an unknown stage to ``off`` means a typo silently disables the
    mechanism, so this raises and names the alternatives.
    """
    token = (value or "").strip().lower()
    if token not in STAGES:
        raise UnbuiltStage(
            "%r is not a stage; expected one of %s. An unrecognised stage raises "
            "rather than resolving to %r, because a typo must not silently disable "
            "the mechanism" % (value, ", ".join(STAGES), OFF)
        )
    if token not in built:
        raise UnbuiltStage(
            "stage %r is not built in this deployment; the built stages are %s"
            % (token, ", ".join(built))
        )
    return token


def resolve_inner(outer: str, inner: str) -> Tuple[str, Optional[str]]:
    """Resolve an inner flag against the pass that contains it.

    An inner ``on`` inside a ``parity`` outer pass is downgraded to ``parity``
    with the reason recorded: a flag must not out-rank the pass containing it, or
    the pass is a lie about what ran.
    """
    outer_stage = parse_stage(outer)
    inner_stage = parse_stage(inner)

    if STAGES.index(inner_stage) > STAGES.index(outer_stage):
        return outer_stage, (
            "inner stage %r downgraded to %r: a flag must not out-rank the pass that "
            "contains it" % (inner_stage, outer_stage)
        )
    return inner_stage, None


def run(
    stage: str,
    *,
    old: Callable[[], Any],
    new: Callable[[], Any],
    record: Callable[[Disagreement], None],
    compare: Optional[Callable[[Any, Any], bool]] = None,
) -> Any:
    """Run the appropriate path(s) for ``stage`` and return the deciding result."""
    resolved = parse_stage(stage)
    same = compare or (lambda a, b: a == b)

    if resolved == OFF:
        return old()

    if resolved == ON:
        # No fallback: a fallback here means the cutover never happened and
        # nobody outside can tell.
        return new()

    old_result = old()
    try:
        new_result = new()
    except Exception as exc:  # noqa: BLE001 -- an exception IS the disagreement
        record(
            Disagreement(
                resolved,
                old_result,
                None,
                "%s: %s" % (type(exc).__name__, exc),
                "the new path raised; that is a disagreement, not an absence of one, "
                "and counting it as neither is how parity reports zero mismatches "
                "over a path that throws on every call",
            )
        )
        return old_result

    if not same(old_result, new_result):
        record(
            Disagreement(
                resolved,
                old_result,
                new_result,
                None,
                "the paths disagree; the old path decides while in parity",
            )
        )

    return old_result


def next_stage(stage: str) -> Optional[str]:
    """The stage after this one, or None at the end."""
    resolved = parse_stage(stage)
    index = STAGES.index(resolved)
    return STAGES[index + 1] if index + 1 < len(STAGES) else None
