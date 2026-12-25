"""Capability: a result that states what it could not do, so partial work is never returned as
complete.

Design problem:
    An operation over several things -- fetch five documents, check twelve rules, enrich a batch, query
    three regions -- returns what it gathered. What it did not gather has nowhere to go, so it goes
    nowhere: a swallowed timeout, a skipped region, a rule that errored, a page that 404'd. The caller
    receives a list and has no way to know it is short.

    Three consequences, in increasing order of cost:

    - **A total computed over a partial set.** Four of five documents returned, and the sum is reported
      as the sum. It is a correct sum of the wrong population, and nothing distinguishes it from a
      correct one.
    - **An emptiness read as an answer.** Every source failed, so the result is an empty list, which is
      indistinguishable from "there is genuinely nothing". The caller renders "no results found".
    - **A retry that cannot be targeted.** Something failed and the caller cannot tell what, so the only
      retry available is the whole operation -- which repeats the four that worked and may not be
      idempotent.

    So the envelope carries three things, not one: what succeeded, what was attempted and failed with the
    reason, and what was never attempted at all. The third is the one usually missing and the most
    informative -- "never attempted" means a budget ran out or a precondition failed, which is a
    different conversation from "attempted and failed".

    And `complete` has to be a property of the envelope rather than a judgement the caller makes, because
    the caller's instinct is to check whether the list is non-empty.

Shape:
    Envelope(ok, failed, skipped, attempted)
      .complete / .partial / .empty
      .require_complete()
      .merge(other)
    failure(key, reason) / skip(key, reason)
    gather(keys, run) -> Envelope

Deliberately not:
    - It does not retry. It makes a targeted retry possible by naming what failed; whether to retry is
      the caller's.
    - It does not raise on partial results, except through `require_complete()` -- because partial is
      often the right answer, and forcing an exception would make callers catch and discard it.
    - It does not aggregate values. Summing, averaging and counting are the caller's, which is the point:
      they can now do it knowing the denominator.
    - It does not classify failures as retryable. That depends on the reason and the caller's policy.

Evidence:
    Failure class 1 (a partial result reported as complete). Drawn from a survey of an agent and
    reporting estate where an honest result envelope was named as a capability, beside separate findings
    of "a KPI whose denominator is however many results arrived" and "absent and zero sharing one
    representation inside a metric".
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Hashable, Iterable, List, Mapping, NamedTuple, Tuple

__all__ = ["Envelope", "Problem", "failure", "skip", "gather", "FAILED", "SKIPPED"]

#: Attempted and did not succeed.
FAILED = "failed"
#: Never attempted -- a budget ran out, a precondition failed, a dependency was unavailable.
SKIPPED = "skipped"


class Problem(NamedTuple):
    """One thing that did not produce a value, and why.

    `kind` separates attempted-and-failed from never-attempted. They look the same in a result list and
    mean different things: the first is about the thing, the second is about the run.
    """

    key: Hashable
    kind: str
    reason: str


def failure(key: Hashable, reason: str) -> Problem:
    """A thing that was attempted and failed."""
    return Problem(key=key, kind=FAILED, reason=reason)


def skip(key: Hashable, reason: str) -> Problem:
    """A thing that was never attempted. The category usually missing entirely."""
    return Problem(key=key, kind=SKIPPED, reason=reason)


class Envelope(NamedTuple):
    """What an operation produced, and what it did not.

    `attempted` is the full population the operation set out to cover -- declared, not derived from what
    came back, because deriving it makes every run complete by definition.
    """

    ok: Dict[Hashable, Any]
    problems: List[Problem]
    attempted: int

    # ------------------------------------------------------------------ verdicts

    @property
    def complete(self) -> bool:
        """Every attempted thing produced a value. A property, not a judgement for the caller.

        The caller's instinct is to test whether the list is non-empty, which is exactly the check that
        cannot distinguish partial from whole.
        """
        return not self.problems and len(self.ok) == self.attempted

    @property
    def partial(self) -> bool:
        return bool(self.problems) and bool(self.ok)

    @property
    def empty(self) -> bool:
        """Nothing was produced. Distinct from 'there is genuinely nothing', which is complete and empty."""
        return not self.ok

    @property
    def failed(self) -> List[Problem]:
        return [problem for problem in self.problems if problem.kind == FAILED]

    @property
    def skipped(self) -> List[Problem]:
        return [problem for problem in self.problems if problem.kind == SKIPPED]

    def require_complete(self) -> Dict[Hashable, Any]:
        """The values, or raise if anything is missing.

        For the caller that genuinely cannot proceed on a partial set -- a reconciliation, a total, a
        migration. Raising here is better than the caller checking, because the check is easy to omit and
        this is not.
        """
        if not self.complete:
            raise ValueError(
                f"{len(self.ok)} of {self.attempted} produced a value; "
                f"{len(self.failed)} failed, {len(self.skipped)} never attempted: "
                + "; ".join(f"{problem.key}={problem.reason}" for problem in self.problems[:5])
            )
        return dict(self.ok)

    def describe(self) -> str:
        """A line that always carries the denominator."""
        parts = [f"{len(self.ok)}/{self.attempted} produced"]
        if self.failed:
            parts.append(f"{len(self.failed)} failed")
        if self.skipped:
            parts.append(f"{len(self.skipped)} never attempted")
        return ", ".join(parts)

    def merge(self, other: "Envelope") -> "Envelope":
        """Combine two envelopes, as when one operation runs in stages.

        Raises on a key present in both `ok` maps, because two values for one key means the stages
        overlapped and one of them is being silently discarded.
        """
        clash = set(self.ok) & set(other.ok)
        if clash:
            raise ValueError(
                f"both envelopes produced {', '.join(repr(key) for key in sorted(clash, key=repr))}; "
                "one value would be silently discarded"
            )
        return Envelope(
            ok={**self.ok, **other.ok},
            problems=self.problems + other.problems,
            attempted=self.attempted + other.attempted,
        )


def gather(
    keys: Iterable[Hashable],
    run: Callable[[Hashable], Tuple[bool, Any]],
) -> Envelope:
    """Run `run` over `keys` and collect an honest envelope.

    `run(key)` returns `(ok, value_or_reason)`: True with the value, or False with the reason it failed.
    An exception from `run` is caught and recorded as a failure for that key -- one key's exception must
    not discard the work already gathered, which is the behaviour of a plain loop.

    `attempted` is the length of `keys`, so a key that raised still counts in the denominator.
    """
    produced: Dict[Hashable, Any] = {}
    problems: List[Problem] = []
    count = 0

    for key in keys:
        count += 1
        try:
            succeeded, payload = run(key)
        except Exception as error:  # noqa: BLE001 - one key's failure must not discard the rest
            problems.append(failure(key, f"{type(error).__name__}: {error}"))
            continue
        if succeeded:
            produced[key] = payload
        else:
            problems.append(failure(key, str(payload)))

    return Envelope(ok=produced, problems=problems, attempted=count)
