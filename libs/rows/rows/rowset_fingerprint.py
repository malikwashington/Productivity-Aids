r"""Capability: fingerprint a row set so two different engines agree on the answer -- and so a
disagreement says WHERE it is, not merely that there is one.

Design problem:
    Migrating or dual-running a table means proving the copy matches the original. The two sides are
    usually different engines, so the obvious checks are all inadequate: row counts miss compensating
    errors, sums miss anything non-numeric, and `EXCEPT` needs both sides in one place, which is the
    thing a migration does not have.

    A hash of the whole row set works, but only if three problems are handled, and each one is a
    difference that is *not* a data difference:

    - **NULL versus empty string.** Engines disagree about whether `''` is NULL, what `CONCAT` does
      with a NULL (some return NULL for the whole expression), and how an empty value casts. If each
      side applies its own convention, every row with a blank field differs. Both sides must map NULL
      and empty to one explicit sentinel, chosen because it cannot occur in the data.
    - **Type rendering.** `1.0` versus `1`, `2026-12-22` versus `2026-12-22 00:00:00`, `true` versus
      `1`. Every value has to be cast to text by a stated rule rather than by whatever each engine's
      default string conversion does. There is no rendering that is right everywhere -- engines
      genuinely disagree about whether `CAST(3.0 AS STRING)` is "3" or "3.0" -- so this capability
      renders by an explicit, stated rule and hands the caller `fixed()` for the numeric columns
      where that rule is not the one their two engines share. Picking a convention silently here
      would be the same bug one layer down.
    - **Row order.** No distributed engine guarantees it, so the combination step must be
      order-independent. Sorting the per-bucket summaries before hashing gives that; hashing a
      concatenation in arrival order does not, and produces a flapping fingerprint that gets
      dismissed as flaky.

    The bucketing is what makes the result usable rather than merely correct. One fingerprint over
    the whole table answers "do they match", and when the answer is no it tells you nothing at all --
    which on a billion-row table means the investigation starts from zero. Bucketing rows by a prefix
    of their own digest gives a stable, engine-independent partition that both sides compute
    identically, so a mismatch narrows to a few hundredths of the table immediately. Carrying a
    distinct-digest count per bucket alongside the row count also separates "different values" from
    "duplicated rows", which are different bugs with different fixes.

    This module is the reference implementation of that contract. Its real use is not to fingerprint
    large tables in Python -- it is to fingerprint a sample, so the SQL you wrote for each engine can
    be tested against something that is definitionally right.

Shape:
    SENTINEL                                  -- what NULL becomes, and "" too unless null_distinct_from_empty
    normalise(value, *, null_distinct_from_empty=False) -> str
    fixed(value, places, *, null_distinct_from_empty=False) -> Optional[str]
                                              -- for the numeric columns whose rendering must be pinned
    row_digest(values, *, digest=md5_hex, null_distinct_from_empty=False) -> str
    Bucket(rows, metric_sum, distinct_digests)
    Fingerprint(digest, row_count, metric_sum, bucket_count, buckets)
    fingerprint(rows, *, metric=None, width=2, places=6, digest=md5_hex,
                null_distinct_from_empty=False) -> Fingerprint
    differing_buckets(left, right) -> list[str]

The text rule (pinned, Ruling R66; recon's SQL mirrors it character for character):
    1. A value that is None or "" renders as ~ (SENTINEL). Nothing else is the sentinel.
    2. Any other value becomes text: a bool is "true" or "false", the rest go through `str`.
    3. In that text, each \ becomes \\ (backslash first, so nothing is escaped twice).
    4. Then each ~ becomes \~.
    5. Then each | becomes \|.
    6. The fields are joined with | and the result is hashed: MD5, lower-case hex, of the UTF-8 bytes.
    The literal value "~" therefore renders as \~, and the sentinel ~ is never escaped. The order
    is the one thing to copy exactly. In SQL:
        REPLACE(REPLACE(REPLACE(v, '\', '\\'), '~', '\~'), '|', '\|')
    inside COALESCE(NULLIF(v, ''), '~') for the sentinel (engines that treat backslash as an escape
    in string literals need each one written twice).
    Folds are part of the contract, because the text carries no types: None and "" are one value;
    1 and "1" are one value; True and "true" are one value. Escaping lives in `normalise` (not in
    `escape_join`, which cannot escape the tilde), and a mirror must apply it per field.

The opt-in mode (`null_distinct_from_empty=True`; the default False is the contract above, Ruling R71):
    Folding None and "" is the default because most migrations want a loader's NULL-to-blank change
    ignored. A reconciliation that must catch exactly that change turns the option on, on BOTH sides
    (it is part of the rule, so a side that does not set it computes a different digest). Only rule 1
    changes:
    1'. None renders as ~ (SENTINEL) and "" renders as the empty string. So a "" field joins as nothing
        between two separators, and a NULL field as ~; the two digests differ. The rendering stays
        injective: "~" is still escaped to \~, so only a NULL is ever a bare ~, and only an empty
        value is ever an empty field.
    Rules 2 to 6 are unchanged. Still folded in this mode: 1 and "1", True and "true". `fixed` then
    keeps a None as None (rather than "") so a NULL numeric column still hashes as NULL. Nothing in
    this module trims; a whitespace-only string is its own value here. A caller that trims (recon
    does, for strings) folds whitespace-only into "" before the rule applies, and not into NULL.
    In SQL the mode is COALESCE(v, '~') in place of COALESCE(NULLIF(v, ''), '~'). It cannot be
    mirrored on an engine where '' is NULL (Oracle).

Deliberately not:
    - It does not connect to anything or generate SQL. The per-engine query is the caller's, because
      only the caller knows the dialect; what this fixes is the contract both queries must meet.
    - It does not decide that a mismatch is a failure. A known, accepted, documented difference is a
      real thing during a migration; this reports, the caller judges.
    - It does not stream or chunk. Hand it an iterable of rows and it will consume it once; for a
      production-sized table the fingerprint is computed in the engine, and this checks the sample.
    - It is not a security primitive. The default digest is MD5 because that is the one hash function
      every SQL engine exposes under the same name; the threat model is accidental divergence, not an
      adversary constructing collisions.

Evidence:
    Failure class 1 (a silent wrong result) and class 3 (evidence that does not describe what
    shipped). Drawn from a dual-run reconciliation between a warehouse and a lakehouse, where both
    sides hash blank strings and NULLs as the same sentinel "(same rule on the other side)", bucket
    rows into 256 buckets by a two-character digest prefix, and combine the buckets through a sorted
    array so the order rows arrive in cannot change the answer.
"""
from __future__ import annotations

