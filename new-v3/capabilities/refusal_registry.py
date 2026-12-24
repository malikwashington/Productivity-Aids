"""One way to make any fake refuse, with unconsumed injections failing at teardown.

Capability
    A single refusal interface across every test double -- refuse the next N calls
    matching a predicate -- with one shared injected clock, and an assertion that
    every queued refusal was actually consumed.

Design problem
    Every fake in a suite grows its own way of failing: one takes a
    ``fail_next`` flag, one raises when a magic argument appears, one has a list
    of responses you index into.  Three consequences, all of which show up as
    untested failure paths:

      * writing a failure test is more work than writing a success test, so the
        failure paths are the ones that go untested -- which is backwards, since
        the failure paths are where the bugs are.
      * each fake has its own notion of time, so a timeout test against one fake
        tells you nothing about another.
      * a refusal queued and never consumed passes silently.  The test asserted
            the caller handled a failure that never happened, and it is green.
        This is the worst of the three, because the test *looks* like coverage of
        the failure path and is coverage of the success path.

    The last one is why teardown has to assert consumption.  A queued-and-unused
    refusal is a test that proved the opposite of what it claims.

Shape
    Registry(clock)
    refuse_next(registry, fake, outcome, times=1, **match) -> registry
    consume(registry, fake, **call) -> outcome | None
    assert_consumed(registry) -> None     (call at teardown)

Deliberately not
    Does not implement any fake.  Does not provide a clock -- one is injected and
    shared, so every fake's notion of time is the same one.  Does not let an
    unconsumed refusal pass.  Does not match on anything the caller did not
    declare.

Evidence
    Failure class 1 (silent success).  Observed where a queued failure was never
    triggered and the test asserting the caller's error handling passed green.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, NamedTuple, Optional, Sequence, Tuple


class Injection(NamedTuple):
    fake: str
    outcome: Any
    remaining: int
    match: Mapping[str, Any]
    consumed: int = 0

    def matches(self, call: Mapping[str, Any]) -> bool:
        return all(call.get(key) == value for key, value in self.match.items())

    def describe(self) -> str:
        where = ", ".join("%s=%r" % pair for pair in sorted(self.match.items()))
        return "%s%s" % (self.fake, " where %s" % where if where else "")


class Registry(NamedTuple):
    clock: Callable[[], float]
    injections: Tuple[Injection, ...] = ()


class UnconsumedRefusals(AssertionError):
    """A queued refusal was never triggered: the test proved the opposite."""


def registry(clock: Callable[[], float]) -> Registry:
    """Open a registry with one shared clock.

    The clock is injected and shared so that every fake's notion of time is the
    same one -- a timeout test against one fake then means something about the
    others.
    """
    if not callable(clock):
        raise ValueError("a callable clock is required")
    return Registry(clock, ())


def refuse_next(
    reg: Registry, fake: str, outcome: Any, *, times: int = 1, **match: Any
) -> Registry:
    """Queue ``times`` refusals for ``fake``, optionally narrowed by call fields."""
    if not fake:
        raise ValueError("the fake must be named")
    if times < 1:
        raise ValueError("times must be at least 1")
    if outcome is None:
        raise ValueError(
            "the outcome must not be None; None is what consume() returns for 'no "
            "refusal queued', so a None outcome would be indistinguishable from one"
        )
    return reg._replace(
        injections=reg.injections + (Injection(fake, outcome, times, dict(match)),)
    )


def consume(reg: Registry, fake: str, **call: Any) -> Tuple[Registry, Optional[Any]]:
    """Take the next matching refusal for ``fake``, or None if there is none."""
    updated = list(reg.injections)
    for position, injection in enumerate(updated):
        if injection.fake != fake or injection.remaining <= 0:
            continue
        if not injection.matches(call):
            continue
        updated[position] = injection._replace(
            remaining=injection.remaining - 1, consumed=injection.consumed + 1
        )
        return reg._replace(injections=tuple(updated)), injection.outcome
    return reg, None


def outstanding(reg: Registry) -> Sequence[Injection]:
    """Injections that still have refusals queued."""
    return tuple(i for i in reg.injections if i.remaining > 0)


def assert_consumed(reg: Registry) -> None:
    """Raise at teardown if any queued refusal was never triggered.

    A queued-and-unused refusal is a test that proved the opposite of what it
    claims: the caller handled a failure that never arrived, and the suite is
    green.
    """
    unused = outstanding(reg)
    if unused:
        lines = "\n".join(
            "  %s: %d of %d refusal(s) never triggered"
            % (i.describe(), i.remaining, i.remaining + i.consumed)
            for i in unused
        )
        raise UnconsumedRefusals(
            "%d injection(s) were queued and not consumed; each is a test that "
            "proved the success path while claiming to cover the failure path:\n%s"
            % (len(unused), lines)
        )


def self_test(
    reg: Registry,
    *,
    fakes: Sequence[str],
    allow: Callable[[Registry, str], bool],
) -> None:
    """Assert every fake can be made both to allow and to refuse.

    A fake that cannot be made to refuse silently turns every failure test
    against it into a success test.
    """
    if not fakes:
        raise ValueError("no fakes were named")
    for fake in fakes:
        if not allow(reg, fake):
            raise AssertionError("%s does not allow by default" % fake)
        armed = refuse_next(reg, fake, RuntimeError("self-test refusal"))
        if allow(armed, fake):
            raise AssertionError(
                "%s still allows while a refusal is queued; every failure test against "
                "it is silently a success test" % fake
            )
