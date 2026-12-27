"""Assert the declared write key is actually unique in the input, before writing.

Capability
    Check that a declared key uniquely identifies rows in the *input* to a write,
    reporting the duplicate key values -- and bind the assertion to the statement
    that declares the key rather than discovering a key from the data.

Design problem
    A write declares the key it matches on: an upsert key, a merge condition, a
    primary key on the target.  If that key is not unique in the input, the write
    is non-deterministic -- some rows win, some are lost, and which is which
    depends on ordering nobody controls.

    Three things make this specific:

      * it has to be checked on the **input**, not the output.  By the time it
        shows in the output the losing rows are gone, and the output is
        internally consistent: one row per key, exactly as designed.
      * it has to be **bound to the statement**.  A key discovered by profiling
        the data is a key that happened to be unique in the sample, and it stops
        being checked the moment someone changes the statement -- which is the
        change that breaks it.
      * the failure must name the **values**, not just the count.  "17 duplicate
        keys" is unactionable; the seventeen values are a query somebody can run.

Shape
    check(rows, *, key_columns, declared_by, sample_limit=10) -> Report   (Report.verdict)
    assert_fit(...) -> Report, or raises Unsatisfied

    ``rows`` is a sequence of mappings.  ``declared_by`` names the statement the
    key came from, so a mismatch between the check and the statement is visible
    in the report rather than discovered later.

    The verdict is FAIL when any defect was found, INCONCLUSIVE when there were
    no rows (a key proven unique over nothing is not proven), PASS otherwise.
    Key parts are compared by their encoded form, so ``1``, ``True``, ``1.0`` and
    ``"1"`` are four different keys, and a part that is not hashable still counts.

Deliberately not
    Does not query a database or profile data to find a key.  Does not write.
    Does not deduplicate -- choosing which row wins is a decision, and making it
    here is the non-determinism this exists to expose.  Does not treat a missing
    key column as absent: it is reported, because a key column the input does not
    carry cannot match anything.

Evidence
    Failure class 1 (silent wrong result).  Observed where an upsert's declared
    key was not unique in the input and the target silently kept whichever row
    arrived last.
"""

from __future__ import annotations

from typing import Any, Mapping, NamedTuple, Sequence, Tuple

from ground_rules.canonical import encode_parts
from ground_rules.errors import InputError, NotCanonical, Unsatisfied
from ground_rules.require import require_count, require_names, require_sequence_not_str
from ground_rules.verdict import FAIL, PASS, from_counts

DUPLICATE_KEY = "duplicate-key"
MISSING_KEY_COLUMN = "missing-key-column"
NULL_KEY_PART = "null-key-part"

#: Every defect is a failure to identify rows; there is no softer kind.
VERDICT_OF = {DUPLICATE_KEY: FAIL, MISSING_KEY_COLUMN: FAIL, NULL_KEY_PART: FAIL}

__all__ = ["DUPLICATE_KEY", "MISSING_KEY_COLUMN", "NULL_KEY_PART", "VERDICT_OF", "Defect", "Report",
           "check", "assert_fit"]


class Defect(NamedTuple):
    kind: str
    key_value: Tuple[Any, ...]
    occurrences: int
    detail: str


class Report(NamedTuple):
    defects: Tuple[Defect, ...]
    rows: int
    distinct_keys: int
    declared_by: str

    @property
    def verdict(self) -> str:
        """FAIL on any defect, INCONCLUSIVE on no rows, PASS otherwise."""
        return from_counts(checked=self.rows, failed=len(self.defects))

    @property
    def ok(self) -> bool:
        return self.verdict == PASS

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)

    def describe(self) -> str:
        return "%d row(s), %d distinct key value(s), key declared by %s" % (
            self.rows,
            self.distinct_keys,
            self.declared_by,
        )


def _safe_repr(part: Any) -> str:
    try:
        return repr(part)
    except Exception:  # a repr that raises must not stop the check; id() keeps such parts distinct
        return "<unreprable id=%d>" % id(part)