import hashlib
import math
import decimal
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence

from ground_rules.errors import EmptyInput, InputError, NonFinite
from ground_rules.require import require_count, require_sequence_not_str

# SENTINEL, SEPARATOR and ESCAPE are text-rule constants, not verdict states.
STATES = ()

__all__ = [
    "SENTINEL",
    "SEPARATOR",
    "ESCAPE",
    "Bucket",
    "Fingerprint",
    "md5_hex",
    "normalise",
    "fixed",
    "row_digest",
    "fingerprint",
    "differing_buckets",
]

#: NULL and the empty string both become this. A tilde is used because it is outside the character
#: set of almost every identifier, code and measure. A real tilde in the data is escaped (rule 3 in
#: the module docstring), so it can never be mistaken for this.
SENTINEL = "~"

#: Between fields. A separator inside a value is escaped, so two different rows cannot render to the
#: same string ("a|b", "" versus "a", "b").
SEPARATOR = "|"

#: The escape character for the tilde, the backslash itself and the separator.
ESCAPE = "\\"


def md5_hex(text: str) -> str:
    """Hex MD5 of `text`, matching the `md5()` every SQL dialect exposes.

    Not a security primitive; see "Deliberately not". `usedforsecurity=False` is passed where the
    build supports it so a FIPS-restricted interpreter does not refuse the call.
    """
    if not isinstance(text, str):
        raise InputError("md5_hex hashes a str, not a %s" % type(text).__name__)
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise InputError("text is not encodable as UTF-8: %s" % exc)
    try:
        return hashlib.md5(data, usedforsecurity=False).hexdigest()  # noqa: S324 - not security
    except TypeError:  # pragma: no cover - interpreters older than the keyword
        return hashlib.md5(data).hexdigest()  # noqa: S324 - not security


def normalise(value: Any, *, null_distinct_from_empty: bool = False) -> str:
    r"""Render one value as the text both engines must agree on (rules 1 to 5 of the text rule).

    None and the empty string both become SENTINEL, which is the single most important rule here: it
    is what stops every row with a blank field from differing purely because the two engines disagree
    about whether `''` is NULL. In any other value, backslash is escaped first (`\` becomes `\\`),
    then the tilde (`~` becomes `\~`), then the separator (`|` becomes `\|`), so the text "~" is
    never the sentinel and a field can never contain an unescaped separator.

    With `null_distinct_from_empty=True` only None becomes SENTINEL; the empty string renders as the
    empty string, so NULL and "" stay different (see "The opt-in mode" in the module docstring). It is
    keyword-only and False by default, which is the folding contract (R71), byte for byte.

    A bool renders as "true"/"false" rather than Python's "True"/"False", because that is what SQL
    engines emit. Everything else goes through `str`.

    That last part is a real obligation on the caller, not a detail: `str(3)` is "3" and `str(3.0)`
    is "3.0", so the same number arriving as an int on one side and a float on the other will
    fingerprint differently -- a false mismatch, and one that looks like a data difference. Map
    `fixed()` over the numeric columns, or cast them in the queries, so both sides render by one
    declared rule. The same goes for timestamps with and without a time part.
    """
    if value is None:
        return SENTINEL
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if text == "":
        return "" if null_distinct_from_empty else SENTINEL
    return (text.replace(ESCAPE, ESCAPE + ESCAPE).replace(SENTINEL, ESCAPE + SENTINEL)
            .replace(SEPARATOR, ESCAPE + SEPARATOR))


