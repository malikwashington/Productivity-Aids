"""Allowlist by field name AND value shape, then rescan the output.

Capability
    Decide which fields of a record may be emitted, requiring both the field name
    to be allowed and its value to match the shape that name promises -- then
    rescan the produced output and fail if anything disallowed survived.

Design problem
    Field-name allowlisting is the standard approach and it fails in one specific,
    recurring way: a field keeps its name and changes its content.  A column
    called ``region_code`` that starts carrying free text, a ``reference`` field
    that begins holding an email address, a ``notes`` column somebody repurposed.
    The name is on the list, so it is emitted, and the thing inside it is not
    what the list was written for.

    Shape-checking the value closes that, and introduces its own gap: a value
    that matches the expected shape is allowed even if the *field* was never
    allowed -- which is how a new column with an innocuous-looking value becomes
    emitted by default.  So both conditions are required, not either.

    The third rule is the one most often missing: the output must be rescanned
    after it is assembled.  Everything between the decision and the artifact can
    reintroduce what was removed -- a template that interpolates the original
    record, a log line, an error message carrying the input, a serialiser that
    includes unknown fields.  A verdict reached before assembly is a verdict
    about something other than what shipped.

Shape
    FieldRule(name, shape, note)
    project(record, rules) -> (projected, [Rejection])
    rescan(output, rules, *, original) -> [Leak]

Deliberately not
    Does not redact or mask -- it projects what is permitted, so anything not
    explicitly allowed is absent rather than transformed.  Does not classify data
    as personal.  Does not reproduce a rejected value in a Rejection.  Does not
    skip the rescan on the grounds that the projection was correct.

Evidence
    Failure class 4 (identity in artifacts that outlive their access controls).
    Observed where an allowlisted field's content changed and the allowlist kept
    emitting it, and where an error path reintroduced the original record.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, NamedTuple, Sequence, Tuple

NAME_NOT_ALLOWED = "field-not-allowed"
SHAPE_MISMATCH = "value-shape-mismatch"


class FieldRule(NamedTuple):
    name: str
    shape: str  # a regex the value's text form must fully match
    note: str = ""


class Rejection(NamedTuple):
    kind: str
    field: str
    detail: str  # never carries the value


class Leak(NamedTuple):
    field: str
    detail: str


def validate(rules: Sequence[FieldRule]) -> None:
    """Raise on a rule that cannot bind."""
    if not rules:
        raise ValueError(
            "no field rules were declared; a projection with an empty allowlist emits "
            "nothing, which is safe but almost certainly not what was meant -- declare "
            "it explicitly"
        )
    seen = set()
    for rule in rules:
        if not rule.name:
            raise ValueError("every rule must name a field")
        if rule.name in seen:
            raise ValueError("field %r has more than one rule" % rule.name)
        seen.add(rule.name)
        try:
            compiled = re.compile(rule.shape)
        except re.error as exc:
            raise ValueError("field %r has an invalid shape: %s" % (rule.name, exc)) from None
        if compiled.fullmatch(""):
            raise ValueError(
                "field %r has a shape that matches the empty string, so it admits "
                "anything and the shape check does nothing" % rule.name
            )


def project(
    record: Mapping[str, Any], rules: Sequence[FieldRule]
) -> Tuple[Mapping[str, Any], Tuple[Rejection, ...]]:
    """Emit only fields whose name is allowed AND whose value matches its shape.

    Both conditions are required.  Name alone misses a field that changed its
    content; shape alone admits a new field whose value happens to look innocuous.
    """
    validate(rules)
    by_name = {rule.name: re.compile(rule.shape) for rule in rules}

    projected = {}
    rejections = []

    for field in sorted(record):
        matcher = by_name.get(field)
        if matcher is None:
            rejections.append(
                Rejection(
                    NAME_NOT_ALLOWED,
                    field,
                    "the field is not on the allowlist; anything not explicitly "
                    "allowed is absent rather than transformed",
                )
            )
            continue
        text = "" if record[field] is None else str(record[field])
        if not matcher.fullmatch(text):
            rejections.append(
                Rejection(
                    SHAPE_MISMATCH,
                    field,
                    "the value does not match the shape this field's name promises; a "
                    "field that kept its name and changed its content is exactly what "
                    "a name-only allowlist emits (value not reproduced)",
                )
            )
            continue
        projected[field] = record[field]

    return projected, tuple(rejections)


def rescan(
    output: str, rules: Sequence[FieldRule], *, original: Mapping[str, Any]
) -> Tuple[Leak, ...]:
    """Check the assembled output for values of fields that were not permitted.

    This runs *after* assembly on purpose.  Everything between the decision and
    the artifact can reintroduce what was removed -- a template, a log line, an
    error message, a serialiser that includes unknown fields -- so a verdict
    reached before assembly is a verdict about something other than what shipped.
    """
    allowed = {rule.name for rule in rules}
    projected, _ = project(original, rules)

    leaks = []
    for field in sorted(original):
        if field in projected:
            continue
        value = original[field]
        if value is None:
            continue
        text = str(value)
        if len(text) < 4:
            # Too short to attribute: a two-character value appears everywhere.
            continue
        if text in output:
            leaks.append(
                Leak(
                    field,
                    "a value from field %r survived into the output though the field "
                    "was %s (value not reproduced)"
                    % (field, "not allowed" if field not in allowed else "shape-rejected"),
                )
            )
    return tuple(leaks)


def require_clean_output(
    output: str, rules: Sequence[FieldRule], *, original: Mapping[str, Any]
) -> None:
    """Raise when the assembled output carries a value that was not permitted."""
    leaks = rescan(output, rules, original=original)
    if leaks:
        lines = "\n".join("  %s: %s" % (leak.field, leak.detail) for leak in leaks)
        raise ValueError(
            "%d disallowed value(s) survived into the output:\n%s" % (len(leaks), lines)
        )
