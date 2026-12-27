"""Bind each artifact to the step that produced it, in order, with cardinality.

Capability
    Verify that the artifacts observed after a run are exactly the ones its steps
    declared: each bound to a named step, in the declared order, at the declared
    count, with nothing unlisted.

Design problem
    Binding a record to ``{path: digest}`` proves the bytes and nothing about
    where they came from.  Three failures pass that check:

      * an artifact produced by the wrong step.  Two steps write to the same
        place -- a retry, a fan-out, a renamed stage -- and the digest is valid,
        so the record attests an artifact that answers a different question than
        the one it is filed under.
      * artifacts out of order.  A queue drains in a different sequence than the
        steps were declared, and a consumer that reads them positionally reads
        step three's output as step two's.  Every digest matches.
      * the wrong count.  A step declared to produce one file produced four, or
        the other three came from a previous run.  A per-path check cannot see a
        cardinality error, because each individual path is fine.

    And the fourth, which is why unlisted artifacts matter: a file present under
    the root that no step declared is either a leftover or evidence that a step
    did something undeclared.  A verification that only walks the declared list
    cannot see it, and "everything I expected is here" is the easiest clean
    verdict to produce by narrowing the expectation.

Shape
    StepSpec(name, position, artifacts, count)
    verify(specs, observed, *, strict_order=True) -> Report
    require_bound(specs, observed, *, strict_order=True) -> Report   (raises Unsatisfied on a defect)

    ``observed`` is a sequence of ``Produced(step, path, digest, sequence)`` --
    order as actually observed, so the ordering check has something to compare.

    A Report's verdict is FAIL on any defect and PASS when every declared step was checked and none
    failed.  No declared step is an InputError (EmptyInput), never a pass.

Deliberately not
    Does not hash or read files -- digests are supplied.  Does not fix an
    ordering.  Does not ignore an unlisted artifact.  Does not accept a step that
    declares no artifacts as satisfied by none: a step expected to produce nothing
    is declared with a count of zero, so the difference between "nothing expected"
    and "nothing declared" stays visible.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed as
    a queue-drift failure that every per-path digest check passed.
"""

from __future__ import annotations

from typing import Mapping, NamedTuple, Optional, Sequence, Tuple

from ground_rules.errors import DuplicateName, EmptyInput, InputError, Unsatisfied
from ground_rules.require import require_count, require_finite, require_sequence_not_str
from ground_rules.verdict import FAIL, from_counts

__all__ = ["WRONG_STEP", "OUT_OF_ORDER", "WRONG_COUNT", "UNLISTED", "MISSING", "DIGEST_MISMATCH", "VERDICT_OF",
           "StepSpec", "Produced", "Defect", "Report", "verify", "require_bound"]

WRONG_STEP = "wrong-step"
OUT_OF_ORDER = "out-of-order"
WRONG_COUNT = "wrong-count"
UNLISTED = "unlisted-artifact"
MISSING = "missing-artifact"
DIGEST_MISMATCH = "digest-mismatch"

VERDICT_OF = {WRONG_STEP: FAIL, OUT_OF_ORDER: FAIL, WRONG_COUNT: FAIL, UNLISTED: FAIL, MISSING: FAIL,
              DIGEST_MISMATCH: FAIL}


class StepSpec(NamedTuple):
    name: str
    position: int
    artifacts: Mapping[str, str]  # path -> expected digest
    count: Optional[int] = None  # None means "exactly the declared artifacts"

    @property
    def expected_count(self) -> int:
        return len(self.artifacts) if self.count is None else self.count


class Produced(NamedTuple):
    step: str
    path: str
    digest: str
    sequence: int  # the order in which it was actually observed


class Defect(NamedTuple):
    kind: str
    step: str
    path: str
    detail: str


class Report(NamedTuple):
    defects: Tuple[Defect, ...]
    bound: int
    steps: int = 0  # how many declared steps were checked; a Report built by hand without it is INCONCLUSIVE

    @property
    def verdict(self) -> str:
        # R74: count=0 steps with nothing observed pass; a declared count of zero is an explicit assertion.
        return from_counts(checked=self.steps, failed=len(self.defects))

    @property
    def ok(self) -> bool:
        return self.verdict == "pass"

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)


def _specs(items: object) -> Tuple[StepSpec, ...]:
    """The declared steps, each a StepSpec with usable fields; none declared is EmptyInput."""
    found = require_sequence_not_str(items, what="specs")
    if not found:
        raise EmptyInput(
            "no steps were declared; a binding check with no expectation passes on "
            "any set of artifacts"
        )
    for spec in found:
        if not isinstance(spec, StepSpec):
            raise InputError("specs must hold StepSpec values, not %s" % type(spec).__name__)
        if not isinstance(spec.name, str) or not spec.name:
            raise InputError("a step must have a name that is a non-empty string")
        if isinstance(spec.position, bool) or not isinstance(spec.position, int):
            raise InputError("step %r: position must be a whole number, not %r" % (spec.name, spec.position))
        if not isinstance(spec.artifacts, Mapping) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in spec.artifacts.items()):
            raise InputError("step %r: artifacts must map a path to an expected digest, both strings" % spec.name)
        if spec.count is not None:
            require_count(spec.count, what="count of step %r" % spec.name)
    return found