def fixed(value: Any, places: int, *, null_distinct_from_empty: bool = False) -> Optional[str]:
    """Render a number to exactly `places` decimals, so an int and a float of equal value agree.

    The fix for the int/float mismatch `normalise` cannot resolve on its own: pick the number of
    decimals the column actually carries, apply this on both sides, and `3`, `3.0` and `3.00` all
    become the same text. None and "" give "" (not the sentinel), so `normalise` applies the NULL rule
    to them and a nullable numeric column hashes exactly as a NULL does (R68). An int and a Decimal
    are formatted exactly, however large; a float, or a numeric str, goes through float. A result that rounds to zero is "0.00", never "-0.00", because engines disagree on
    the sign of a negative zero.

    With `null_distinct_from_empty=True` a None gives None (not ""), so `normalise(..., null_distinct_from_empty=True)`
    still renders it as NULL; "" gives "" and renders as empty. The result is then Optional[str].

    Raises InputError on a value that is not a number (a bool is not one), and NonFinite on NaN or
    an infinity, rather than falling back to `str` -- a numeric column holding text or a NaN is a
    finding, not something to hash quietly.
    """
    places = require_count(places, what="places")
    if value is None and null_distinct_from_empty:
        return None
    if value is None or (isinstance(value, str) and value == ""):
        return ""
    if isinstance(value, bool):
        raise InputError("a bool is not a number, so it cannot be rendered to %d decimals" % places)
    if isinstance(value, int):
        text = str(value) + ("." + "0" * places if places else "")
    elif isinstance(value, Decimal):
        if not value.is_finite():
            raise NonFinite("%.40r is not finite, so it cannot be rendered to %d decimals" % (value, places))
        with decimal.localcontext() as context:
            context.prec = max(28, len(value.as_tuple().digits) + places + 2)
            context.rounding = decimal.ROUND_HALF_EVEN
            text = format(value, ".%df" % places)
    else:
        try:
            number = float(value)
        except OverflowError:
            raise NonFinite("%.40r is too large to render to %d decimals" % (value, places))
        except (TypeError, ValueError):
            raise InputError("%.40r is not a number, so it cannot be rendered to %d decimals" % (value, places))
        if not math.isfinite(number):
            raise NonFinite("%.40r is not finite, so it cannot be rendered to %d decimals" % (value, places))
        text = "%.*f" % (places, number)
    if text.startswith("-") and not text.strip("-0."):
        text = text[1:]
    return text


def row_digest(
    values: Iterable[Any],
    *,
    digest: Callable[[str], str] = md5_hex,
    null_distinct_from_empty: bool = False,
) -> str:
    r"""The digest of one row: its values normalised, escaped, joined with "|", hashed.

    The fields are `normalise(value)`, already escaped, joined with "|", so a `|` or `\` inside a
    value cannot move a field boundary (b3 4). A row with no values is refused.

    Column order is the caller's and must be identical on both sides. It is not sorted here, because
    two different columns holding the same value would then make two different rows identical.

    `null_distinct_from_empty` is passed to `normalise` for every field; both sides of a comparison
    must use the same setting.
    """
    fields = [normalise(value, null_distinct_from_empty=null_distinct_from_empty) for value in require_sequence_not_str(values, what="values")]
    if not fields:
        raise EmptyInput("a row needs at least one value")
    return digest(SEPARATOR.join(fields))


class Bucket(NamedTuple):
    """One bucket's summary.

    `distinct_digests` beside `rows` is what separates "the values differ" from "the rows are
    duplicated": equal row counts with unequal distinct counts means one side multiplied its rows,
    which a plain hash comparison reports as an opaque mismatch. `metric_sum` is exact: the sum of
    the metric values each rendered to `places` decimals.
    """

    rows: int
    metric_sum: Decimal
    distinct_digests: int


class Fingerprint(NamedTuple):
    """The whole row set: one digest, the totals behind it, and the per-bucket detail."""

    digest: str
    row_count: int
    metric_sum: Decimal
    bucket_count: int
    buckets: Dict[str, Bucket]


def _exact_sum(values: Sequence[Decimal]) -> Decimal:
    """The sum of `values` with no rounding, whatever their size or order (R69)."""
    if not values:
        return Decimal(0)
    with decimal.localcontext() as context:
        context.prec = max(len(v.as_tuple().digits) for v in values) + len(str(len(values))) + 3
        context.traps[decimal.Inexact] = True
        return sum(values, Decimal(0))


