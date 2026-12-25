"""Capability: pack rows into messages bounded by BOTH a row count and a serialized byte size, and
give each row an id that makes unpacking identical to having sent it alone.

Design problem:
    A producer with many small records and a transport with a hard message-size limit has to batch.
    One message per row is the simple answer and it is usually unaffordable -- a million rows is a
    million requests -- so rows get grouped, and the grouping is bounded by the wrong thing.

    - **Bounded by row count alone.** Works until one row is large. A batch of 500 rows is fine for
      months and then one record carries a long description, and the message exceeds the limit. The
      transport rejects it, and the retry rebuilds the same batch and is rejected again, so the batch
      never drains -- one oversized row stalls a partition indefinitely.
    - **Bounded by byte size alone.** Never exceeds the limit, and produces batches with
      unboundedly many rows when the rows are small. The consumer then unpacks tens of thousands of
      rows inside one invocation, blows its memory or its time limit, and the same message is
      redelivered forever. The failure has moved from the producer to the consumer, which is worse
      because it is further from the cause.

    Both bounds are needed, and the size bound has to be measured on the *serialized* form with the
    envelope included -- not estimated from the rows -- because the serialization and the shared
    header are part of what ships. Measuring the Python objects and hoping is how a batch lands at
    103% of the limit.

    One row that cannot fit in a message even alone is its own case and must be reported, not
    silently dropped and not retried forever.

    The second half is the consumer. If a batch is just "a list in a message", then a row's identity
    depends on which batch it happened to land in -- so a producer retry that packs the rows
    differently creates different ids, and the consumer's deduplication stops working exactly when it
    matters. Deriving each row's id from the *row's own identity* rather than its position means
    unpacking a batch produces precisely the rows that individual sends would have produced, and
    repacking is invisible downstream.

Shape:
    TooLargeAlone                                   -- carries .index and .size
    Batch(rows, index, count, bytes)
    pack(rows, *, max_rows, max_bytes, serialize, header=None) -> list[Batch]
    row_id(batch_id, identity) -> str
    unpack(batch, *, header_keys=()) -> list[dict]

Deliberately not:
    - It does not send, retry or know a transport. Where the limit comes from and what to do about a
      rejection are the caller's; this makes a batch that will not be rejected for size.
    - It does not choose the limits. A transport's documented cap is not the right value to pass --
      leave headroom for the envelope the transport itself adds, which this cannot see.
    - It does not compress. Compression makes the size bound depend on the data's entropy, so a batch
      that fit yesterday may not today; if you need it, bound the compressed size.
    - It does not deduplicate. It makes stable ids so that something else can.

Evidence:
    Failure class 1 (a silent wrong result) and class 2 (a bound that does not bind). Drawn from a
    change-data producer that packs rows into events "at most 150 per event and always under 240,000
    bytes once serialized, so no message nears the 256 KB cap", whose consumer unpacks a batch into
    one row per row "with an id derived from the batch event's id and the row's identity, so the row
    table is what it would be had each row travelled alone".
"""
from __future__ import annotations

import hashlib
from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence

__all__ = ["TooLargeAlone", "Batch", "pack", "row_id", "unpack"]


class TooLargeAlone(ValueError):
    """One row exceeds the byte limit even as the only row in a batch.

    Its own exception because the response differs from every other size problem: no amount of
    repacking helps, retrying is futile, and the row has to be split, truncated or routed elsewhere
    by something that understands what it contains. Silently dropping it loses data; retrying it
    stalls the stream.
    """

    def __init__(self, index: int, size: int, limit: int) -> None:
        self.index = index
        self.size = size
        self.limit = limit
        super().__init__(
            f"row {index} serializes to {size} bytes alone, over the {limit}-byte limit; "
            "it cannot be batched and must be split, truncated or routed separately"
        )


class Batch(NamedTuple):
    """One message's worth of rows, with the measurements that prove it fits.

    `index` and `count` are carried into the envelope so a consumer can tell a partial delivery from
    a complete one, and `bytes` is the measured serialized size rather than an estimate.
    """

    rows: List[Any]
    index: int
    count: int
    bytes: int


