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

Bad input raises InputError (TooLargeAlone is one: the caller fixes it by changing the row), and a
batch that is empty is not an error: no rows give no batches. `row_id` returns an algorithm-prefixed
digest ("sha256:<hex>") over the length-prefixed parts, so no separator can be forged.

Evidence:
    Failure class 1 (a silent wrong result) and class 2 (a bound that does not bind). Drawn from a
    change-data producer that packs rows into events "at most 150 per event and always under 240,000
    bytes once serialized, so no message nears the 256 KB cap", whose consumer unpacks a batch into
    one row per row "with an id derived from the batch event's id and the row's identity, so the row
    table is what it would be had each row travelled alone".
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence

from ground_rules.canonical import parts_digest
from ground_rules.errors import EmptyInput, InputError
from ground_rules.require import require_count, require_sequence_not_str

__all__ = ["TooLargeAlone", "Batch", "pack", "row_id", "unpack"]


class TooLargeAlone(InputError):
    """One row exceeds the byte limit even as the only row in a batch.

    Its own exception because the response differs from every other size problem: no amount of
    repacking helps, retrying is futile, and the row has to be split, truncated or routed elsewhere
    by something that understands what it contains. Silently dropping it loses data; retrying it
    stalls the stream. It is an InputError because the caller fixes it by changing the row.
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

    Each row is serialized once, alone, and a batch's size is tracked as a running total: the empty
    envelope, plus each row's own contribution, plus what the serializer adds between two rows
    (measured once per batch, from its first two rows). That keeps packing linear in the number of
    rows (b1 D6). The total is only a guide: every closed batch is then serialized once for real,
    that real size is what `Batch.bytes` reports, and a batch the guide let over the limit gives its
    last rows back to the next batch until it fits.

    Raises TooLargeAlone when a single row does not fit, and InputError for limits that are not
    counts of at least one, for rows that are not a list, and for a serializer that fails.
    """
    max_rows = require_count(max_rows, what="max_rows", minimum=1)
    max_bytes = require_count(max_bytes, what="max_bytes", minimum=1)
    if not callable(serialize):
        raise InputError("serialize must be a function from an envelope to bytes")
    if header is not None and not isinstance(header, Mapping):
        raise InputError("header must be a mapping or None, not a %s" % type(header).__name__)
    items = require_sequence_not_str(rows, what="rows")

    base_header = dict(header or {})

    def size_of(candidate: Sequence[Any]) -> int:
        try:
            return len(serialize({**base_header, "rows": list(candidate)}))
        except InputError:
            raise
        except Exception as exc:
            raise InputError("serialize failed: %s: %s" % (type(exc).__name__, exc))

    if not items:
        return []
    empty = size_of([])
    alone = []
    for position, row in enumerate(items):
        one = size_of([row])
        if one > max_bytes:
            raise TooLargeAlone(position, one, max_bytes)
        alone.append(one)

    batches: List[Batch] = []
    start = 0
    while start < len(items):
        group = [start]
        estimate = alone[start]
        joiner = 0
        position = start + 1
        while position < len(items) and len(group) < max_rows:
            delta = alone[position] - empty
            if len(group) == 1:
                pair = size_of([items[start], items[position]])
                joiner = pair - alone[start] - delta
                grown = pair
            else:
                grown = estimate + delta + joiner
            if grown > max_bytes:
                break
            group.append(position)
            estimate = grown
            position += 1
        real = alone[start] if len(group) == 1 else size_of([items[k] for k in group])
        while real > max_bytes and len(group) > 1:
            group.pop()
            real = alone[start] if len(group) == 1 else size_of([items[k] for k in group])
        batches.append(Batch(rows=[items[k] for k in group], index=len(batches), count=len(group), bytes=real))
        start = group[-1] + 1
    return batches


def row_id(batch_id: str, identity: Sequence[Any]) -> str:
    """A stable id for one row inside a batch, derived from the row's own identity.

    Not from its position. A producer retry that groups the rows differently must yield the same ids,
    or the consumer's deduplication fails precisely during the retry it exists to handle.

    `identity` is the tuple of fields that make the row the row -- the same tuple a single-row send
    would have used. Its parts are None, bool, int or str (a float is refused). The batch id and the
    parts are length-prefixed and type-tagged by `ground_rules.canonical.parts_digest`, so no two
    different (batch id, identity) pairs render to one string, and `1`, `"1"`, `True` and `None`
    stay different (b1 D6). The result is "sha256:<hex>".
    """
    if not isinstance(batch_id, str) or not batch_id:
        raise InputError("batch_id must be a non-empty str, not %.40r" % (batch_id,))
    parts = require_sequence_not_str(identity, what="identity")
    if not parts:
        raise EmptyInput(
            "identity must name the fields that make this row unique; an empty identity makes every "
            "row of a batch collide"
        )
    return parts_digest([batch_id, *parts])


def unpack(batch: Mapping[str, Any], *, header_keys: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """Expand a received batch envelope into one record per row, merging the shared header back in.

    The inverse of the packing: each row gets the header fields that were lifted out of it, so a
    consumer writes exactly the rows it would have written had each arrived in its own message. A row
    that carries a key also present in the header keeps its own value -- the header is a default that
    was factored out, not an override.

    Raises InputError when the envelope is not a mapping with a 'rows' list, when a row is not a
    mapping, or when a declared header key is absent from the envelope, because a row silently
    missing a field it should have inherited is the kind of gap that is only noticed downstream.
    """
    if not isinstance(batch, Mapping):
        raise InputError("a batch envelope must be a mapping, not a %s" % type(batch).__name__)
    found = batch.get("rows")
    if not isinstance(found, list):
        raise InputError("a batch envelope must carry a 'rows' list")
    keys = require_sequence_not_str(header_keys, what="header_keys")
    missing = [key for key in keys if key not in batch]
    if missing:
        raise InputError(
            f"batch envelope is missing declared header key(s): {', '.join(map(str, missing))}"
        )
    for position, row in enumerate(found):
        if not isinstance(row, Mapping):
            raise InputError("row %d of the envelope is a %s, not a mapping" % (position, type(row).__name__))
    shared = {key: batch[key] for key in keys}
    return [{**shared, **row} for row in found]
