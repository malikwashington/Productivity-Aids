"""Capability: fingerprint a row set so two different engines agree on the answer -- and so a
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
    SENTINEL                                  -- what NULL and "" both become
    normalise(value) -> str
    fixed(value, places) -> str               -- for the numeric columns whose rendering must be pinned
    row_digest(values, *, digest=md5_hex) -> str
    Bucket(rows, metric_sum, distinct_digests)
    Fingerprint(digest, row_count, metric_sum, bucket_count, buckets)
    fingerprint(rows, *, metric=None, width=2, digest=md5_hex) -> Fingerprint
    differing_buckets(left, right) -> list[str]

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
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence

__all__ = [
    "SENTINEL",
    "SEPARATOR",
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
#: set of almost every identifier, code and measure, so it cannot be confused with a real value. If
#: it CAN occur in your data, change it on both sides together -- and nowhere else.
SENTINEL = "~"

#: Between fields. A pipe for the same reason: a separator that appears inside a value lets two
#: different rows render to the same string ("a|b", "" versus "a", "b").
SEPARATOR = "|"


def md5_hex(text: str) -> str:
    """Hex MD5 of `text`, matching the `md5()` every SQL dialect exposes.

    Not a security primitive; see "Deliberately not". `usedforsecurity=False` is passed where the
    build supports it so a FIPS-restricted interpreter does not refuse the call.
    """
    data = text.encode("utf-8")
    try:
        return hashlib.md5(data, usedforsecurity=False).hexdigest()  # noqa: S324 - not security
    except TypeError:  # pragma: no cover - interpreters older than the keyword
        return hashlib.md5(data).hexdigest()  # noqa: S324 - not security


def normalise(value: Any) -> str:
    """Render one value as the text both engines must agree on.

    None and the empty string both become SENTINEL, which is the single most important rule here: it
    is what stops every row with a blank field from differing purely because the two engines disagree
    about whether `''` is NULL.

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
    return SENTINEL if text == "" else text


def fixed(value: Any, places: int) -> str:
    """Render a number to exactly `places` decimals, so an int and a float of equal value agree.

    The fix for the int/float mismatch `normalise` cannot resolve on its own: pick the number of
    decimals the column actually carries, apply this on both sides, and `3`, `3.0` and `3.00` all
    become the same text. None and "" still become SENTINEL, so a nullable numeric column keeps the
    NULL rule.

    Raises ValueError on a value that is not a number, rather than falling back to `str` -- a column
    declared numeric that contains text is a finding, not something to hash quietly.
    """
    if value is None or value == "":
        return SENTINEL
    if places < 0:
        raise ValueError(f"places must not be negative, got {places}")
    try:
        return f"{float(value):.{places}f}"
    except (TypeError, ValueError) as error:
        raise ValueError(f"not a number, so it cannot be rendered to {places} decimals") from error


def row_digest(values: Iterable[Any], *, digest: Callable[[str], str] = md5_hex) -> str:
    """The digest of one row: its values normalised, joined, hashed.

    Column order is the caller's and must be identical on both sides. It is not sorted here, because
    two different columns holding the same value would then make two different rows identical.
    """
    return digest(SEPARATOR.join(normalise(value) for value in values))


class Bucket(NamedTuple):
    """One bucket's summary.

    `distinct_digests` beside `rows` is what separates "the values differ" from "the rows are
    duplicated": equal row counts with unequal distinct counts means one side multiplied its rows,
    which a plain hash comparison reports as an opaque mismatch.
    """

    rows: int
    metric_sum: float
    distinct_digests: int


class Fingerprint(NamedTuple):
    """The whole row set: one digest, the totals behind it, and the per-bucket detail."""

    digest: str
    row_count: int
    metric_sum: float
    bucket_count: int
    buckets: Dict[str, Bucket]


def fingerprint(
    rows: Iterable[Sequence[Any]],
    *,
    metric: Optional[int] = None,
    width: int = 2,
    digest: Callable[[str], str] = md5_hex,
) -> Fingerprint:
    """Fingerprint `rows`, bucketed by the first `width` characters of each row's own digest.

    `metric` is the index of a numeric column to total per bucket -- a charge amount, a quantity --
    which catches a systematic shift that leaves the row count intact. Omit it and the sums are zero.

    `width` sets the number of buckets: 1 gives 16, 2 gives 256, 3 gives 4096. Two is the usual
    choice; it localises a mismatch to well under half a percent of the table while keeping the
    per-bucket summary small enough to ship in a report.

    The final digest comes from the per-bucket summaries *sorted by bucket id*, so the order rows
    arrive in cannot change it. An empty row set gets the digest of nothing, a row count of zero and
    no buckets -- distinguishable from a mismatch, and never equal to a non-empty fingerprint.
    """
    if width < 1:
        raise ValueError(f"width must be at least 1, got {width}")

    counts: Dict[str, int] = {}
    metrics: Dict[str, float] = {}
    seen: Dict[str, set] = {}
    row_count = 0
    total = 0.0

    for row in rows:
        row_hash = row_digest(row, digest=digest)
        bucket = row_hash[:width]
        row_count += 1
        counts[bucket] = counts.get(bucket, 0) + 1
        seen.setdefault(bucket, set()).add(row_hash)
        if metric is not None:
            value = row[metric]
            amount = 0.0 if value is None else float(value)
            metrics[bucket] = metrics.get(bucket, 0.0) + amount
            total += amount

    buckets = {
        key: Bucket(
            rows=counts[key],
            metric_sum=metrics.get(key, 0.0),
            distinct_digests=len(seen[key]),
        )
        for key in sorted(counts)
    }
    summary = SEPARATOR.join(
        ":".join(
            (
                key,
                str(bucket.rows),
                _number(bucket.metric_sum),
                str(bucket.distinct_digests),
            )
        )
        for key, bucket in buckets.items()
    )
    return Fingerprint(
        digest=digest(summary),
        row_count=row_count,
        metric_sum=total,
        bucket_count=len(buckets),
        buckets=buckets,
    )


def differing_buckets(left: Fingerprint, right: Fingerprint) -> List[str]:
    """The bucket ids whose summaries disagree, sorted. Empty when the two fingerprints match.

    A bucket present on one side only is included, because its absence is a difference. This is the
    reason to bucket at all: it turns "the tables differ" into a list of digest prefixes that a
    `WHERE substring(md5(...), 1, 2) IN (...)` can pull the actual rows for.
    """
    keys = set(left.buckets) | set(right.buckets)
    return sorted(key for key in keys if left.buckets.get(key) != right.buckets.get(key))


def _number(value: float) -> str:
    """Render a total so an integral float and an int agree ("3" not "3.0")."""
    if value == int(value):
        return str(int(value))
    return repr(value)