def _part_bytes(part: Any) -> bytes:
    """One key part as bytes: encode_parts where it can, else its type and repr under a tag of its own."""
    try:
        return encode_parts([part])
    except NotCanonical:
        payload = ("%s.%s:%s" % (type(part).__module__, type(part).__qualname__, _safe_repr(part))).encode(
            "utf-8", "backslashreplace")
        return b"r" + str(len(payload)).encode("ascii") + b":" + payload


def _key_bytes(value: Sequence[Any]) -> bytes:
    return b"".join(_part_bytes(part) for part in value)


def check(
    rows: Sequence[Mapping[str, Any]],
    *,
    key_columns: Sequence[str],
    declared_by: str,
    sample_limit: int = 10,
) -> Report:
    """Assert ``count(*) == count(distinct key)`` over the input.

    ``declared_by`` is required: a key discovered by profiling is a key that
    happened to be unique in one sample, and it stops being checked by the very
    change that breaks it.
    """
    rows = require_sequence_not_str(rows, what="rows")
    key_columns = require_names(key_columns, what="key_columns")
    if not isinstance(declared_by, str) or not declared_by.strip():
        raise InputError(
            "the key must be bound to the statement that declares it; an unbound key "
            "is one somebody profiled out of the data"
        )
    sample_limit = require_count(sample_limit, what="sample_limit", minimum=1)

    counts: dict = {}
    values: dict = {}
    defects = []
    missing_reported = set()
    null_reported = set()

    for position, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise InputError("row %d is a %s, not a mapping of column to value" % (position, type(row).__name__))
        absent = [column for column in key_columns if column not in row]
        for column in absent:
            if column not in missing_reported:
                missing_reported.add(column)
                defects.append(
                    Defect(
                        MISSING_KEY_COLUMN,
                        (column,),
                        0,
                        "the input does not carry key column %r, so the key cannot "
                        "match anything" % column,
                    )
                )
        if absent:
            continue

        value = tuple(row[column] for column in key_columns)

        for column, part in zip(key_columns, value):
            if part is None and column not in null_reported:
                null_reported.add(column)
                defects.append(
                    Defect(
                        NULL_KEY_PART,
                        (column,),
                        0,
                        "key column %r is null in at least one row; a null never "
                        "matches, so those rows cannot be identified" % column,
                    )
                )

        encoded = _key_bytes(value)
        counts[encoded] = counts.get(encoded, 0) + 1
        values.setdefault(encoded, value)

    duplicates = sorted(
        ((encoded, count) for encoded, count in counts.items() if count > 1),
        key=lambda pair: (-pair[1], pair[0]),
    )

    for encoded, count in duplicates[:sample_limit]:
        value = values[encoded]
        defects.append(
            Defect(
                DUPLICATE_KEY,
                value,
                count,
                "key %s appears %d times in the input; the write is non-deterministic "
                "and which row survives depends on ordering nobody controls"
                % (_safe_repr(value), count),
            )
        )

    if len(duplicates) > sample_limit:
        defects.append(
            Defect(
                DUPLICATE_KEY,
                ("<%d more>" % (len(duplicates) - sample_limit),),
                0,
                "%d further duplicate key value(s) were found and not listed"
                % (len(duplicates) - sample_limit),
            )
        )

    return Report(tuple(defects), len(rows), len(counts), declared_by)


def assert_fit(
    rows: Sequence[Mapping[str, Any]],
    *,
    key_columns: Sequence[str],
    declared_by: str,
    sample_limit: int = 10,
) -> Report:
    """Raise Unsatisfied unless the declared key uniquely identifies a non-empty input.

    The verdict on the exception is the report's: FAIL for a defect, INCONCLUSIVE for no rows.
    """
    report = check(
        rows, key_columns=key_columns, declared_by=declared_by, sample_limit=sample_limit
    )
    if report.verdict != PASS:
        if report.defects:
            lines = "\n".join("  [%s] %s" % (d.kind, d.detail) for d in report.defects)
        else:
            lines = "  no rows were checked, so the key was not tested"
        raise Unsatisfied("%s\n%s" % (report.describe(), lines), verdict=report.verdict, result=report)
    return report
