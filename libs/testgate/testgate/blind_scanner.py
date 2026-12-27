"""Capability: prove a scanner can still see, by planting a canary -- so "the forbidden thing is absent"
is never satisfied by a scanner that is blind.

Design problem:
    A negative assertion is the weakest kind of evidence and the most commonly trusted. "No secrets in
    the bundle", "no debug flags in the build", "no personal data in the export", "no `.only` in the test
    suite" -- each is satisfied by a clean artifact *and* by a scanner that can no longer see anything.

    The blindness arrives quietly, and never as an error:

    - **The folder was renamed.** The build moved from `dist/` to `build/`, the scanner still points at
      `dist/`, and `rglob` over a path that does not exist yields nothing. Zero hits. Green.
    - **The extension list went stale.** The bundler started emitting `.mjs`, the scanner looks at `.js`.
      Zero hits over the files that matter.
    - **The pattern stopped matching.** A minifier changed its output, a key was renamed, a format moved
      from `KEY=value` to `KEY: value`. The pattern is still correct for the old shape.
    - **The scan runs before the build.** The tree is empty. Zero hits, in a stage that takes two
      seconds and has been green for a year.

    A passing negative scan is therefore not evidence until the scanner has been shown to find something.
    Planting a canary -- a synthetic instance of exactly what is forbidden, in the place the scan looks --
    and requiring the scan to report it is the only check that distinguishes clean from blind. It costs
    one extra scan and it converts the most-trusted weakest assertion into a real one.

    The canary must be shaped like the real thing and must be removed afterwards whether or not the
    assertion passed, which is why the planting is the caller's and the verification is here: this cannot
    guarantee cleanup of something it created in someone else's tree.

Shape:
    Blind                                         -- the canary was not found; the scan proves nothing
    Found(where, line, excerpt)
    verify(*, canary_hits) -> None                -- raises Blind when the canary was not seen
    assert_absent(hits, canary_hits) -> None      -- raises Blind or Present
    report(hits, canary_hits) -> str              -- the log line, naming both numbers
    Present                                       -- carries .hits

    Both are Unsatisfied: Blind is INCONCLUSIVE (nothing was shown) and Present is FAIL. Hit lists
    are sequences of Found; a lone string is not one.

Deliberately not:
    - It does not build, walk a tree, or read files. The scan is the caller's; this is the rule that
      makes its negative answer mean something.
    - It does not plant or remove the canary. Writing into the caller's tree -- and guaranteeing cleanup
      on every exit path, including a crash -- is the caller's responsibility and cannot be delegated.
    - It does not decide what is forbidden. That is policy, and a built-in list would be the next thing to
      go stale.
    - It does not reason about reachability. Whether the forbidden content is reachable at runtime is a
      separate argument; bytes in the artifact are the question here.

Evidence:
    Failure class 1 (something that did not run reporting success) and class 5. Drawn from a survey
    observing that a negative assertion is "satisfied both by a clean artifact and by a scanner that can
    no longer see anything -- a renamed folder, a changed path regex, a mistyped root", with the canary
    probe named as the fix that makes a passing scan non-vacuous.
"""
from __future__ import annotations

from typing import Iterable, List, NamedTuple, Sequence

from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_sequence_not_str
from ground_rules.verdict import FAIL, INCONCLUSIVE

__all__ = ["Blind", "Present", "Found", "verify", "assert_absent", "report"]


class Blind(Unsatisfied):
    """The canary was not found, so the scan proves nothing about the real content.

    Unsatisfied and INCONCLUSIVE because the defect is in the check, not the artifact. The response is
    to fix the scanner -- its root, its extensions, its pattern, or when it runs -- never to accept the
    result.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, verdict=INCONCLUSIVE)


class Present(Unsatisfied):
    """Forbidden content is in the artifact. `.hits` carries where, truncated."""

    def __init__(self, hits: Sequence["Found"]) -> None:
        self.hits = list(hits)
        shown = ", ".join(f"{hit.where}:{hit.line}" for hit in self.hits[:3])
        more = f" (+{len(self.hits) - 3} more)" if len(self.hits) > 3 else ""
        super().__init__(f"{len(self.hits)} forbidden hit(s): {shown}{more}", verdict=FAIL, result=self.hits)


class Found(NamedTuple):
    """One hit. `excerpt` is deliberately short -- a scan report is not a place to reproduce a secret."""

    where: str
    line: int
    excerpt: str

    @classmethod
    def at(cls, where: str, line: int, text: str, *, width: int = 60) -> "Found":
        return cls(where=where, line=line, excerpt=str(text)[:width])


def _hits(value: object, what: str) -> List[Found]:
    """The hits as a list of Found, or InputError: a lone string iterates into characters, not hits."""
    found = require_sequence_not_str(value, what=what)
    for hit in found:
        if not isinstance(hit, Found):
            raise InputError("%s holds %s, not Found" % (what, type(hit).__name__))
    return list(found)


def verify(*, canary_hits: Iterable[Found]) -> None:
    """Require that the planted canary was found. Raises Blind when it was not.

    Call this with the result of scanning a tree into which a canary has been planted. A scan that finds
    nothing there is a scan that would also find nothing if the real forbidden content were present, so
    its negative answer about the real content carries no information.
    """
    if not _hits(canary_hits, "canary_hits"):
        raise Blind(
            "the planted canary was not found, so this scan cannot distinguish a clean artifact from "
            "a blind scanner; check the root it scans, its extension list, its pattern, and whether it "
            "runs before or after the build"
        )


def assert_absent(hits: Iterable[Found], canary_hits: Iterable[Found]) -> None:
    """The whole assertion: the canary must be found, and the real content must not be.

    Order matters. The canary is checked first, so a run where the scanner is blind reports *that*
    rather than reporting a clean artifact -- a Blind failure and a Present failure send someone to
    completely different places, and the blind one is the more urgent of the two because it invalidates
    every previous green run as well as this one.
    """
    canary = _hits(canary_hits, "canary_hits")
    real = _hits(hits, "hits")
    verify(canary_hits=canary)
    if real:
        raise Present(real)


def report(hits: Sequence[Found], canary_hits: Sequence[Found]) -> str:
    """A line for the log, stating both numbers -- so a clean run is evidence rather than silence.

    "0 forbidden hits" says nothing; "0 forbidden hits, canary found (1 hit)" says the scanner looked.
    """
    hits, canary_hits = _hits(hits, "hits"), _hits(canary_hits, "canary_hits")
    seen = len(canary_hits)
    if not seen:
        return f"BLIND: {len(hits)} forbidden hit(s), canary NOT found -- the scan proves nothing"
    verdict = "FAIL" if hits else "OK"
    return f"{verdict}: {len(hits)} forbidden hit(s), canary found ({seen} hit(s))"
