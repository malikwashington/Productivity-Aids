"""Capability: decide whether a dependent step may run, when its dependency may have SUCCEEDED,
FAILED, or been deliberately SKIPPED -- and never report a pipeline green because a step was skipped.

Design problem:
    A pipeline with optional stages -- deploy only the components in scope, run the migration only if
    there is one, publish only on a tagged build -- has three outcomes per step, not two. The third,
    "skipped because it was not in scope", is not a success and not a failure, and every orchestrator
    expresses it badly enough that the same two bugs appear in every pipeline that has one.

    - **The dependent step never runs.** The default dependency rule is "run if the dependency
      succeeded", and a skipped step did not succeed, so everything behind an out-of-scope stage is
      skipped too. A deploy scoped to just the bundles silently deploys nothing, and reports success
      for doing it. The usual fix is to add the orchestrator's "run regardless" escape --
      `always()`, `when: always`, `continue-on-error` -- which leads directly to:
    - **The dependent step runs after a failure.** "Run regardless" means regardless of failure as
      well, so the publish step runs on top of a build that did not happen. This is strictly worse
      than the first bug, because the first one does nothing and the second one ships something.

    The correct rule is neither: run when every dependency either succeeded or was skipped, and not
    when any of them failed. It is one line and almost nobody writes it, because the two wrong
    versions are each one word shorter.

    The second half is the summary. A pipeline whose gate job passed and whose deploy job was skipped
    has a green tick on every job that ran, so the run is green -- and a human reading the badge
    concludes a deploy happened. A final step therefore has to re-derive the verdict from all the
    outcomes and say what actually ran, distinguishing "nothing failed" from "the thing you asked for
    happened". `required` is how a caller names the steps whose skipping is itself a failure.

Shape:
    SUCCESS / SKIPPED / FAILED / CANCELLED
    may_run(dependencies) -> bool
    Rollup(verdict, ran, skipped, failed, missing_required)
    roll_up(outcomes, *, required=()) -> Rollup
    summarise(outcomes, *, required=()) -> str

Deliberately not:
    - It does not run anything or know an orchestrator. It is the predicate and the rollup, usable
      from a workflow step, a shell gate, or a test.
    - It does not decide which steps are required. A step whose skipping matters is a property of what
      the operator asked for, which this cannot see.
    - It does not distinguish why something was skipped. Out-of-scope and gated-out are the same fact
      downstream: the work did not happen and nothing is wrong.
    - It does not retry or recover. A failed dependency blocks; what to do about it is the caller's.

Evidence:
    Failure class 1 (a pipeline reporting success for work it did not do). Drawn from a deployment
    workflow whose second stage runs on
    `always() && (needs.first.result == 'success' || needs.first.result == 'skipped')`, and whose
    final summary job re-derives the verdict from every stage's result and exits non-zero itself
    rather than trusting the per-job ticks.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Mapping, NamedTuple, Sequence

__all__ = [
    "SUCCESS",
    "SKIPPED",
    "FAILED",
    "CANCELLED",
    "OUTCOMES",
    "Rollup",
    "may_run",
    "roll_up",
    "summarise",
]

SUCCESS = "success"
#: Deliberately not run: out of scope, gated out, nothing to do. Not a pass and not a failure.
SKIPPED = "skipped"
FAILED = "failed"
#: Interrupted. Treated as failure for gating, because what it did is unknown -- and an unknown
#: partial effect is exactly the thing a dependent step must not build on.
CANCELLED = "cancelled"

OUTCOMES = (SUCCESS, SKIPPED, FAILED, CANCELLED)

_BLOCKING = frozenset({FAILED, CANCELLED})


def may_run(dependencies: Iterable[str]) -> bool:
    """Whether a step whose dependencies ended in these outcomes may run.

    True when every dependency succeeded or was skipped; False when any failed or was cancelled. A
    step with no dependencies may run.

    This is the rule both common shortcuts get wrong: "only if succeeded" blocks on a skip, and "run
    regardless" proceeds after a failure.

    Raises ValueError on an outcome outside the vocabulary, so an orchestrator's extra state -- or a
    typo -- cannot fall through to "may run".
    """
    outcomes = list(dependencies)
    unknown = sorted({outcome for outcome in outcomes if outcome not in OUTCOMES})
    if unknown:
        raise ValueError(
            f"unknown outcome(s): {', '.join(unknown)}; expected one of {', '.join(OUTCOMES)}"
        )
    return not any(outcome in _BLOCKING for outcome in outcomes)


class Rollup(NamedTuple):
    """The pipeline's real verdict, and what actually happened underneath it.

    `missing_required` is the group that makes this worth having: steps the caller declared essential
    that were skipped. Nothing failed, every tick is green, and the work did not happen.
    """

    verdict: str
    ran: List[str]
    skipped: List[str]
    failed: List[str]
    missing_required: List[str]

    @property
    def ok(self) -> bool:
        return self.verdict == SUCCESS


def roll_up(outcomes: Mapping[str, str], *, required: Sequence[str] = ()) -> Rollup:
    """Derive one verdict from every step's outcome.

        any failed or cancelled        -> FAILED
        a required step was skipped    -> FAILED (nothing broke; the work did not happen)
        nothing ran at all             -> SKIPPED
        otherwise                      -> SUCCESS

    "Nothing ran at all" is SKIPPED rather than SUCCESS deliberately: a run that did nothing has not
    demonstrated anything, and reporting it as a success is how an empty pipeline passes for months.

    Raises ValueError for an unknown outcome, or for a `required` step absent from `outcomes` -- a
    step that was declared essential and never even reported is the most serious version of this bug,
    not something to score as skipped.
    """
    unknown = sorted({value for value in outcomes.values() if value not in OUTCOMES})
    if unknown:
        raise ValueError(
            f"unknown outcome(s): {', '.join(unknown)}; expected one of {', '.join(OUTCOMES)}"
        )
    unreported = sorted(name for name in required if name not in outcomes)
    if unreported:
        raise ValueError(
            f"required step(s) {', '.join(unreported)} reported no outcome at all; "
            "a declared step that never ran cannot be scored"
        )

    ran = sorted(name for name, value in outcomes.items() if value == SUCCESS)
    skipped = sorted(name for name, value in outcomes.items() if value == SKIPPED)
    failed = sorted(name for name, value in outcomes.items() if value in _BLOCKING)
    missing = sorted(name for name in required if outcomes[name] == SKIPPED)

    if failed:
        verdict = FAILED
    elif missing:
        verdict = FAILED
    elif not ran:
        verdict = SKIPPED
    else:
        verdict = SUCCESS

    return Rollup(
        verdict=verdict, ran=ran, skipped=skipped, failed=failed, missing_required=missing
    )


def summarise(outcomes: Mapping[str, str], *, required: Sequence[str] = ()) -> str:
    """A human-readable summary line naming what ran, what was skipped and what failed.

    Printed by the final step so a reader learns what happened rather than inferring it from a badge.
    The skipped list is named, not just counted, because "which stage was skipped" is the first
    question anyone asks.
    """
    result = roll_up(outcomes, required=required)
    parts = [f"verdict: {result.verdict}"]
    for label, names in (
        ("ran", result.ran),
        ("skipped", result.skipped),
        ("failed", result.failed),
    ):
        if names:
            parts.append(f"{label}: {', '.join(names)}")
    if result.missing_required:
        parts.append(f"required but skipped: {', '.join(result.missing_required)}")
    return "; ".join(parts)