def _produced(items: object) -> Tuple[Produced, ...]:
    found = require_sequence_not_str(items, what="observed")
    for item in found:
        if not isinstance(item, Produced):
            raise InputError("observed must hold Produced values, not %s" % type(item).__name__)
        if not all(isinstance(value, str) for value in (item.step, item.path, item.digest)):
            raise InputError("an observed artifact's step, path and digest must be strings")
        require_finite(item.sequence, what="the sequence of observed %s" % item.path)
    return found


def verify(
    specs: Sequence[StepSpec],
    observed: Sequence[Produced],
    *,
    strict_order: bool = True,
) -> Report:
    """Check the observed artifacts against the step declarations."""
    specs = _specs(specs)
    observed = _produced(observed)
    if not isinstance(strict_order, bool):
        raise InputError("strict_order must be True or False, not %r" % (strict_order,))

    positions = [spec.position for spec in specs]
    if len(set(positions)) != len(positions):
        raise DuplicateName("two steps declare the same position",
                            names=[str(p) for p in dict.fromkeys(positions) if positions.count(p) > 1])

    by_name = {spec.name: spec for spec in specs}
    if len(by_name) != len(specs):
        names = [spec.name for spec in specs]
        raise DuplicateName("two steps declare the same name",
                            names=[n for n in dict.fromkeys(names) if names.count(n) > 1])

    defects = []
    bound = 0
    seen_per_step: dict = {spec.name: [] for spec in specs}

    for item in observed:
        spec = by_name.get(item.step)
        if spec is None:
            defects.append(
                Defect(
                    UNLISTED,
                    item.step,
                    item.path,
                    "attributed to a step that was never declared; this is either a "
                    "leftover or an undeclared action",
                )
            )
            continue

        if item.path not in spec.artifacts:
            # The path is real and the step is real, but the pairing is not.
            owner = next(
                (other.name for other in specs if item.path in other.artifacts), None
            )
            defects.append(
                Defect(
                    WRONG_STEP if owner else UNLISTED,
                    item.step,
                    item.path,
                    (
                        "declared by step %r and attributed to %r; the digest is valid "
                        "and answers a different question" % (owner, item.step)
                    )
                    if owner
                    else "no step declared this artifact",
                )
            )
            continue

        seen_per_step[spec.name].append(item)

        expected_digest = spec.artifacts[item.path]
        if expected_digest and item.digest != expected_digest:
            defects.append(
                Defect(
                    DIGEST_MISMATCH,
                    item.step,
                    item.path,
                    "expected %s, observed %s" % (expected_digest, item.digest),
                )
            )
            continue

        bound += 1

    for spec in specs:
        produced = seen_per_step[spec.name]
        if len(produced) != spec.expected_count:
            defects.append(
                Defect(
                    WRONG_COUNT,
                    spec.name,
                    "",
                    "declared %d artifact(s) and produced %d; a per-path check cannot "
                    "see this, because each individual path is fine"
                    % (spec.expected_count, len(produced)),
                )
            )

        for path in sorted(spec.artifacts):
            if not any(item.path == path for item in produced):
                defects.append(
                    Defect(MISSING, spec.name, path, "declared and not produced")
                )

    if strict_order:
        order_by_step = {spec.name: spec.position for spec in specs}
        last_position = None
        last_step = None
        for item in sorted(observed, key=lambda produced: produced.sequence):
            position = order_by_step.get(item.step)
            if position is None:
                continue
            if last_position is not None and position < last_position:
                defects.append(
                    Defect(
                        OUT_OF_ORDER,
                        item.step,
                        item.path,
                        "observed after step %r, which is declared later; a consumer "
                        "reading positionally reads one step's output as another's"
                        % last_step,
                    )
                )
            last_position = position
            last_step = item.step

    return Report(tuple(defects), bound, len(specs))


def require_bound(
    specs: Sequence[StepSpec],
    observed: Sequence[Produced],
    *,
    strict_order: bool = True,
) -> Report:
    """Raise unless every artifact is bound to its declared step, in order."""
    report = verify(specs, observed, strict_order=strict_order)
    if report.verdict != "pass":
        lines = "\n".join(
            "  [%s] %s%s: %s" % (d.kind, d.step, "/" + d.path if d.path else "", d.detail)
            for d in report.defects
        )
        raise Unsatisfied(
            "%d binding defect(s), %d artifact(s) correctly bound:\n%s"
            % (len(report.defects), report.bound, lines),
            verdict=report.verdict,
            result=report,
        )
    return report