def _metric_amount(value: Any, places: int, index: int) -> Decimal:
    """One metric value as an exact Decimal at `places` decimals; None and "" count as zero."""
    if value is None or (isinstance(value, str) and value == ""):
        return Decimal(0)
    try:
        return Decimal(fixed(value, places))
    except NonFinite as exc:
        raise NonFinite("row %d: metric %s" % (index, exc))
    except InputError as exc:
        raise InputError("row %d: metric %s" % (index, exc))


def fingerprint(
    rows: Iterable[Sequence[Any]],
    *,
    metric: Optional[int] = None,
    width: int = 2,
    places: int = 6,
    digest: Callable[[str], str] = md5_hex,
    null_distinct_from_empty: bool = False,
) -> Fingerprint:
    """Fingerprint `rows`, bucketed by the first `width` characters of each row's own digest.

    `metric` is the index of a numeric column to total per bucket -- a charge amount, a quantity --
    which catches a systematic shift that leaves the row count intact. Omit it and the sums are zero.
    Each value is rendered with `fixed(value, places)` and the rendered values are added as Decimals,
    so the sum is exact and does not depend on the order rows arrive in (b3 5). A NaN, an infinity
    or a non-number raises, naming the row (b3 6); None and "" count as zero.

    `width` sets the number of buckets: 1 gives 16, 2 gives 256, 3 gives 4096. Two is the usual
    choice; it localises a mismatch to well under half a percent of the table while keeping the
    per-bucket summary small enough to ship in a report.

    `null_distinct_from_empty` is passed to `row_digest`, so it changes which bucket a row with a NULL or
    empty field lands in. Use the same value on both sides.

    The final digest comes from the per-bucket summaries *sorted by bucket id*, so the order rows
    arrive in cannot change it. An empty row set gets the digest of nothing, a row count of zero and
    no buckets -- distinguishable from a mismatch, and never equal to a non-empty fingerprint. It is
    not a clean result either: `differing_buckets` refuses to call two empty fingerprints a match.
    """
    width = require_count(width, what="width", minimum=1)
    places = require_count(places, what="places")
    if metric is not None:
        metric = require_count(metric, what="metric")
    materialised = require_sequence_not_str(rows, what="rows")

    counts: Dict[str, int] = {}
    amounts: Dict[str, List[Decimal]] = {}
    seen: Dict[str, set] = {}

    for index, row in enumerate(materialised):
        row_hash = row_digest(row, digest=digest, null_distinct_from_empty=null_distinct_from_empty)
        bucket = row_hash[:width]
        counts[bucket] = counts.get(bucket, 0) + 1
        seen.setdefault(bucket, set()).add(row_hash)
        if metric is not None:
            try:
                value = row[metric]
            except (IndexError, KeyError, TypeError):
                raise InputError("row %d has no column %d to total" % (index, metric))
            amount = _metric_amount(value, places, index)
            amounts.setdefault(bucket, []).append(amount)

    buckets = {
        key: Bucket(
            rows=counts[key],
            metric_sum=_exact_sum(amounts.get(key, [])),
            distinct_digests=len(seen[key]),
        )
        for key in sorted(counts)
    }
    summary = SEPARATOR.join(
        ":".join(
            (
                key,
                str(bucket.rows),
                format(bucket.metric_sum, ".%df" % places),
                str(bucket.distinct_digests),
            )
        )
        for key, bucket in buckets.items()
    )
    return Fingerprint(
        digest=digest(summary),
        row_count=len(materialised),
        metric_sum=_exact_sum([bucket.metric_sum for bucket in buckets.values()]),
        bucket_count=len(buckets),
        buckets=buckets,
    )


def differing_buckets(left: Fingerprint, right: Fingerprint) -> List[str]:
    """The bucket ids whose summaries disagree, sorted. Empty when the two fingerprints match.

    A bucket present on one side only is included, because its absence is a difference. This is the
    reason to bucket at all: it turns "the tables differ" into a list of digest prefixes that a
    `WHERE substring(md5(...), 1, 2) IN (...)` can pull the actual rows for.

    Two fingerprints of no rows at all raise EmptyInput: an empty list would read as "they match",
    when nothing was compared. An empty side against a non-empty one is a real difference and lists
    every bucket of the other.
    """
    for name, side in (("left", left), ("right", right)):
        if not isinstance(side, Fingerprint):
            raise InputError("%s is a %s, not a Fingerprint" % (name, type(side).__name__))
    if left.row_count == 0 and right.row_count == 0:
        raise EmptyInput("both fingerprints are of zero rows, so nothing was compared")
    keys = set(left.buckets) | set(right.buckets)
    return sorted(key for key in keys if left.buckets.get(key) != right.buckets.get(key))
