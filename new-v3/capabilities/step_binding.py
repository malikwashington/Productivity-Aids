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

    ``observed`` is a sequence of ``Produced(step, path, digest, sequence)`` --
    order as actually observed, so the ordering check has something to compare.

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

WRONG_STEP = "wrong-step"
OUT_OF_ORDER = "out-of-order"
WRONG_COUNT = "wrong-count"
UNLISTED = "unlisted-artifact"
MISSING = "missing-artifact"
DIGEST_MISMATCH = "digest-mismatch"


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

    @property
    def ok(self) -> bool:
        return not self.defects

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)


def verify(
    specs: Sequence[StepSpec],
    observed: Sequence[Produced],
    *,
    strict_order: bool = True,
) -> Report:
    """Check the observed artifacts against the step declarations."""
    if not specs:
        raise ValueError(
            "no steps were declared; a binding check with no expectation passes on "
            "any set of artifacts"
        )

    positions = [spec.position for spec in specs]
    if len(set(positions)) != len(positions):
        raise ValueError("two steps declare the same position")

    by_name = {spec.name: spec for spec in specs}
    if len(by_name) != len(specs):
        raise ValueError("two steps declare the same name")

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

    return Report(tuple(defects), bound)


def require_bound(
    specs: Sequence[StepSpec],
    observed: Sequence[Produced],
    *,
    strict_order: bool = True,
) -> Report:
    """Raise unless every artifact is bound to its declared step, in order."""
    report = verify(specs, observed, strict_order=strict_order)
    if report.defects:
        lines = "\n".join(
            "  [%s] %s%s: %s" % (d.kind, d.step, "/" + d.path if d.path else "", d.detail)
            for d in report.defects
        )
        raise ValueError(
            "%d binding defect(s), %d artifact(s) correctly bound:\n%s"
            % (len(report.defects), report.bound, lines)
        )
    return report
