"""Tests for verified_escalation.

The defining behaviours: only `check()` ends the ladder — an attempt returning cleanly is not success
and an attempt raising is not failure — and reaching the goal via a degraded rung fails rather than
passing silently. A suite that asserted "the first rung ran" would pass against the version that logs
success when an attempt completes.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import verified_escalation as ve  # noqa: E402


class World:
    """A goal that becomes true only when something actually sets it."""

    def __init__(self, done=False):
        self.done = done
        self.ran = []

    def check(self):
        return self.done

    def rung(self, name, *, works=True, raises=False):
        def action():
            self.ran.append(name)
            if raises:
                raise RuntimeError(f"{name} blew up")
            if works:
                self.done = True

        return (name, action)


class TestOnlyTheCheckDecides(unittest.TestCase):
    def test_an_attempt_that_returns_cleanly_is_not_success(self):
        """The defining behaviour: the call may have been a no-op."""
        world = World()
        with self.assertRaises(ve.NotVerified):
            ve.escalate(world.check, [world.rung("noop", works=False)])

    def test_an_attempt_that_raises_is_not_failure(self):
        """A rung may raise and still have achieved the goal."""
        world = World()

        def raising_but_effective():
            world.ran.append("odd")
            world.done = True
            raise RuntimeError("noisy but it worked")

        got = ve.escalate(world.check, [("odd", raising_but_effective)])
        self.assertEqual(got, "odd")

    def test_a_raising_rung_does_not_stop_the_ladder(self):
        world = World()
        got = ve.escalate(
            world.check,
            [world.rung("primary", raises=True, works=False), world.rung("fallback")],
        )
        self.assertEqual(got, "fallback")
        self.assertEqual(world.ran, ["primary", "fallback"])

    def test_the_rung_that_worked_is_reported(self):
        world = World()
        got = ve.escalate(
            world.check, [world.rung("primary", works=False), world.rung("workaround")]
        )
        self.assertEqual(got, "workaround")

    def test_an_already_true_goal_short_circuits(self):
        world = World(done=True)
        self.assertEqual(ve.escalate(world.check, [world.rung("primary")]), ve.ALREADY)
        self.assertEqual(world.ran, [], "no rung should run")

    def test_already_is_distinct_from_the_first_rung(self):
        """'Nothing needed doing' and 'the primary path works' mean different things."""
        self.assertNotIn(ve.ALREADY, ("primary", "fallback"))


class TestDegradedRungIsVisible(unittest.TestCase):
    def test_reaching_the_goal_past_the_strict_rung_fails(self):
        """The defining behaviour: a dead primary path with a 100% success rate."""
        world = World()
        with self.assertRaises(ve.NotVerified) as caught:
            ve.escalate(
                world.check,
                [
                    world.rung("primary", works=False),
                    world.rung("workaround", works=False),
                    world.rung("last_resort"),
                ],
                strict_rung="workaround",
            )
        self.assertTrue(caught.exception.degraded)
        self.assertIn("the primary path is not working", str(caught.exception))

    def test_the_goal_is_actually_true_when_it_fails_degraded(self):
        """It is a working outcome that still has to fail."""
        world = World()
        with self.assertRaises(ve.NotVerified):
            ve.escalate(
                world.check,
                [world.rung("primary", works=False), world.rung("last_resort")],
                strict_rung="primary",
            )
        self.assertTrue(world.done)

    def test_reaching_it_at_the_strict_rung_is_accepted(self):
        world = World()
        got = ve.escalate(
            world.check,
            [world.rung("primary", works=False), world.rung("workaround")],
            strict_rung="workaround",
        )
        self.assertEqual(got, "workaround")

    def test_without_a_strict_rung_any_rung_is_accepted(self):
        world = World()
        got = ve.escalate(
            world.check, [world.rung("primary", works=False), world.rung("last_resort")]
        )
        self.assertEqual(got, "last_resort")


class TestSettle(unittest.TestCase):
    def test_settle_runs_between_acting_and_checking(self):
        """Many goals become true asynchronously; checking immediately reads the old state."""
        order = []
        state = {"done": False}

        def check():
            order.append("check")
            return state["done"]

        def act():
            order.append("act")

        def settle():
            order.append("settle")
            state["done"] = True  # the write propagates during the settle

        got = ve.escalate(check, [("primary", act)], settle=settle)
        self.assertEqual(got, "primary")
        self.assertEqual(order, ["check", "act", "settle", "check"])

    def test_settle_is_optional(self):
        world = World()
        self.assertEqual(ve.escalate(world.check, [world.rung("primary")]), "primary")


class TestExhaustion(unittest.TestCase):
    def test_every_rung_failing_raises_with_the_attempts(self):
        world = World()
        with self.assertRaises(ve.NotVerified) as caught:
            ve.escalate(
                world.check,
                [world.rung("a", works=False), world.rung("b", works=False)],
            )
        self.assertEqual(caught.exception.attempted, ["a", "b"])
        self.assertFalse(caught.exception.degraded)

    def test_it_is_not_a_success_the_caller_can_mistake(self):
        world = World()
        with self.assertRaises(ve.NotVerified) as caught:
            ve.escalate(world.check, [world.rung("a", works=False)])
        self.assertIn("goal not observed", str(caught.exception))


class TestArgumentGuards(unittest.TestCase):
    def test_no_rungs_is_refused(self):
        with self.assertRaises(ValueError):
            ve.escalate(lambda: False, [])

    def test_duplicate_rung_names_are_refused(self):
        with self.assertRaises(ValueError):
            ve.escalate(lambda: False, [("a", lambda: None), ("a", lambda: None)])

    def test_a_strict_rung_that_is_not_a_rung_is_refused(self):
        """Otherwise the strictness setting accepts every rung silently."""
        with self.assertRaises(ValueError) as caught:
            ve.escalate(lambda: False, [("a", lambda: None)], strict_rung="typo")
        self.assertIn("accepts every rung silently", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
