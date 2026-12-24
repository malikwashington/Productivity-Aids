"""Tests for accepted_baseline.

The defining behaviour: a refused candidate never becomes the baseline, so a fault refused once stays
refused instead of certifying its successor. The scenario test below is the whole point -- it fails
against any implementation that carries the candidate forward unconditionally, which is what "compare
against the last run" does.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import accepted_baseline as ab  # noqa: E402

POPULATION = "population"
STRUCTURE = "structure"


def population_gate(share=0.05):
    return (POPULATION, lambda now, before: ab.moved_more_than(now, before, share))


def structure_gate(bad):
    return (STRUCTURE, lambda now, before: now in bad)


class TestRefusalDoesNotMoveTheBaseline(unittest.TestCase):
    def test_refused_candidate_is_not_carried_forward(self):
        """The defining behaviour: the baseline returned on a refusal is the one passed in."""
        got = ab.judge(1000, 100, [population_gate()], needs_baseline=[POPULATION])
        self.assertEqual(got.verdict, ab.REFUSE)
        self.assertEqual(got.baseline, 100, "the refused candidate must not become the baseline")

    def test_two_corrupt_runs_in_a_row_are_both_refused(self):
        """The scenario the capability exists for.

        With the baseline set to the last run, the second corrupt run compares corrupt-to-corrupt,
        finds a small step, and passes -- the gate certifies exactly what it exists to catch.
        """
        gates = [population_gate()]
        baseline = 100

        first = ab.judge(1000, baseline, gates, needs_baseline=[POPULATION])
        self.assertEqual(first.verdict, ab.REFUSE)

        # The corrupt value drifts slightly on the re-run; against 1000 it would look fine.
        second = ab.judge(1020, first.baseline, gates, needs_baseline=[POPULATION])
        self.assertEqual(second.verdict, ab.REFUSE, "the second corrupt run must also be refused")
        self.assertEqual(second.baseline, 100)

    def test_accepted_candidate_becomes_the_baseline(self):
        got = ab.judge(103, 100, [population_gate()], needs_baseline=[POPULATION])
        self.assertEqual(got.verdict, ab.ACCEPT)
        self.assertTrue(got.accepted)
        self.assertEqual(got.baseline, 103)
        self.assertIsNone(got.reason)


class TestFirstRun(unittest.TestCase):
    def test_baseline_dependent_gates_are_skipped_without_a_baseline(self):
        got = ab.judge(1000, None, [population_gate()], needs_baseline=[POPULATION])
        self.assertEqual(got.verdict, ab.ACCEPT)
        self.assertEqual(got.baseline, 1000)

    def test_structural_gates_still_run_without_a_baseline(self):
        """Nothing about a first run makes malformed data acceptable."""
        got = ab.judge("bad", None, [structure_gate({"bad"})], needs_baseline=[POPULATION])
        self.assertEqual(got.verdict, ab.REFUSE)
        self.assertEqual(got.reason, STRUCTURE)


class TestOverrideIsScoped(unittest.TestCase):
    def test_override_waives_the_gate_for_the_named_candidate(self):
        got = ab.judge(
            1000, 100, [population_gate()], override_for=1000, needs_baseline=[POPULATION]
        )
        self.assertEqual(got.verdict, ab.ACCEPT)

    def test_override_does_not_carry_to_the_next_candidate(self):
        """A reorganisation accepted once must not silently accept the run after it."""
        got = ab.judge(
            1001, 100, [population_gate()], override_for=1000, needs_baseline=[POPULATION]
        )
        self.assertEqual(got.verdict, ab.REFUSE)

    def test_override_never_waives_a_structural_gate(self):
        """'I accept this reorganisation' says nothing about whether the data parses."""
        got = ab.judge(
            "bad", 100, [structure_gate({"bad"})], override_for="bad", needs_baseline=[POPULATION]
        )
        self.assertEqual(got.verdict, ab.REFUSE)
        self.assertEqual(got.reason, STRUCTURE)


class TestGateOrdering(unittest.TestCase):
    def test_first_refusal_wins_and_later_gates_do_not_run(self):
        ran = []

        def watcher(reason):
            def predicate(_now, _before):
                ran.append(reason)
                return False

            return (reason, predicate)

        got = ab.judge(
            "bad",
            100,
            [watcher("cheap"), structure_gate({"bad"}), watcher("expensive")],
            needs_baseline=[],
        )
        self.assertEqual(got.reason, STRUCTURE)
        self.assertEqual(ran, ["cheap"], "no gate after the refusal should have run")

    def test_no_gates_accepts(self):
        got = ab.judge(5, 1, [])
        self.assertEqual(got.verdict, ab.ACCEPT)
        self.assertEqual(got.baseline, 5)


class TestMovedMoreThan(unittest.TestCase):
    def test_within_the_share_is_not_a_move(self):
        self.assertFalse(ab.moved_more_than(104, 100, 0.05))

    def test_beyond_the_share_is_a_move(self):
        self.assertTrue(ab.moved_more_than(106, 100, 0.05))

    def test_exactly_at_the_share_is_not_a_move(self):
        self.assertFalse(ab.moved_more_than(105, 100, 0.05))

    def test_a_drop_counts_as_much_as_a_rise(self):
        self.assertTrue(ab.moved_more_than(90, 100, 0.05))

    def test_appearing_out_of_an_empty_baseline_is_a_move(self):
        """There is no proportional change from nothing; reporting 'no movement' would pass it."""
        self.assertTrue(ab.moved_more_than(500, 0, 0.05))

    def test_staying_empty_is_not_a_move(self):
        self.assertFalse(ab.moved_more_than(0, 0, 0.05))

    def test_negative_share_raises(self):
        with self.assertRaises(ValueError):
            ab.moved_more_than(1, 1, -0.1)


if __name__ == "__main__":
    unittest.main()
