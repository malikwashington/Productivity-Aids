"""Capability: fold a stream of frames into one result that absorbs everything after the terminal frame
and counts what it dropped.

Design problem:
    A streamed response -- tokens from a model, events from a job, chunks from a long operation -- is a
    sequence of frames that has to become one answer. Written as an accumulating loop, four things go
    wrong, and each produces a plausible result rather than an error.

    - **Frames arrive after the end.** A terminal frame says the work finished, and then a keep-alive, a
      duplicate, or a late retry arrives. The loop appends it, so the final answer has text after its own
      conclusion, or a second conclusion contradicting the first. The stream has to become *absorbing*:
      once terminal, every later frame is ignored, not appended.
    - **The partial is shown as the answer.** A draft accumulated for progress display is the same
      variable the caller reads at the end, so an interrupted stream yields a truncated answer that
      reads as complete. The draft and the final have to be separate fields, and the final must be
      absent until a terminal frame sets it -- so "the stream stopped early" is expressible.
    - **A malformed frame kills the fold, or is silently skipped.** Dying loses the frames already
      gathered. Skipping silently means a stream that dropped half its content reports success. The
      third option is the right one: drop the frame and *count* it, so a silent discard becomes an
      observable number.
    - **An error frame is treated as just another frame.** The error is appended to the draft and the
      stream continues, so the answer contains an error message as content.

Shape:
    WORKING / FINAL / ERROR
    Reduction(state, draft, final, error, frames, dropped, absorbed)
      .ok / .display
    reduce(frames, *, classify) -> Reduction

    classify(frame) -> (kind, payload) where kind is one of "chunk", "final", "error", or "drop".

Deliberately not:
    - It does not parse frames. `classify` is the caller's, because frame shapes differ per provider and
      the folding rule does not.
    - It does not render. `display` says *whether* to show the draft, never how.
    - It does not retry, reconnect or time out. A stream that stops without a terminal frame leaves the
      reduction in WORKING, which is the honest state and the signal a caller acts on.
    - It does not validate the final payload. Whether the answer is any good is the caller's.

Evidence:
    Failure class 1 (a partial result reported as complete). Named in a survey as "fold frames into
    (state, draft, final, error); after a terminal frame ignore every later frame; render the draft only
    while working and before a final answer exists; drop a frame failing its per-type predicate and count
    the drops so a silent discard is observable."
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, List, NamedTuple, Optional, Tuple

__all__ = ["WORKING", "FINAL", "ERROR", "CHUNK", "DROP", "Reduction", "reduce"]

#: No terminal frame yet. The draft is partial and the final is absent.
WORKING = "working"
#: A terminal frame set the answer. Every later frame is absorbed.
FINAL = "final"
#: A terminal error frame. Also absorbing: nothing after it can rescue the stream.
ERROR = "error"

#: classify() kinds.
CHUNK = "chunk"
DROP = "drop"


class Reduction(NamedTuple):
    """The folded stream.

    `final` is None until a terminal frame sets it, which is what makes "the stream stopped early"
    expressible -- a truncated draft and a complete answer are different fields rather than the same
    variable at different times.

    `dropped` counts frames that failed their predicate, and `absorbed` counts frames that arrived after
    the terminal one. Both are normally zero; a non-zero value in either is the kind of thing that is
    invisible without being counted.
    """

    state: str
    draft: str
    final: Optional[Any]
    error: Optional[Any]
    frames: int
    dropped: int
    absorbed: int

    @property
    def ok(self) -> bool:
        """A terminal success frame arrived. WORKING is not success -- the stream stopped early."""
        return self.state == FINAL

    @property
    def display(self) -> bool:
        """Whether the draft should be shown: only while working, and only if there is any.

        Once a final exists the draft is superseded, and showing both is how a user sees an answer
        followed by a partial copy of itself.
        """
        return self.state == WORKING and bool(self.draft)


def reduce(
    frames: Iterable[Any],
    *,
    classify: Callable[[Any], Tuple[str, Any]],
) -> Reduction:
    """Fold `frames` into one Reduction.

    `classify(frame)` returns `(kind, payload)`:

    - `"chunk"`  -- append the payload (coerced to text) to the draft;
    - `"final"`  -- set the answer and become absorbing;
    - `"error"`  -- set the error and become absorbing;
    - `"drop"`   -- a frame that failed its predicate; counted, never appended.

    Every frame after a terminal one is counted in `absorbed` and otherwise ignored, including another
    terminal frame -- a second conclusion does not replace the first, because the first is what the
    caller may already have acted on.

    Raises ValueError for an unknown kind, since a classifier returning something unexpected would
    otherwise have its frames silently discarded, which is the behaviour being replaced.
    """
    draft: List[str] = []
    final: Optional[Any] = None
    error: Optional[Any] = None
    state = WORKING
    count = 0
    dropped = 0
    absorbed = 0

    for frame in frames:
        count += 1
        if state != WORKING:
            absorbed += 1
            continue

        kind, payload = classify(frame)
        if kind == CHUNK:
            draft.append("" if payload is None else str(payload))
        elif kind == FINAL:
            final = payload
            state = FINAL
        elif kind == ERROR:
            error = payload
            state = ERROR
        elif kind == DROP:
            dropped += 1
        else:
            raise ValueError(
                f"classify returned unknown kind {kind!r}; expected one of "
                f"{CHUNK!r}, {FINAL!r}, {ERROR!r}, {DROP!r} -- an unknown kind would have its frames "
                "silently discarded"
            )

    return Reduction(
        state=state,
        draft="".join(draft),
        final=final,
        error=error,
        frames=count,
        dropped=dropped,
        absorbed=absorbed,
    )
