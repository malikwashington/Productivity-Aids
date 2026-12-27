"""Capability: read a chunked stream under a TOTAL deadline, without discarding an answer that
actually finished.

Design problem:
    A timeout passed to a socket, a request library or a subprocess pipe bounds one operation, not
    the transfer. Connect under the limit, TLS under the limit, headers under the limit, then every
    individual read under the limit -- and the whole call runs for as long as the peer cares to drip
    bytes. Each step is legal; there is no step at which anything is wrong. The call simply never
    returns, holds its worker, and the only symptom is that throughput quietly collapses under a slow
    or hostile counterparty. It is not a hang that a per-operation timeout can see, because nothing
    ever times out.

    The naive fix -- abort the moment the clock passes the deadline -- creates the opposite bug. A
    response whose last chunk arrived just after the deadline is complete: the bytes are in hand and
    throwing them away turns a successful call into a retry, and a retry of a non-idempotent request
    into a duplicate side effect. Lateness alone is not a reason to discard a finished answer.

    So the rule has two halves, and both matter: stop when the deadline has passed *and* more data is
    still expected; return the bytes when the stream has ended, however late that was. Deciding
    "still expected" needs a signal from the stream itself, which is why completeness is injected
    rather than guessed -- a reader that assumes it can tell would get it wrong for exactly the
    stream shapes this is meant to protect against.

    Two consequences follow from that, and they are the contract rather than footnotes. The deadline
    is only consulted after a chunk that carried data, so the final empty read -- the one that proves
    the stream ended -- is never the thing that fails, and a transfer whose last byte arrived in time
    is returned no matter how long the end-of-stream took to surface. But with no `is_complete`
    signal, a chunk that carried data and arrived past the deadline does raise, even if the stream
    happened to be finished: the only way to find out would be another read, and that read is exactly
    the one that might never return. Supplying `is_complete` is what buys back "complete but late is
    kept" in that case, and it is worth supplying wherever the transport knows.

Shape:
    ReadDeadlineExceeded
    read_within(read, *, deadline, now=time.monotonic, chunk=65536, is_complete=None) -> bytes

    read(n) -> bytes; returning b"" means the stream ended.
    is_complete() -> bool, optional. True means the stream has delivered everything it promised
    (a known content length is satisfied, the connection closed), so a late finish is kept.

Deliberately not:
    - It does not open, close or own the stream, and it does not retry. The caller decides that a
      deadline breach means retry, fail, or fall back.
    - It does not cap total size. A byte budget is a separate policy with a separate failure mode,
      and a caller reading from an untrusted peer needs both: wrap this, or stop the loop from
      is_complete. Combining them here would make one knob that cannot be set independently.
    - It does not decode, parse or validate. Bytes in, bytes out.
    - It does not read a clock of its own. `now` is injected, so the behaviour is testable without
      sleeping and a caller can share one monotonic clock across a whole request budget.
    - It does not convert a deadline into a per-operation timeout. Both are needed; this is the one
      the transport cannot give you.

Evidence:
    Failure class 2 (a bound that does not bind). Drawn from a stdlib HTTP client whose body read
    runs in chunks against a deadline computed before the request, raising only when the clock has
    passed and the response has not closed itself -- so a body that is complete is always returned,
    even when it came late.
"""
from __future__ import annotations

import time
from typing import Callable, List, Optional

from ground_rules.errors import Unsatisfied
from ground_rules.require import require_count, require_finite

__all__ = ["ReadDeadlineExceeded", "read_within"]


class ReadDeadlineExceeded(Unsatisfied, TimeoutError):
    """The stream was still delivering data after the total deadline passed.

    An Unsatisfied (a failed requirement, exit 1) and still a TimeoutError, so callers that already
    classify timeouts as retryable keep working without knowing about this capability.
    """


def read_within(
    read: Callable[[int], bytes],
    *,
    deadline: float,
    now: Callable[[], float] = time.monotonic,
    chunk: int = 65536,
    is_complete: Optional[Callable[[], bool]] = None,
) -> bytes:
    """Read `read` to its end and return the bytes, or raise once the deadline has passed with more
    still to come.

    `deadline` is a value on the same clock as `now` -- with the default, `time.monotonic() + budget`
    at the moment the budget starts. A monotonic clock is the right one: a wall clock can step
    backwards and turn a deadline into an unbounded wait.

    The check happens after each chunk that carried data, never before a read and never after the
    empty read that ends the stream. So an already-expired deadline still gets one attempt rather
    than failing without touching the stream, and a stream whose end-of-stream surfaces late still
    returns its bytes. When `is_complete` is given and returns True, the stream has delivered
    everything it promised and the bytes are returned however late they are.
    """
    require_count(chunk, what="chunk", minimum=1)
    # A NaN deadline is never passed, so the check below would never fire: the unbounded read it exists to stop.
    require_finite(deadline, what="deadline")

    chunks: List[bytes] = []
    while True:
        block = read(chunk)
        if not block:
            # The stream ended. Lateness is irrelevant: these bytes are the whole answer.
            return b"".join(chunks)
        chunks.append(block)
        if now() > deadline and not (is_complete is not None and is_complete()):
            raise ReadDeadlineExceeded(
                f"stream passed its total deadline after {len(chunks)} chunks "
                f"({sum(len(c) for c in chunks)} bytes) with more still to come"
            )
