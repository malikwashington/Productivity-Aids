"""Tests for settle.

The defining behaviour: an unauthoritative probe never becomes success, whatever state it reports — a
throttled response echoing "SUCCEEDED" is not evidence. And an empty population is not a settled one. A
suite over a boolean probe would pass against the two-outcome loop this replaces.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import settle as st  # noqa: E402

OK = frozenset({"SUCCEEDED"})
BAD = frozenset({"FAILED", "CANCELLED"})


class Clock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value


def script(*readings):
    """A probe returning each (state, authoritative) in turn, repeating the last forever."""
    seq = list(readings)

    def probe():
        return seq.pop(0) if len(seq) > 1 else seq[0]

    return probe


class TestUnauthoritativeNeverSucceeds(unittest.TestCase):
    def test_a_throttled_probe_echoing_success_is_not_success(self):
        """The defining behaviour."""
        clock = Clock()
        got = st.settle(
            script(("SUCCEEDED", False)),
            terminal_ok=OK,
            terminal_bad=BAD,
            unknown_budget=2,
            clock=clock,
            nap=lambda _s: None,
        )
        self.assertEqual(got.outcome, st.UNREADABLE)
        self.assertFalse(got.ok)

    def test_exhausting_the_unknown_budget_is_its_own_outcome(self):
        """Not a timeout, not a failure of the thing — a failure to observe it."""
        got = st.settle(
            script(("?", False)),
            terminal_ok=OK,
            terminal_bad=BAD,
            unknown_budget=3,
            clock=Clock(),
            nap=lambda _s: None,
        )
        self.assertEqual(got.outcome, st.UNREADABLE)
        self.assertIn("unobserved, not failed", got.reason)

    def test_a_readable_probe_after_unreadable_ones_still_succeeds(self):
        got = st.settle(
            script(("?", False), ("?", False), ("SUCCEEDED", True)),
            terminal_ok=OK,
            terminal_bad=BAD,
            unknown_budget=5,
            clock=Clock(),
            nap=lambda _s: None,
        )
        self.assertEqual(got.outcome, st.REACHED)
        self.assertTrue(got.ok)

    def test_a_zero_budget_fails_on_the_first_unreadable_probe(self):
        got = st.settle(
            script(("?", False)),
            terminal_ok=OK,
            terminal_bad=BAD,
            unknown_budget=0,
            clock=Clock(),
            nap=lambda _s: None,
        )
        self.assertEqual(got.outcome, st.UNREADABLE)


class TestEmptyPopulation(unittest.TestCase):
    def test_nothing_to_wait_for_is_not_success(self):
        """The empty-population failure in its purest form."""
        got = st.settle(
            script(("SUCCEEDED", True)), terminal_ok=OK, terminal_bad=BAD, expected=0
        )
        self.assertEqual(got.outcome, st.UNREADABLE)
        self.assertFalse(got.ok)
        self.assertEqual(got.probes, 0, "the probe should not even be called")

    def test_a_negative_expected_count_is_also_refused(self):
        got = st.settle(script(("SUCCEEDED", True)), terminal_ok=OK, terminal_bad=BAD, expected=-1)
        self.assertFalse(got.ok)


class TestTerminalStates(unittest.TestCase):
    def test_terminal_ok_reaches(self):
        got = st.settle(script(("SUCCEEDED", True)), terminal_ok=OK, terminal_bad=BAD, clock=Clock())
        self.assertEqual((got.outcome, got.state), (st.REACHED, "SUCCEEDED"))

    def test_terminal_bad_refuses(self):
        got = st.settle(script(("FAILED", True)), terminal_ok=OK, terminal_bad=BAD, clock=Clock())
        self.assertEqual(got.outcome, st.REFUSED)
        self.assertFalse(got.ok)

    def test_refused_is_distinct_from_unreadable(self):
        """The thing failed, versus the thing was never seen. Different fixes."""
        self.assertNotEqual(st.REFUSED, st.UNREADABLE)

    def test_a_state_in_both_sets_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            st.settle(script(("X", True)), terminal_ok=frozenset({"X"}), terminal_bad=frozenset({"X"}))
        self.assertIn("check order", str(caught.exception))

    def test_an_empty_ok_set_is_refused(self):
        with self.assertRaises(ValueError):
            st.settle(script(("X", True)), terminal_ok=frozenset(), terminal_bad=BAD)


class TestTimeout(unittest.TestCase):
    def test_a_non_terminal_state_times_out(self):
        clock = Clock()

        def nap(seconds):
            clock.value += seconds

        got = st.settle(
            script(("RUNNING", True)),
            terminal_ok=OK,
            terminal_bad=BAD,
            wait_seconds=10.0,
            poll_seconds=4.0,
            clock=clock,
            nap=nap,
        )
        self.assertEqual(got.outcome, st.TIMED_OUT)
        self.assertEqual(got.state, "RUNNING")

    def test_the_timeout_is_not_success(self):
        clock = Clock()
        got = st.settle(
            script(("RUNNING", True)),
            terminal_ok=OK,
            terminal_bad=BAD,
            wait_seconds=0.0,
            clock=clock,
            nap=lambda _s: None,
        )
        self.assertFalse(got.ok)

    def test_probes_are_counted(self):
        clock = Clock()

        def nap(seconds):
            clock.value += seconds

        got = st.settle(
            script(("RUNNING", True)),
            terminal_ok=OK,
            terminal_bad=BAD,
            wait_seconds=10.0,
            poll_seconds=5.0,
            clock=clock,
            nap=nap,
        )
        self.assertGreaterEqual(got.probes, 2)

    def test_a_negative_budget_is_refused(self):
        with self.assertRaises(ValueError):
            st.settle(script(("X", True)), terminal_ok=OK, terminal_bad=BAD, unknown_budget=-1)


class TestOutcomeVocabulary(unittest.TestCase):
    def test_the_four_outcomes_are_distinct(self):
        self.assertEqual(len({st.REACHED, st.REFUSED, st.UNREADABLE, st.TIMED_OUT}), 4)

    def test_only_reached_is_ok(self):
        for outcome in (st.REFUSED, st.UNREADABLE, st.TIMED_OUT):
            self.assertFalse(st.Settled(outcome, "", "", 1).ok)
        self.assertTrue(st.Settled(st.REACHED, "", "", 1).ok)


if __name__ == "__main__":
    unittest.main()
