"""Tests for sub_deadline.

The defining behaviours: a sub-step with no hope of finishing is refused BEFORE it starts (so the time
is not spent twice), and a margin is reserved so the operation can still record its own result. A suite
that only clamped to the remaining time would pass against the version that refuses at exactly zero,
which is the behaviour this improves on.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import time
import unittest

import _libpath  # noqa: F401
from ground_rules.errors import NonFinite
from budgets import sub_deadline as sd  # noqa: E402


class FakeClock:
    """A monotonic clock that only moves when the test says so."""

    def __init__(self, start=1000.0):
        self.value = start

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class TestRefuseBeforeStarting(unittest.TestCase):
    def test_a_substep_with_no_hope_is_refused_up_front(self):
        """The defining behaviour: otherwise the remaining seconds are spent twice."""
        clock = FakeClock()
        deadline = sd.Deadline(60.0, clock=clock)
        clock.advance(56.0)  # 4 seconds left
        self.assertIsNone(deadline.budget(30.0, margin=0.0, floor=15.0))

    def test_enough_time_yields_a_clamped_budget(self):
        clock = FakeClock()
        deadline = sd.Deadline(60.0, clock=clock)
        clock.advance(30.0)  # 30 left
        self.assertEqual(deadline.budget(40.0, margin=0.0, floor=15.0), 30.0)

    def test_a_substep_wanting_less_than_available_gets_what_it_asked(self):
        deadline = sd.Deadline(60.0, clock=FakeClock())
        self.assertEqual(deadline.budget(10.0, margin=5.0, floor=1.0), 10.0)

    def test_exactly_at_the_floor_is_allowed(self):
        clock = FakeClock()
        deadline = sd.Deadline(20.0, clock=clock)
        clock.advance(5.0)  # 15 left
        self.assertEqual(deadline.budget(30.0, margin=0.0, floor=15.0), 15.0)

    def test_a_floor_of_zero_is_refused(self):
        """Without a positive floor this only refuses at zero remaining."""
        deadline = sd.Deadline(60.0, clock=FakeClock())
        with self.assertRaises(ValueError) as caught:
            deadline.budget(10.0, margin=0.0, floor=0.0)
        self.assertIn("no hope of finishing is still started", str(caught.exception))

    def test_none_is_returned_not_raised(self):
        """A skipped sub-step is usually a degraded success the caller records, not an error."""
        clock = FakeClock()
        deadline = sd.Deadline(10.0, clock=clock)
        clock.advance(9.0)
        self.assertIsNone(deadline.budget(5.0, margin=0.0, floor=5.0))


class TestMarginIsReserved(unittest.TestCase):
    def test_the_margin_is_taken_off_before_anything_is_offered(self):
        """An operation that succeeds and cannot record its own output has failed."""
        deadline = sd.Deadline(30.0, clock=FakeClock())
        self.assertEqual(deadline.budget(30.0, margin=8.0, floor=1.0), 22.0)

    def test_the_margin_can_push_a_substep_below_the_floor(self):
        clock = FakeClock()
        deadline = sd.Deadline(20.0, clock=clock)
        self.assertIsNone(deadline.budget(20.0, margin=15.0, floor=10.0))

    def test_a_zero_margin_is_allowed(self):
        deadline = sd.Deadline(20.0, clock=FakeClock())
        self.assertEqual(deadline.budget(20.0, margin=0.0, floor=1.0), 20.0)

    def test_a_negative_margin_is_refused(self):
        deadline = sd.Deadline(20.0, clock=FakeClock())
        with self.assertRaises(ValueError):
            deadline.budget(10.0, margin=-1.0, floor=1.0)


class TestRemaining(unittest.TestCase):
    def test_left_never_goes_negative(self):
        clock = FakeClock()
        deadline = sd.Deadline(5.0, clock=clock)
        clock.advance(100.0)
        self.assertEqual(deadline.left(), 0.0)

    def test_expired_reports_truthfully(self):
        clock = FakeClock()
        deadline = sd.Deadline(5.0, clock=clock)
        self.assertFalse(deadline.expired())
        clock.advance(5.0)
        self.assertTrue(deadline.expired())

    def test_the_default_clock_is_monotonic(self):
        """A wall clock can step backwards and turn a deadline into an unbounded wait."""
        import inspect

        default = inspect.signature(sd.Deadline.__init__).parameters["clock"].default
        self.assertIs(default, time.monotonic)

    def test_a_negative_budget_is_refused(self):
        with self.assertRaises(ValueError):
            sd.Deadline(-1.0, clock=FakeClock())


class TestChild(unittest.TestCase):
    def test_a_child_is_strictly_smaller(self):
        clock = FakeClock()
        parent = sd.Deadline(60.0, clock=clock)
        child = parent.child(40.0, margin=10.0, floor=5.0)
        self.assertIsNotNone(child)
        self.assertEqual(child.left(), 40.0)
        self.assertLess(child.left(), parent.left())

    def test_a_child_shares_the_parents_clock(self):
        """Two clocks in one operation is how a budget appears to grow partway down."""
        clock = FakeClock()
        parent = sd.Deadline(60.0, clock=clock)
        child = parent.child(40.0, margin=0.0, floor=5.0)
        clock.advance(10.0)
        self.assertEqual(child.left(), 30.0)

    def test_a_child_that_cannot_start_is_none(self):
        clock = FakeClock()
        parent = sd.Deadline(10.0, clock=clock)
        clock.advance(9.0)
        self.assertIsNone(parent.child(30.0, margin=0.0, floor=15.0))

    def test_a_grandchild_is_smaller_again(self):
        clock = FakeClock()
        parent = sd.Deadline(100.0, clock=clock)
        child = parent.child(50.0, margin=10.0, floor=5.0)
        grandchild = child.child(20.0, margin=5.0, floor=5.0)
        self.assertEqual(grandchild.left(), 20.0)
        self.assertLess(grandchild.left(), child.left())


class TestServerCap(unittest.TestCase):
    def test_the_client_never_waits_past_the_server_cap(self):
        """Otherwise the client waits for a response the server already abandoned."""
        self.assertEqual(sd.capped(120.0, server_cap=30.0), 30.0)

    def test_a_shorter_want_wins(self):
        self.assertEqual(sd.capped(10.0, server_cap=30.0), 10.0)

    def test_non_positive_values_are_refused(self):
        with self.assertRaises(ValueError):
            sd.capped(0.0, server_cap=30.0)
        with self.assertRaises(ValueError):
            sd.capped(10.0, server_cap=0.0)


class TestRealisticLadder(unittest.TestCase):
    def test_the_last_substep_is_skipped_rather_than_timing_out(self):
        clock = FakeClock()
        deadline = sd.Deadline(60.0, clock=clock)
        skipped = []

        # floor 15: after two 20s steps there are 20s left, 12s of it usable after the margin —
        # enough to start a 10s step, not enough for a 15s one, so the third is skipped not clamped.
        for name, want in (("fetch", 20.0), ("enrich", 20.0), ("publish", 20.0)):
            allowed = deadline.budget(want, margin=8.0, floor=15.0)
            if allowed is None:
                skipped.append(name)
                continue
            clock.advance(allowed)  # the sub-step used its whole budget

        self.assertEqual(skipped, ["publish"])
        self.assertGreater(deadline.left(), 0.0, "the margin survived for the closing work")


class NonFiniteBoundsAreRefused(unittest.TestCase):
    """A NaN or infinite bound never refuses anything, so it is refused instead."""

    BAD = (float("nan"), float("inf"), float("-inf"), True, "5")

    def test_a_deadline_of_non_finite_seconds_raises(self):
        for bad in self.BAD:
            with self.subTest(seconds=bad):
                with self.assertRaises(NonFinite):
                    sd.Deadline(bad, clock=FakeClock())

    def test_budget_refuses_non_finite_arguments(self):
        deadline = sd.Deadline(60, clock=FakeClock())
        for bad in self.BAD:
            for arg in ("want", "margin", "floor"):
                kwargs = dict(want=10.0, margin=1.0, floor=1.0)
                kwargs[arg] = bad
                with self.subTest(arg=arg, bad=bad):
                    with self.assertRaises(NonFinite):
                        deadline.budget(**kwargs)

    def test_capped_refuses_non_finite_arguments(self):
        for bad in self.BAD:
            with self.subTest(bad=bad):
                with self.assertRaises(NonFinite):
                    sd.capped(bad, server_cap=30.0)
                with self.assertRaises(NonFinite):
                    sd.capped(10.0, server_cap=bad)


if __name__ == "__main__":
    unittest.main()
