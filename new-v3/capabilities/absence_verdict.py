"""Prove a thing is absent, rather than failing to find it.

Capability
    Return a tri-state verdict -- present, proven absent, or could-not-read --
    over several sources, where the verdict's freshness is the *oldest* source's
    and the first failing source is named.

Design problem
    "Not found" is two different answers wearing one word.  Either the thing is
    genuinely not there, or the lookup did not work -- the source was
    unreachable, stale, truncated, filtered, or answered about something else.
    A caller that treats them alike will create a duplicate, re-run an
    irreversible step, or report a clean sweep over a source it never read.

    Three rules make the difference checkable:

      * every source must be readable *and* fresh.  A source read successfully
        an hour past its agreed staleness window has not been read for this
        purpose.
      * the verdict's timestamp is the minimum over the sources, because a
        conclusion is only as fresh as its stalest input.  Taking the newest --
        which is the natural thing to do -- makes one freshly-read source vouch
        for all the others.
      * absence needs a *witness*: proof that the lookup mechanism works at all.
        A query that would return nothing for a key known to exist proves
        nothing about a key that might not.  Without that check, a broken filter
        reads as a universe of absences.

Shape
    Source(name, read_at, found, readable)
    proven_absent(sources, *, key_resolves, now, sla_seconds) -> Verdict

    ``key_resolves`` is the witness: a callable answering whether a known-present
    control key is found by the same mechanism.

Deliberately not
    Does not act on the verdict -- it is returned for a caller to gate on, so the
    decision and the evidence stay separable.  Does not sample a clock.  Does not
    read any source.  Does not let a single readable source carry the others.

Evidence
    Failure class 5 (asserting more than you know) and class 1.  Observed where a
    filtered query returned nothing for every key and the absence was acted on.
"""

from __future__ import annotations

from typing import Callable, NamedTuple, Optional, Sequence

PRESENT = "present"
PROVEN_ABSENT = "proven-absent"
COULD_NOT_READ = "could-not-read"


class Source(NamedTuple):
    name: str
    read_at: Optional[float]  # None means never read
    found: bool
    readable: bool = True


class Verdict(NamedTuple):
    state: str
    first_failure: Optional[str]
    oldest_read_at: Optional[float]
    reason: str

    @property
    def absent(self) -> bool:
        return self.state == PROVEN_ABSENT


def proven_absent(
    sources: Sequence[Source],
    *,
    key_resolves: Callable[[], bool],
    now: float,
    sla_seconds: float,
) -> Verdict:
    """Decide whether the thing is genuinely absent from every source.

    ``now`` is supplied, never sampled.  The order of blame is fixed: an
    unreadable source is reported before a stale one, and both before any
    conclusion about absence.
    """
    if not sources:
        return Verdict(
            COULD_NOT_READ,
            None,
            None,
            "no sources were consulted; absence over an empty source set is not proof",
        )
    if sla_seconds <= 0:
        raise ValueError("the staleness window must be positive")

    for source in sources:
        if not source.readable:
            return Verdict(
                COULD_NOT_READ,
                source.name,
                None,
                "source %r could not be read; not-found from it is not absence"
                % source.name,
            )

    for source in sources:
        if source.read_at is None:
            return Verdict(
                COULD_NOT_READ,
                source.name,
                None,
                "source %r has never been read" % source.name,
            )
        age = now - source.read_at
        if age > sla_seconds:
            return Verdict(
                COULD_NOT_READ,
                source.name,
                source.read_at,
                "source %r was read %.0fs ago, past its %.0fs window; it has not been "
                "read for this purpose" % (source.name, age, sla_seconds),
            )
        if age < 0:
            return Verdict(
                COULD_NOT_READ,
                source.name,
                source.read_at,
                "source %r reports a read time in the future; that is a clock fault, "
                "not freshness" % source.name,
            )

    # A conclusion is only as fresh as its stalest input.
    oldest = min(source.read_at for source in sources)

    found_in = [source.name for source in sources if source.found]
    if found_in:
        return Verdict(
            PRESENT,
            None,
            oldest,
            "found in %s" % ", ".join(found_in),
        )

    if not key_resolves():
        return Verdict(
            COULD_NOT_READ,
            "<witness>",
            oldest,
            "the control key does not resolve through the same mechanism, so a "
            "not-found result proves nothing; a broken filter reads as a universe "
            "of absences",
        )

    return Verdict(
        PROVEN_ABSENT,
        None,
        oldest,
        "absent from all %d source(s), each read within its window, with the lookup "
        "mechanism witnessed" % len(sources),
    )
