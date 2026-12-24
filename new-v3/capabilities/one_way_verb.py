"""A one-way step needs a larger quorum, and is withheld by name rather than dropped.

Capability
    Mark each step of a plan reversible or one-way, require a larger evidence
    quorum for the one-way steps, and when the quorum is short, *withhold* the
    step by name -- leaving the subject explicitly incomplete -- rather than
    dropping it silently.  Gates are re-checked at execution time after a cooling
    window.

Design problem
    Plans mix reversible and irreversible steps, and treating them alike is wrong
    in both directions: requiring heavy approval for a reversible step makes the
    process unusable, and permitting an irreversible one on the same evidence as
    a reversible one makes it dangerous.

    Once the distinction exists, two failures follow:

      * a step that does not meet its bar is *dropped*.  The plan then executes
        the rest and reports success, and the subject is in a state nobody
        designed -- partially migrated, partially deleted -- with no record of the
        part that did not run.  A withheld step has to be named and the subject
        marked incomplete, so the gap is a fact rather than an absence.
      * the gates are checked when the plan is *built*.  A plan approved on
        Monday and executed on Thursday was approved against Monday's world.  For
        a one-way step that gap is the whole risk, so the gates are re-checked at
        execution time, after a cooling window that exists to make the re-check
        meaningful.

Shape
    Step(name, one_way, quorum_required)
    adjudicate(steps, *, evidence, now, approved_at,
               cooling_seconds) -> Plan

    ``evidence`` maps a step name to the number of independent attestations.
    A Plan carries executable steps, withheld steps with reasons, and whether the
    subject will be left incomplete.

Deliberately not
    Does not execute anything.  Does not drop a step.  Does not sample a clock.
    Does not let a reversible step's quorum apply to a one-way one.  Does not
    decide what counts as one attestation -- the caller counts, because what is
    independent is domain knowledge.

Evidence
    Failure class 4 (destroying human work) and class 3.  Observed where a plan
    silently omitted the steps that failed their checks and reported the run as
    complete.
"""

from __future__ import annotations

from typing import Mapping, NamedTuple, Sequence, Tuple

WITHHELD_QUORUM = "withheld-short-quorum"
WITHHELD_STALE = "withheld-stale-approval"
WITHHELD_UNGATED = "withheld-no-evidence"

DEFAULT_REVERSIBLE_QUORUM = 1
DEFAULT_ONE_WAY_QUORUM = 2


class Step(NamedTuple):
    name: str
    one_way: bool
    quorum_required: int = 0  # 0 means "use the default for this class"

    @property
    def required(self) -> int:
        if self.quorum_required:
            return self.quorum_required
        return DEFAULT_ONE_WAY_QUORUM if self.one_way else DEFAULT_REVERSIBLE_QUORUM


class Withheld(NamedTuple):
    kind: str
    step: str
    detail: str


class Plan(NamedTuple):
    executable: Tuple[str, ...]
    withheld: Tuple[Withheld, ...]

    @property
    def subject_incomplete(self) -> bool:
        """True when the subject will be left in a state nobody designed."""
        return bool(self.withheld)

    def describe(self) -> str:
        line = "%d step(s) executable, %d withheld" % (
            len(self.executable),
            len(self.withheld),
        )
        if self.withheld:
            line += " (%s); the subject will be left INCOMPLETE" % ", ".join(
                w.step for w in self.withheld
            )
        return line


def validate(steps: Sequence[Step]) -> None:
    """Raise on a step declaration that undermines the distinction."""
    seen = set()
    for step in steps:
        if not step.name:
            raise ValueError("every step must be named")
        if step.name in seen:
            raise ValueError("step %r is declared more than once" % step.name)
        seen.add(step.name)
        if step.quorum_required < 0:
            raise ValueError("step %r declares a negative quorum" % step.name)
        if step.one_way and step.required < DEFAULT_ONE_WAY_QUORUM:
            raise ValueError(
                "one-way step %r requires a quorum of %d, below the %d required of its "
                "class; permitting an irreversible step on a reversible step's evidence "
                "is the defect this distinction exists to prevent"
                % (step.name, step.required, DEFAULT_ONE_WAY_QUORUM)
            )


def adjudicate(
    steps: Sequence[Step],
    *,
    evidence: Mapping[str, int],
    now: float,
    approved_at: float,
    cooling_seconds: float = 0.0,
    max_approval_age_seconds: float = float("inf"),
) -> Plan:
    """Decide which steps may execute now.

    The gates are re-checked here, at execution time, because a plan approved
    earlier was approved against an earlier world -- and for a one-way step that
    gap is the whole risk.
    """
    validate(steps)
    if cooling_seconds < 0:
        raise ValueError("the cooling window must not be negative")

    age = now - approved_at
    executable = []
    withheld = []

    for step in steps:
        attestations = evidence.get(step.name)

        if attestations is None:
            withheld.append(
                Withheld(
                    WITHHELD_UNGATED,
                    step.name,
                    "no evidence was supplied for this step; absent evidence is not "
                    "sufficient evidence",
                )
            )
            continue

        if step.one_way and age < cooling_seconds:
            withheld.append(
                Withheld(
                    WITHHELD_STALE,
                    step.name,
                    "one-way, and only %.0fs of the %.0fs cooling window has passed; "
                    "the window exists to make this re-check meaningful"
                    % (age, cooling_seconds),
                )
            )
            continue

        if step.one_way and age > max_approval_age_seconds:
            withheld.append(
                Withheld(
                    WITHHELD_STALE,
                    step.name,
                    "one-way, and its approval is %.0fs old against a limit of %.0fs; "
                    "it was approved against a different world"
                    % (age, max_approval_age_seconds),
                )
            )
            continue

        if attestations < step.required:
            withheld.append(
                Withheld(
                    WITHHELD_QUORUM,
                    step.name,
                    "%s step with %d of %d required attestation(s); withheld by name "
                    "rather than dropped, so the gap is a fact rather than an absence"
                    % ("one-way" if step.one_way else "reversible", attestations, step.required),
                )
            )
            continue

        executable.append(step.name)

    return Plan(tuple(executable), tuple(withheld))
