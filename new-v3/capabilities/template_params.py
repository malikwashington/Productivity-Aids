"""Capability: check a deployment payload against the parameters the template it names actually
declares, before the deploy runs.

Design problem:
    An infrastructure estate is often deployed by a generic pipeline: a payload per environment names
    a template and supplies that template's parameters as key/value pairs. The payload and the
    template live in different places, change at different times, and are reconciled only by the
    deploy itself.

    So every mismatch is discovered at deploy time, in the environment, by the engineer who triggered
    it -- and the four kinds fail very differently:

    - **A missing required parameter.** The deploy refuses. Noisy, annoying, harmless -- the only one
      of the four that behaves well, and the only one people think of.
    - **A parameter the template no longer declares.** Usually silently ignored. The payload still
      names it, so the value looks set; the template no longer reads it, so it does nothing. Anyone
      reading the payload concludes the setting is in effect. This is the one that survives for years.
    - **A value outside the template's allowed set or pattern.** Caught by the provider, but only once
      the stack operation has started -- which on a slow resource means failing partway and rolling
      back, with the environment briefly in neither state.
    - **A value of the wrong type.** Frequently coerced rather than refused: `"3"` for a number,
      `"false"` for a boolean. Coerced quietly, so a boolean written as the string `"false"` can be
      read as true.

    All four are statically decidable: the template declares its parameters with their types,
    defaults, allowed values and patterns, and the payload supplies values. Nothing needs the cloud,
    credentials, or the network -- which means the check belongs in the pull request, and finding all
    the faults at once costs one run instead of one per parameter.

    The one judgement worth stating: an undeclared parameter is a fault, not a warning. If it is
    harmless the payload should not carry it, and if the template used to read it then something
    changed that nobody traced.

Shape:
    Declared(name, type, default, allowed_values, allowed_pattern)
    Fault(parameter, problem, detail)
    Report(faults, resolved)
      .ok / .by_problem()
    check(declared, supplied) -> Report
    MISSING / UNDECLARED / NOT_ALLOWED / PATTERN / WRONG_TYPE

Deliberately not:
    - It does not parse a template or a payload. Formats differ per provider and per generation of
      the same provider; the reconciliation rule does not.
    - It does not deploy, call a provider, or validate anything that needs the live estate. Whether a
      subnet id exists is a question for the deploy; whether the payload is coherent is not.
    - It does not apply defaults into the payload. Resolution reports what the deploy will see, but
      the payload is the caller's document and rewriting it here hides the divergence.
    - It does not check the template itself. Whether a declared type is sensible, or a pattern is
      correct, is a template review; this only reconciles two documents against each other.

Evidence:
    Failure class 5 (a check that cannot run where it would help) and class 1. Drawn from a
    hand-maintained template estate deployed by a central payload-driven pipeline, where each
    environment's payload names its template and supplies the parameter list, and nothing reconciles
    the two until the stack operation begins.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence

__all__ = [
    "MISSING",
    "UNDECLARED",
    "NOT_ALLOWED",
    "PATTERN",
    "WRONG_TYPE",
    "Declared",
    "Fault",
    "Report",
    "check",
]

#: Required by the template and absent from the payload, with no default to fall back on.
MISSING = "missing"
#: Supplied by the payload and not declared by the template: silently ignored at deploy time.
UNDECLARED = "undeclared"
#: Outside the template's allowed values.
NOT_ALLOWED = "not_allowed"
#: Does not match the template's allowed pattern.
PATTERN = "pattern"
#: Not of the declared type, and not safely readable as it.
WRONG_TYPE = "wrong_type"

_CHECKERS = {
    "string": lambda value: isinstance(value, str),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    "bool": lambda value: isinstance(value, bool),
    "list": lambda value: isinstance(value, (list, tuple)),
}


class Declared(NamedTuple):
    """One parameter as the template declares it.

    `default` of None means the parameter is required -- a template that declares no default is
    saying the caller must decide. Use a sentinel if None is a legitimate default in your format.
    """

    name: str
    type: str = "string"
    default: Optional[Any] = None
    allowed_values: Optional[Sequence[Any]] = None
    allowed_pattern: Optional[str] = None


class Fault(NamedTuple):
    """One problem, named by parameter and kind.

    `detail` never contains the supplied value for a parameter the caller marks sensitive -- see
    `check`'s `sensitive` argument -- because a parameter report is read in CI logs.
    """

    parameter: str
    problem: str
    detail: str


class Report(NamedTuple):
    """Every fault, and what the deploy would actually see for each parameter.

    `resolved` includes defaults for parameters the payload omits, so a reviewer can read the
    effective configuration without mentally merging two documents -- which is the step where the
    quietly-ignored parameter is normally missed.
    """

    faults: List[Fault]
    resolved: Dict[str, Any]

    @property
    def ok(self) -> bool:
        return not self.faults

    def by_problem(self) -> Dict[str, List[str]]:
        """Parameter names grouped by problem, for a compact report."""
        grouped: Dict[str, List[str]] = {}
        for fault in self.faults:
            grouped.setdefault(fault.problem, []).append(fault.parameter)
        return {problem: sorted(names) for problem, names in sorted(grouped.items())}

    @property
    def summary(self) -> str:
        if self.ok:
            return f"{len(self.resolved)} parameter(s) reconcile with the template"
        return "; ".join(
            f"{problem}: {', '.join(names)}" for problem, names in self.by_problem().items()
        )


def check(
    declared: Iterable[Declared],
    supplied: Mapping[str, Any],
    *,
    sensitive: Iterable[str] = (),
) -> Report:
    """Reconcile `supplied` against `declared` and return every fault at once.

    Every parameter is examined before returning, so one pull-request run reports all the faults
    rather than the first. Faults are sorted by parameter name for a stable diff between runs.

    `sensitive` names parameters whose values must not appear in the report -- a token, a password, a
    connection string. The fault is still reported; only the value is withheld, since the parameter
    name is the actionable part and a CI log is not a safe place for the rest.

    An unknown declared type raises rather than passing: a type nobody wrote a check for is a type
    nobody is checking, and silently accepting it is the shape of bug this exists to catch.
    """
    sensitive_names = set(sensitive)
    declarations = list(declared)
    unknown_types = sorted({d.type for d in declarations if d.type not in _CHECKERS})
    if unknown_types:
        raise ValueError(
            f"unknown declared type(s): {', '.join(unknown_types)}; "
            f"known: {', '.join(sorted(_CHECKERS))}"
        )

    by_name = {d.name: d for d in declarations}
    faults: List[Fault] = []
    resolved: Dict[str, Any] = {}

    for name in sorted(set(supplied) - set(by_name)):
        faults.append(
            Fault(
                parameter=name,
                problem=UNDECLARED,
                detail="supplied but the template does not declare it, so the deploy ignores it",
            )
        )

    for name in sorted(by_name):
        declaration = by_name[name]
        if name not in supplied:
            if declaration.default is None:
                faults.append(
                    Fault(
                        parameter=name,
                        problem=MISSING,
                        detail="required by the template and not supplied",
                    )
                )
            else:
                resolved[name] = declaration.default
            continue

        value = supplied[name]
        resolved[name] = value
        shown = "<withheld>" if name in sensitive_names else repr(value)

        if not _CHECKERS[declaration.type](value):
            faults.append(
                Fault(
                    parameter=name,
                    problem=WRONG_TYPE,
                    detail=f"declared {declaration.type}, got {type(value).__name__} {shown}",
                )
            )
            continue

        if declaration.allowed_values is not None and value not in declaration.allowed_values:
            allowed = ", ".join(repr(option) for option in declaration.allowed_values)
            faults.append(
                Fault(
                    parameter=name,
                    problem=NOT_ALLOWED,
                    detail=f"{shown} is not one of: {allowed}",
                )
            )
            continue

        if declaration.allowed_pattern is not None:
            if not isinstance(value, str) or not re.fullmatch(declaration.allowed_pattern, value):
                faults.append(
                    Fault(
                        parameter=name,
                        problem=PATTERN,
                        detail=f"{shown} does not match the template's allowed pattern",
                    )
                )

    return Report(faults=sorted(faults, key=lambda f: (f.parameter, f.problem)), resolved=resolved)
