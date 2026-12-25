"""Verify a hash chain before appending to it, and seal it from somewhere else.

Capability
    Verify a chain of linked records from its last intact checkpoint, refuse to
    append over a chain that does not verify, permit a null predecessor link only
    on the first record, and keep the sealer separate from the writer.

Design problem
    A chain of records where each links to the digest of the one before is
    tamper-evident only if somebody checks it.  Four details decide whether the
    chain is evidence or decoration:

      * verification must happen **before** the append.  Appending first and
        verifying later means a broken chain has one more valid-looking record on
        top of it, and the break is now harder to date.
      * a null predecessor must be permitted **once**.  If a null link is always
        accepted, removing a prefix of the chain and nulling the new head's link
        produces a chain that verifies perfectly and is missing its history.
      * the sealer must not be the writer.  A component that can both append and
        declare the chain sealed can rewrite and re-seal, and the seal then
        attests only that the sealer was willing.
      * verification from the beginning gets slow and then gets skipped.  Anchored
        at the last intact checkpoint it stays cheap, which is what keeps it
        running.

Shape
    Record(index, payload_digest, previous_digest, digest)
    verify(records, *, from_checkpoint=None) -> Report
    link(records, payload_digest, *, digest_of) -> Record  (verifies first)
    seal(records, *, sealer, writer) -> Seal               (refuses writer == sealer)

Deliberately not
    Does not compute payload digests -- that function is injected.  Does not
    write or persist.  Does not repair a broken chain.  Does not accept a null
    predecessor anywhere but at index zero.  Does not let one identity both write
    and seal.

Evidence
    Failure class 3 (evidence that does not describe what shipped) and class 4.
    Observed where appends happened before verification, so each break carried
    valid-looking records above it.
"""

from __future__ import annotations

from typing import Callable, NamedTuple, Optional, Sequence, Tuple

INTACT = "intact"
BROKEN = "broken"
EMPTY = "empty"


class Record(NamedTuple):
    index: int
    payload_digest: str
    previous_digest: Optional[str]
    digest: str


class Break(NamedTuple):
    index: int
    detail: str


class Report(NamedTuple):
    status: str
    breaks: Tuple[Break, ...]
    verified_from: int
    verified_to: int

    @property
    def ok(self) -> bool:
        return self.status in (INTACT, EMPTY)

    @property
    def last_intact_index(self) -> Optional[int]:
        if not self.breaks:
            return self.verified_to
        return self.breaks[0].index - 1


class Seal(NamedTuple):
    head_index: int
    head_digest: str
    sealer: str


class ChainBroken(ValueError):
    """An append or a seal was attempted over a chain that does not verify."""


def verify(
    records: Sequence[Record], *, from_checkpoint: Optional[int] = None
) -> Report:
    """Verify the chain, optionally anchored at a known-intact index.

    Anchoring keeps verification cheap, which is what keeps it running.  The
    anchor must be an index the caller has independently established as intact --
    typically the last seal.
    """
    if not records:
        return Report(EMPTY, (), 0, 0)

    ordered = sorted(records, key=lambda record: record.index)
    start = 0
    if from_checkpoint is not None:
        if from_checkpoint < 0:
            raise ValueError("the checkpoint index must not be negative")
        start = next(
            (position for position, record in enumerate(ordered) if record.index >= from_checkpoint),
            len(ordered),
        )

    breaks = []
    previous: Optional[Record] = ordered[start - 1] if start > 0 else None

    for position in range(start, len(ordered)):
        record = ordered[position]

        if previous is None:
            if record.index != 0 and from_checkpoint is None:
                breaks.append(
                    Break(record.index, "the chain does not begin at index 0")
                )
            if record.previous_digest is not None and record.index == 0:
                breaks.append(
                    Break(record.index, "the first record carries a predecessor link")
                )
        else:
            if record.index != previous.index + 1:
                breaks.append(
                    Break(
                        record.index,
                        "index jumps from %d to %d; records are missing"
                        % (previous.index, record.index),
                    )
                )
            if record.previous_digest is None:
                breaks.append(
                    Break(
                        record.index,
                        "a null predecessor link above index 0; accepting this anywhere "
                        "else lets a prefix be removed and the new head nulled, "
                        "producing a chain that verifies and is missing its history",
                    )
                )
            elif record.previous_digest != previous.digest:
                breaks.append(
                    Break(
                        record.index,
                        "links to %s, but the preceding record's digest is %s"
                        % (record.previous_digest, previous.digest),
                    )
                )

        previous = record

    return Report(
        BROKEN if breaks else INTACT,
        tuple(breaks),
        ordered[start].index if start < len(ordered) else 0,
        ordered[-1].index,
    )


def link(
    records: Sequence[Record],
    payload_digest: str,
    *,
    digest_of: Callable[[int, str, Optional[str]], str],
    from_checkpoint: Optional[int] = None,
) -> Record:
    """Build the next record, verifying the chain first.

    Raises ``ChainBroken`` rather than appending over a chain that does not
    verify: one more valid-looking record on top makes the break harder to date.
    """
    report = verify(records, from_checkpoint=from_checkpoint)
    if not report.ok:
        raise ChainBroken(
            "refusing to append: the chain breaks at index %d (%s)"
            % (report.breaks[0].index, report.breaks[0].detail)
        )

    if not records:
        index, previous_digest = 0, None
    else:
        head = max(records, key=lambda record: record.index)
        index, previous_digest = head.index + 1, head.digest

    return Record(index, payload_digest, previous_digest, digest_of(index, payload_digest, previous_digest))


def seal(
    records: Sequence[Record],
    *,
    sealer: str,
    writer: str,
    from_checkpoint: Optional[int] = None,
) -> Seal:
    """Seal the chain at its head, refusing when the sealer is also the writer.

    A component that can both append and seal can rewrite and re-seal, and the
    seal then attests only that the sealer was willing.
    """
    if not sealer or not writer:
        raise ValueError("both the sealer and the writer must be named")
    if sealer == writer:
        raise ValueError(
            "the sealer and the writer are the same identity (%r); a component that "
            "can both append and seal can rewrite and re-seal" % sealer
        )
    if not records:
        raise ChainBroken("refusing to seal an empty chain")

    report = verify(records, from_checkpoint=from_checkpoint)
    if not report.ok:
        raise ChainBroken(
            "refusing to seal: the chain breaks at index %d" % report.breaks[0].index
        )

    head = max(records, key=lambda record: record.index)
    return Seal(head.index, head.digest, sealer)