def pack(
    rows: Iterable[Any],
    *,
    max_rows: int,
    max_bytes: int,
    serialize: Callable[[Mapping[str, Any]], bytes],
    header: Optional[Mapping[str, Any]] = None,
) -> List[Batch]:
    """Group `rows` into batches respecting both limits, measuring the serialized envelope.

    `serialize` is given the whole envelope -- `{**header, "rows": [...]}` -- and must return its
    bytes. Passing the envelope rather than a row is the point: the shared header and the
    serialization overhead ship with every message and are what make a batch that "should" fit not
    fit.

    Rows are added one at a time and the envelope re-measured, so the bound is exact rather than
    predicted. That costs a serialization per row; for a producer whose alternative is a stalled
    partition it is the right trade, and `max_rows` keeps the cost per batch bounded.

    Raises TooLargeAlone when a single row does not fit, and ValueError for limits below one.
    """
    if max_rows < 1:
        raise ValueError(f"max_rows must be at least 1, got {max_rows}")
    if max_bytes < 1:
        raise ValueError(f"max_bytes must be at least 1, got {max_bytes}")

    base = dict(header or {})
    batches: List[Batch] = []
    current: List[Any] = []
    current_size = 0

    def envelope_size(candidate: Sequence[Any]) -> int:
        return len(serialize({**base, "rows": list(candidate)}))

    for position, row in enumerate(rows):
        attempt = current + [row]
        size = envelope_size(attempt)
        if size <= max_bytes and len(attempt) <= max_rows:
            current = attempt
            current_size = size
            continue

        if not current:
            # The row does not fit even alone; no repacking can help.
            raise TooLargeAlone(position, size, max_bytes)

        batches.append(
            Batch(rows=current, index=len(batches), count=len(current), bytes=current_size)
        )
        alone = envelope_size([row])
        if alone > max_bytes:
            raise TooLargeAlone(position, alone, max_bytes)
        current = [row]
        current_size = alone

    if current:
        batches.append(
            Batch(rows=current, index=len(batches), count=len(current), bytes=current_size)
        )
    return batches


def row_id(batch_id: str, identity: Sequence[Any]) -> str:
    """A stable id for one row inside a batch, derived from the row's own identity.

    Not from its position. A producer retry that groups the rows differently must yield the same ids,
    or the consumer's deduplication fails precisely during the retry it exists to handle.

    `identity` is the tuple of fields that make the row the row -- the same tuple a single-row send
    would have used. The values are joined with a separator that cannot appear in a hex digest, so
    two different tuples cannot render to one string.
    """
    if not identity:
        raise ValueError(
            "identity must name the fields that make this row unique; an empty identity makes every "
            "row of a batch collide"
        )
    joined = "\x1f".join("" if part is None else str(part) for part in identity)
    return hashlib.sha256(f"{batch_id}\x1e{joined}".encode("utf-8")).hexdigest()


def unpack(batch: Mapping[str, Any], *, header_keys: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """Expand a received batch envelope into one record per row, merging the shared header back in.

    The inverse of the packing: each row gets the header fields that were lifted out of it, so a
    consumer writes exactly the rows it would have written had each arrived in its own message. A row
    that carries a key also present in the header keeps its own value -- the header is a default that
    was factored out, not an override.

    Raises ValueError when a declared header key is absent from the envelope, because a row silently
    missing a field it should have inherited is the kind of gap that is only noticed downstream.
    """
    rows = batch.get("rows")
    if not isinstance(rows, list):
        raise ValueError("a batch envelope must carry a 'rows' list")
    missing = [key for key in header_keys if key not in batch]
    if missing:
        raise ValueError(
            f"batch envelope is missing declared header key(s): {', '.join(missing)}"
        )
    shared = {key: batch[key] for key in header_keys}
    return [{**shared, **row} for row in rows]
