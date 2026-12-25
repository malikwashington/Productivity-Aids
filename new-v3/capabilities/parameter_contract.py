"""Check supplied values against a declared parameter schema, stage by stage.

Capability
    Cross-check the values a caller supplies against the parameters a callee
    declares: an unknown key is an error, a required parameter with no default
    and no value is an error, and a placeholder sentinel is fatal for the stage
    about to run while merely reported for the others.

Design problem
    A job, pipeline or deployment is configured by a mapping handed across a
    boundary, and the receiving side reads the keys it recognises.  Two defects
    live in that gap and neither produces an error:

      * an unknown key.  A typo, a renamed parameter, a value meant for a
        different stage.  The receiver reads the keys it knows, finds the one it
        wanted missing, falls back to a default, and runs with a configuration
        nobody asked for.  The supplied value sits in the mapping being ignored.
      * a placeholder that survived.  Configuration is templated, a slot was not
        filled, and the sentinel is now a value.  It will fail -- but where and
        when depends on which stage reads it, so the failure arrives far from the
        mistake, often after an irreversible step.

    The stage distinction is what makes the placeholder check usable.  Failing
    the whole configuration because a *later* stage's slot is unfilled blocks
    work that would have succeeded, and teams respond by removing the check.
    Failing only for the stage about to run, while reporting the rest, keeps both
    properties.

Shape
    Parameter(name, required, default, stage)
    check(supplied, schema, *, stage=None) -> Report

    A Report separates fatal problems from informational ones.  ``resolve``
    returns the effective values -- supplied over default -- but only once the
    fatal set is empty, so a caller cannot read a configuration this rejected.

Deliberately not
    Does not type-check or coerce a value.  Does not run anything.  Does not
    silently drop an unknown key -- dropping it is the defect.  Does not supply a
    default for a required parameter: required-with-a-default is a contradiction
    and is refused at schema validation.

Evidence
    Failure class 1 (silent wrong result) and class 2.  Observed where a renamed
    parameter left the old key in the configuration and the stage ran on its
    default for several releases.
"""

from __future__ import annotations

from typing import Any, Mapping, NamedTuple, Optional, Sequence, Tuple

UNKNOWN_KEY = "unknown-key"
MISSING_REQUIRED = "missing-required"
UNFILLED_PLACEHOLDER = "unfilled-placeholder"

FATAL = "fatal"
INFORMATIONAL = "informational"

# Values that mean "this was never filled in".
DEFAULT_SENTINELS: Tuple[str, ...] = (
    "<placeholder>",
    "{{placeholder}}",
    "CHANGEME",
    "TODO",
    "TBD",
    "REPLACE_ME",
)

_UNSET = object()


class Parameter(NamedTuple):
    name: str
    required: bool = False
    default: Any = _UNSET
    stage: Optional[str] = None  # None means every stage

    @property
    def has_default(self) -> bool:
        return self.default is not _UNSET


class Problem(NamedTuple):
    kind: str
    severity: str
    name: str
    detail: str


class Report(NamedTuple):
    problems: Tuple[Problem, ...]
    stage: Optional[str]

    @property
    def fatal(self) -> Tuple[Problem, ...]:
        return tuple(p for p in self.problems if p.severity == FATAL)

    @property
    def informational(self) -> Tuple[Problem, ...]:
        return tuple(p for p in self.problems if p.severity == INFORMATIONAL)

    @property
    def ok(self) -> bool:
        return not self.fatal


def validate_schema(schema: Sequence[Parameter]) -> None:
    """Raise on a schema that cannot do its job."""
    seen = set()
    for parameter in schema:
        if not parameter.name:
            raise ValueError("every parameter needs a name")
        if parameter.name in seen:
            raise ValueError("parameter %r is declared more than once" % parameter.name)
        seen.add(parameter.name)
        if parameter.required and parameter.has_default:
            raise ValueError(
                "parameter %r is required and carries a default; a required parameter "
                "with a default is never required" % parameter.name
            )


def _is_sentinel(value: Any, sentinels: Sequence[str]) -> bool:
    return isinstance(value, str) and value.strip() in sentinels


def check(
    supplied: Mapping[str, Any],
    schema: Sequence[Parameter],
    *,
    stage: Optional[str] = None,
    sentinels: Sequence[str] = DEFAULT_SENTINELS,
) -> Report:
    """Cross-check the supplied values against the schema.

    ``stage`` names the stage about to run.  A placeholder in a parameter
    belonging to that stage -- or to every stage -- is fatal; one belonging to a
    later stage is reported and does not block.
    """
    validate_schema(schema)
    declared = {parameter.name: parameter for parameter in schema}

    problems = []

    for key in sorted(supplied):
        if key not in declared:
            problems.append(
                Problem(
                    UNKNOWN_KEY,
                    FATAL,
                    key,
                    "no parameter by this name is declared; the value will be ignored "
                    "and the stage will run on a default nobody asked for",
                )
            )

    for name in sorted(declared):
        parameter = declared[name]
        applies_now = parameter.stage is None or parameter.stage == stage

        if name not in supplied:
            if parameter.required and not parameter.has_default:
                problems.append(
                    Problem(
                        MISSING_REQUIRED,
                        FATAL if applies_now else INFORMATIONAL,
                        name,
                        "required, carries no default, and was not supplied"
                        + ("" if applies_now else " (stage %r)" % parameter.stage),
                    )
                )
            continue

        if _is_sentinel(supplied[name], sentinels):
            problems.append(
                Problem(
                    UNFILLED_PLACEHOLDER,
                    FATAL if applies_now else INFORMATIONAL,
                    name,
                    "the supplied value is a placeholder sentinel (%r)%s"
                    % (
                        supplied[name],
                        ""
                        if applies_now
                        else "; it belongs to stage %r, so it is reported rather than "
                        "blocking this one" % parameter.stage,
                    ),
                )
            )

    return Report(tuple(problems), stage)


def resolve(
    supplied: Mapping[str, Any],
    schema: Sequence[Parameter],
    *,
    stage: Optional[str] = None,
    sentinels: Sequence[str] = DEFAULT_SENTINELS,
) -> Mapping[str, Any]:
    """Return the effective values, raising while anything fatal remains.

    A caller cannot read a configuration this rejected: the check and the
    resolution are the same call, so there is no path that skips one.
    """
    report = check(supplied, schema, stage=stage, sentinels=sentinels)
    if not report.ok:
        lines = "\n".join("  [%s] %s: %s" % (p.kind, p.name, p.detail) for p in report.fatal)
        raise ValueError(
            "%d fatal parameter problem(s) for stage %r:\n%s"
            % (len(report.fatal), stage, lines)
        )

    effective = {}
    for parameter in schema:
        if parameter.name in supplied:
            effective[parameter.name] = supplied[parameter.name]
        elif parameter.has_default:
            effective[parameter.name] = parameter.default
    return effective
