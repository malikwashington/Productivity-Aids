"""Test a gate by feeding it synthetic input, with the gate's own path overridable.

Capability
    Drive a decision gate from synthetic request records and assert its verdict,
    with both the configuration path *and the gate's own path* overridable, so the
    same cases can be aimed at a deliberately-broken copy to prove they fail.

Design problem
    A gate's tests usually construct the gate in-process and call it.  Those tests
    verify the logic and cannot verify the thing most likely to be wrong: that the
    deployed gate is the one that runs.  A harness that drives the gate the way
    the host does -- a record in, a verdict out -- covers that, and introduces one
    requirement everybody skips.

    The harness must be able to aim at a **different gate path**.  Without it:

      * the suite cannot be mutation-tested.  There is no way to point the same
        cases at a broken copy and confirm they fail, so a suite that passes
        against *any* implementation is indistinguishable from one that tests the
        real behaviour.
      * a passing suite proves the in-process object works, not that the
        registration points at it.

    Overriding the configuration path alone is not enough and is the usual
    halfway house: the configuration is read by the same binary either way.

    A garbage sweep belongs here too.  A gate handed malformed input must exit in
    its declared vocabulary -- for a two-code gate, 0 or 2 -- rather than
    producing a stack trace the host reads as "no decision".

Shape
    Case(name, record, expected_decision)
    run_cases(cases, *, invoke) -> Report
    sweep_garbage(samples, *, invoke, permitted_codes) -> Report

    ``invoke(record, gate_path, config_path) -> (code, decision)`` is supplied by
    the caller, which knows how its host launches a gate.

Deliberately not
    Does not launch a process -- the invoker is injected, which is what makes the
    gate path overridable at all.  Does not construct the gate in-process.  Does
    not accept an exception from the gate as a decision.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed
    where a gate's suite could not be aimed at a broken copy, so it could not be
    shown to test anything.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, NamedTuple, Optional, Sequence, Tuple

from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_count, require_sequence_not_str
from ground_rules.verdict import from_counts

__all__ = ["WRONG_DECISION", "CRASHED", "BAD_EXIT_CODE", "Case", "Failure", "Report", "run_cases",
           "sweep_garbage", "prove_suite_can_fail"]

WRONG_DECISION = "wrong-decision"
CRASHED = "crashed"
BAD_EXIT_CODE = "bad-exit-code"

# These are kinds of failure in a Report, not judgement states: the Report's verdict comes from its counts.
STATES = ()


class Case(NamedTuple):
    name: str
    record: Mapping[str, Any]
    expected_decision: str


class Failure(NamedTuple):
    kind: str
    case: str
    detail: str


class Report(NamedTuple):
    failures: Tuple[Failure, ...]
    ran: int
    gate_path: Optional[str]

    @property
    def ok(self) -> bool:
        return not self.failures and self.ran > 0

    @property
    def verdict(self) -> str:
        """FAIL on any failure, INCONCLUSIVE when nothing ran, else PASS."""
        return from_counts(checked=self.ran, failed=len(self.failures))

    def describe(self) -> str:
        return "%d case(s) against gate %r, %d failure(s)" % (
            self.ran,
            self.gate_path or "<default>",
            len(self.failures),
        )


def _nonempty(items: object, what: str, message: str) -> Tuple[Any, ...]:
    found = require_sequence_not_str(items, what=what)
    if not found:
        raise InputError(message)
    return found


def _require_callable(invoke: object) -> None:
    if not callable(invoke):
        raise InputError("invoke must be callable, got %s" % type(invoke).__name__)


def run_cases(
    cases: Sequence[Case],
    *,
    invoke: Callable[[Mapping[str, Any], Optional[str], Optional[str]], Tuple[int, str]],
    gate_path: Optional[str] = None,
    config_path: Optional[str] = None,
) -> Report:
    """Drive each case through the gate and compare the decision.

    ``gate_path`` overrides which gate is launched -- not just which
    configuration it reads.  Overriding the configuration alone is the usual
    halfway house: the same binary reads it either way, so the suite still
    cannot be aimed at a broken copy.
    """
    cases = _nonempty(cases, "cases", "no cases were supplied; a harness that runs nothing proves "
                                      "nothing about the gate")
    _require_callable(invoke)
    for case in cases:
        if not isinstance(case, Case):
            raise InputError("every case must be a Case, got %s" % type(case).__name__)
        if not isinstance(case.name, str) or not case.name.strip():
            raise InputError("a case needs a name, got %r" % (case.name,))

    failures = []
    for case in cases:
        try:
            code, decision = invoke(case.record, gate_path, config_path)
        except Exception as exc:  # noqa: BLE001 -- a crash is not a decision
            failures.append(
                Failure(
                    CRASHED,
                    case.name,
                    "the gate raised %s: %s; a stack trace is not a decision"
                    % (type(exc).__name__, exc),
                )
            )
            continue

        if decision != case.expected_decision:
            failures.append(
                Failure(
                    WRONG_DECISION,
                    case.name,
                    "expected %r and the gate said %r (exit %d)"
                    % (case.expected_decision, decision, code),
                )
            )

    return Report(tuple(failures), len(cases), gate_path)


def sweep_garbage(
    samples: Sequence[Any],
    *,
    invoke: Callable[[Any, Optional[str], Optional[str]], Tuple[int, str]],
    permitted_codes: Sequence[int] = (0, 2),
    gate_path: Optional[str] = None,
    config_path: Optional[str] = None,
) -> Report:
    """Feed malformed input and assert the exit code stays in its vocabulary.

    A gate handed garbage must answer in its declared codes rather than producing
    a trace the host reads as "no decision".
    """
    samples = _nonempty(samples, "samples", "no garbage samples were supplied")
    _require_callable(invoke)
    codes = _nonempty(permitted_codes, "permitted_codes", "at least one exit code must be permitted")
    permitted = frozenset(require_count(code, what="permitted exit code") for code in codes)
    failures = []

    for index, sample in enumerate(samples):
        name = "garbage[%d]" % index
        try:
            code, _ = invoke(sample, gate_path, config_path)
        except Exception as exc:  # noqa: BLE001
            failures.append(
                Failure(
                    CRASHED,
                    name,
                    "the gate raised %s on malformed input; the host reads a trace as "
                    "'no decision'" % type(exc).__name__,
                )
            )
            continue
        if code not in permitted:
            failures.append(
                Failure(
                    BAD_EXIT_CODE,
                    name,
                    "exit %d is outside the declared vocabulary %s"
                    % (code, sorted(permitted)),
                )
            )

    return Report(tuple(failures), len(samples), gate_path)


def prove_suite_can_fail(
    cases: Sequence[Case],
    *,
    invoke: Callable[[Mapping[str, Any], Optional[str], Optional[str]], Tuple[int, str]],
    broken_gate_path: str,
    config_path: Optional[str] = None,
) -> None:
    """Raise Unsatisfied unless the suite fails when aimed at a deliberately-broken gate.

    A suite that passes against any implementation is indistinguishable from one
    that tests nothing, and this is the assertion that tells them apart.
    """
    if not isinstance(broken_gate_path, str) or not broken_gate_path:
        raise InputError("a broken gate path is required for this proof")
    report = run_cases(
        cases, invoke=invoke, gate_path=broken_gate_path, config_path=config_path
    )
    if report.ok:
        raise Unsatisfied(
            "the suite passed against the broken gate at %r; it does not distinguish "
            "the real implementation from any other" % broken_gate_path,
            result=report,
        )
