"""Capability: resolve every externalised business parameter up front, typed and scoped, so a
missing or malformed one fails before anything is written.

Design problem:
    Business thresholds, eligibility rules, product patterns and cut-off dates do not belong in code:
    they change on a business cadence, by people who do not deploy, and a code change to adjust one is
    a release nobody wants. So they move into a registry table. Four things then go wrong.

    - **Lazy resolution.** Parameters are looked up where they are used, so the job writes four tables,
      reaches the fifth, finds the parameter missing, and dies -- leaving the outputs half old and
      half new, with no transaction around them. Everything must be resolved *before* the first write,
      so a configuration fault costs nothing.
    - **First-error-only.** Resolution aborts on the first missing parameter, so fixing a
      misconfigured job is one round trip per parameter -- and each round trip is a full pipeline run.
      Collect every fault and report them together.
    - **Untyped values.** A registry column is text. A threshold read as `"0.08"` and compared against
      a number is either a crash or, in a loosely-typed engine, a silent always-false. The type is
      part of the declaration, not something the consumer remembers.
    - **Updating a row in place.** The audit question is "what was this parameter when that run
      happened", and an updated row cannot answer it. Rows are temporal: a change closes the open row
      and inserts a new one, so every past run can be resolved as-of its own date. The corollary is
      that two open rows for one key is a contradiction, not a tie to be broken by sort order.

    And one thing that should *not* move: output codes, source-system constants and ordering rules
    stay as literals in the code. They are not decisions anyone makes on a business cadence, and
    making them configurable adds a failure mode and a lookup without adding any control. A registry
    that holds everything is as bad as one that holds nothing, because nobody can tell which rows
    matter.

Shape:
    Row(key, value, kind, valid_from, valid_to, scope)
    Unresolved                                  -- carries .faults, every fault at once
    Resolved(values, rows)
      .require(key)                             -> the typed value
    resolve(rows, *, required, scope, as_of) -> Resolved
    KINDS                                       -- the coercions, by name

Deliberately not:
    - It does not read the registry. Hand it rows; the query is store-specific and the resolution rule
      is not.
    - It does not render into SQL or any other target. Returning typed values keeps it usable from a
      query builder, a DataFrame job and a test alike.
    - It does not default a missing parameter. A default is a business decision taken silently by
      whoever wrote the consumer, and the entire reason the value is in a registry is that it is not
      theirs to take.
    - It does not write, close or version rows. Editing is the registry's own workflow, deliberately
      outside the job that reads it.

Evidence:
    Failure class 1 (a half-written output that reports success) and class 5. Drawn from a transform
    whose every business parameter is a registry row scoped to a project, job and task, "resolved once
    and rendered into SQL literals", where "a missing or mistyped rule fails the task before any table
    is touched", and whose edit procedure is to close the open row and insert a new one -- never to
    update in place. Output codes, source-system constants and the ranking order stay literals.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Callable, Dict, Hashable, Iterable, List, Mapping, NamedTuple, Optional, Sequence

__all__ = ["Row", "Resolved", "Unresolved", "KINDS", "resolve"]


def _to_bool(text: str) -> bool:
    lowered = str(text).strip().lower()
    if lowered in ("true", "t", "yes", "y", "1"):
        return True
    if lowered in ("false", "f", "no", "n", "0"):
        return False
    raise ValueError(f"not a boolean: {text!r}")


def _to_list(text: str) -> List[str]:
    return [part.strip() for part in str(text).split(",") if part.strip()]


#: The coercions a registry value may declare. Narrow on purpose: every entry is a shape a business
#: user can type into a form and a reviewer can check at a glance. A kind that needs a parser is a
#: sign the value wants to be a code change.
KINDS: Dict[str, Callable[[str], Any]] = {
    "string": lambda text: str(text),
    "int": lambda text: int(str(text).strip()),
    "float": lambda text: float(str(text).strip()),
    "bool": _to_bool,
    "date": lambda text: date.fromisoformat(str(text).strip()),
    "list": _to_list,
}


class Row(NamedTuple):
    """One registry row.

    `valid_to` of None marks the open row -- the one in force now. `scope` is whatever tuple makes the
    parameter specific: project, job, task. Keeping it a tuple rather than three fields means the same
    resolver works for an estate that scopes by two levels and one that scopes by four.
    """

    key: str
    value: str
    kind: str = "string"
    valid_from: Optional[date] = None
    valid_to: Optional[date] = None
    scope: Sequence[Hashable] = ()


class Unresolved(ValueError):
    """Resolution failed. `.faults` lists every fault found, not just the first.

    One exception carrying all of them is the difference between one fix and one fix per pipeline run.
    """

    def __init__(self, faults: Sequence[str]) -> None:
        self.faults = list(faults)
        joined = "; ".join(self.faults)
        super().__init__(
            f"{len(self.faults)} parameter fault(s), nothing was written: {joined}"
        )


class Resolved(NamedTuple):
    """Every required parameter, typed, plus the rows they came from.

    `rows` is kept so a run can record exactly which registry rows it used -- which is the only way to
    explain a past run's numbers once the registry has moved on.
    """

    values: Dict[str, Any]
    rows: Dict[str, Row]

    def require(self, key: str) -> Any:
        """The value for `key`. Raises KeyError if it was not among the required set.

        Going through this rather than indexing `values` directly means a consumer cannot read a
        parameter it never declared, which is how a parameter ends up used but unresolved.
        """
        if key not in self.values:
            raise KeyError(
                f"{key!r} was not declared as required, so it was never resolved; "
                "add it to the required set rather than reading it opportunistically"
            )
        return self.values[key]


def resolve(
    rows: Iterable[Row],
    *,
    required: Mapping[str, str],
    scope: Sequence[Hashable] = (),
    as_of: Optional[date] = None,
) -> Resolved:
    """Resolve every parameter in `required` ({key: kind}) from `rows`, or raise Unresolved.

    Only rows whose `scope` equals `scope` are considered, so one registry can serve many jobs without
    a key collision silently crossing between them.

    `as_of` selects the row in force on that date: `valid_from <= as_of` and `valid_to` is None or
    `as_of < valid_to`. Omit it to take the open row -- the one with no `valid_to`. Resolving as-of a
    past date is what lets a historical run be reproduced with the parameters it actually used.

    Every fault is collected before raising: an absent key, two rows in force at once, a value that
    will not coerce, a kind the registry declares that the consumer does not expect, and an undeclared
    kind name. Nothing is partially applied, because nothing has been written yet -- which is the
    whole reason to resolve up front.
    """
    unknown_kinds = sorted({kind for kind in required.values() if kind not in KINDS})
    if unknown_kinds:
        raise ValueError(
            f"unknown kind(s) in the required set: {', '.join(unknown_kinds)}; "
            f"available: {', '.join(sorted(KINDS))}"
        )

    in_scope = [row for row in rows if tuple(row.scope) == tuple(scope)]
    faults: List[str] = []
    values: Dict[str, Any] = {}
    chosen: Dict[str, Row] = {}

    for key, expected_kind in sorted(required.items()):
        candidates = [row for row in in_scope if row.key == key and _in_force(row, as_of)]
        if not candidates:
            faults.append(f"{key}: no row in force")
            continue
        if len(candidates) > 1:
            faults.append(
                f"{key}: {len(candidates)} rows in force at once; close the superseded row"
            )
            continue
        row = candidates[0]
        if row.kind != expected_kind:
            faults.append(
                f"{key}: registry declares kind {row.kind!r} but the consumer expects "
                f"{expected_kind!r}"
            )
            continue
        try:
            values[key] = KINDS[expected_kind](row.value)
        except (ValueError, TypeError) as error:
            faults.append(f"{key}: value is not a valid {expected_kind} ({error})")
            continue
        chosen[key] = row

    if faults:
        raise Unresolved(faults)
    return Resolved(values=values, rows=chosen)


def _in_force(row: Row, as_of: Optional[date]) -> bool:
    """Whether `row` is the one in force. Without `as_of`, that is the open row."""
    if as_of is None:
        return row.valid_to is None
    if row.valid_from is not None and as_of < row.valid_from:
        return False
    # valid_to is exclusive: a row closed on the day its successor opens must not both be in force.
    return row.valid_to is None or as_of < row.valid_to
