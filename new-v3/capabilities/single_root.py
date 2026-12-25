"""Capability: refuse a name that more than one resolver can resolve, because a static check passing
then says nothing about what the runtime will do.

Design problem:
    A name gets resolved to a thing: an import alias to a directory, an environment label to a
    connection, a short name to a service endpoint, a config key to a value. The trouble starts when
    *two independent mechanisms* can resolve the same name -- a build tool's path mapping and the
    runtime loader's, an environment variable and a config file, a local override and a central
    registry.

    While they agree, everything works and nothing reveals that there are two. When they disagree:

    - **A green static check proves nothing.** The typechecker, linter or validator resolved the name
      its way and was satisfied. The runtime resolves it the other way and loads something else. The
      check did not fail to catch the bug; it checked a different program.
    - **The answer depends on where you ask.** "Which environment am I pointing at" gets a different
      answer from the test harness, the application, the deploy script and the dashboard -- all
      correct, each by its own resolver. An incident spent reconciling four true answers is the usual
      way this is discovered.
    - **A stale target keeps resolving.** One of the candidate roots is a retired, backup or legacy
      copy that still exists on disk. It resolves fine. The code that runs is the old code, and
      every test of the new code passes because the test resolver picks the new one.

    None of this is fixed by validating the values -- the values are fine. It is fixed by refusing the
    *ambiguity*: for each name, exactly one candidate may exist. Where more than one does, resolution
    is undecidable and the only honest answer is to stop. And a candidate whose path looks retired is
    worth reporting even when it is the only one, because resolving into a superseded tree is a defect
    whether or not anything else competes with it.

Shape:
    RETIRED_MARKERS                               -- substrings suggesting a superseded target
    Ambiguity(name, reason, candidates)
    check(mapping, *, exists, retired_markers=RETIRED_MARKERS) -> list[Ambiguity]
    resolve(name, mapping, *, exists) -> str      (the single live candidate, or raise)

    `mapping` is {name: [candidate, ...]} -- every target a resolver could choose.
    `exists(candidate) -> bool` is injected, so this never touches a filesystem.

Deliberately not:
    - It does not resolve modules, paths or endpoints itself, and it does not touch disk. `exists` is
      injected, which is what makes it testable and what keeps it usable for endpoints and registry
      keys as well as paths.
    - It does not rank candidates or pick a winner. Picking one is what the two resolvers already do
      differently; a third opinion does not help.
    - It does not validate the target. Whether the thing a name resolves to is correct is a different
      check -- this establishes only that there is exactly one of it.
    - It does not detect two *writers* of one value. That is the dual problem and needs a different
      mechanism.

Evidence:
    Failure class 6 (trusting a channel that does not carry the guarantee) and class 1. Drawn from a
    survey that found a path alias resolving to two existing roots, one of them a retired tree inside
    the collector's scope so superseded copies ran nightly -- in the same estate that produced "five
    different answers to which environment am I running against".
"""
from __future__ import annotations

import re
from typing import Callable, Iterable, List, Mapping, NamedTuple, Sequence

__all__ = ["RETIRED_MARKERS", "Ambiguity", "Ambiguous", "check", "resolve"]

#: Substrings that suggest a target has been superseded. Matched case-insensitively anywhere in the
#: candidate. Deliberately broad: a false positive costs one comment in review, and a false negative
#: costs a night of running the old code.
RETIRED_MARKERS: Sequence[str] = (
    "backup",
    "retired",
    "legacy",
    "old",
    "deprecated",
    "copy",
    "_bak",
    "archive",
    "superseded",
    "nopages",
)

AMBIGUOUS = "ambiguous"
RETIRED = "retired"
MISSING = "missing"


class Ambiguity(NamedTuple):
    """One name that cannot be resolved safely, and why.

    `reason` is one of AMBIGUOUS (more than one live candidate), RETIRED (a live candidate looks
    superseded) or MISSING (no live candidate at all). Three reasons because the fixes differ: delete
    a root, repoint a mapping, or restore a target.
    """

    name: str
    reason: str
    candidates: List[str]

    def describe(self) -> str:
        if self.reason == AMBIGUOUS:
            return (
                f"{self.name}: resolves to {len(self.candidates)} existing roots, so a static check "
                f"and the runtime may disagree: {', '.join(self.candidates)}"
            )
        if self.reason == RETIRED:
            return f"{self.name}: resolves into a retired-looking target: {', '.join(self.candidates)}"
        return f"{self.name}: no candidate exists; nothing resolves it"


class Ambiguous(ValueError):
    """`resolve` was asked for a name that does not have exactly one live candidate."""


def check(
    mapping: Mapping[str, Iterable[str]],
    *,
    exists: Callable[[str], bool],
    retired_markers: Sequence[str] = RETIRED_MARKERS,
) -> List[Ambiguity]:
    """Every name in `mapping` that cannot be resolved safely, sorted by name.

    A name with two or more existing candidates is AMBIGUOUS. A name whose existing candidate matches
    a retired marker is RETIRED -- reported even when it is the only candidate, because resolving into
    a superseded tree is a defect on its own. A name with no existing candidate is MISSING.

    Candidates that do not exist are not ambiguity: a mapping may legitimately list fallbacks, and
    only the ones actually present compete.
    """
    # An empty marker list must disable the check, not match everything: "|".join(()) is the empty
    # pattern, and an empty pattern matches every string.
    pattern = (
        re.compile("|".join(re.escape(marker) for marker in retired_markers), re.IGNORECASE)
        if retired_markers
        else None
    )
    found: List[Ambiguity] = []

    for name in sorted(mapping):
        candidates = [str(candidate) for candidate in mapping[name]]
        live = [candidate for candidate in candidates if exists(candidate)]

        if not live:
            found.append(Ambiguity(name, MISSING, sorted(candidates)))
            continue
        if len(live) > 1:
            found.append(Ambiguity(name, AMBIGUOUS, sorted(live)))
        if pattern is not None:
            stale = sorted(candidate for candidate in live if pattern.search(candidate))
            if stale:
                found.append(Ambiguity(name, RETIRED, stale))
    return found


def resolve(name: str, mapping: Mapping[str, Iterable[str]], *, exists: Callable[[str], bool]) -> str:
    """The single live candidate for `name`, or raise Ambiguous.

    Use it where code actually needs the value, so the ambiguity is refused at the point of use rather
    than only in a scan somebody might not run. Raising rather than picking is the whole point: there
    is no correct choice between two roots that two resolvers already choose differently.
    """
    if name not in mapping:
        raise Ambiguous(f"{name!r} is not in the mapping")
    live = [str(candidate) for candidate in mapping[name] if exists(str(candidate))]
    if not live:
        raise Ambiguous(f"{name!r} has no existing candidate; nothing resolves it")
    if len(live) > 1:
        raise Ambiguous(
            f"{name!r} resolves to {len(live)} existing roots ({', '.join(sorted(live))}); "
            "remove one, because no choice here can match what every resolver will do"
        )
    return live[0]
