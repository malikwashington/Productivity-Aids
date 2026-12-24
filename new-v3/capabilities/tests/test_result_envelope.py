"""Tests for result_envelope.

The defining behaviours: `complete` is a property of the envelope rather than a judgement the caller
makes, and "never attempted" is a separate category from "attempted and failed" — the first is about
the run and the second about the thing.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import result_envelope as re_  # noqa: E402


class TestCompletenessIsNotEmptiness(unittest.TestCase):
    def test_a_partial_result_is_not_complete(self):
        """The caller's instinct is to test whether the list is non-empty."""
        got = re_.Envelope(ok={"a": 1}, problems=[re_.failure("b", "timeout")], attempted=2)
        self.assertFalse(got.complete)
        self.assertTrue(got.partial)
        self.assertFalse(got.empty)

    def test_an_all_failed_result_is_empty_and_not_complete(self):
        got = re_.Envelope(ok={}, problems=[re_.failure("a", "boom")], attempted=1)
        self.assertTrue(got.empty)
        self.assertFalse(got.complete)

    def test_a_genuinely_empty_population_is_complete(self):
        """'There is nothing' and 'everything failed' must not look the same."""
        got = re_.Envelope(ok={}, problems=[], attempted=0)
        self.assertTrue(got.complete)
        self.assertTrue(got.empty)

    def test_a_full_result_is_complete(self):
        got = re_.Envelope(ok={"a": 1, "b": 2}, problems=[], attempted=2)
        self.assertTrue(got.complete)
        self.assertFalse(got.partial)


class TestTwoKindsOfProblem(unittest.TestCase):
    def test_failed_and_skipped_are_separated(self):
        got = re_.Envelope(
            ok={},
            problems=[re_.failure("a", "boom"), re_.skip("b", "budget spent")],
            attempted=2,
        )
        self.assertEqual([p.key for p in got.failed], ["a"])
        self.assertEqual([p.key for p in got.skipped], ["b"])

    def test_never_attempted_is_its_own_kind(self):
        """A budget ran out or a precondition failed — a different conversation."""
        self.assertEqual(re_.skip("x", "no budget").kind, re_.SKIPPED)
        self.assertEqual(re_.failure("x", "boom").kind, re_.FAILED)

    def test_the_reason_is_carried(self):
        self.assertEqual(re_.failure("x", "429 from upstream").reason, "429 from upstream")


class TestRequireComplete(unittest.TestCase):
    def test_it_raises_on_a_partial_set(self):
        got = re_.Envelope(ok={"a": 1}, problems=[re_.failure("b", "timeout")], attempted=2)
        with self.assertRaises(ValueError) as caught:
            got.require_complete()
        self.assertIn("1 of 2", str(caught.exception))

    def test_the_message_names_the_problems(self):
        got = re_.Envelope(ok={}, problems=[re_.failure("b", "timeout")], attempted=1)
        with self.assertRaises(ValueError) as caught:
            got.require_complete()
        self.assertIn("timeout", str(caught.exception))

    def test_it_returns_the_values_when_complete(self):
        got = re_.Envelope(ok={"a": 1}, problems=[], attempted=1)
        self.assertEqual(got.require_complete(), {"a": 1})


class TestDescribe(unittest.TestCase):
    def test_it_always_carries_the_denominator(self):
        got = re_.Envelope(ok={"a": 1}, problems=[re_.skip("b", "x")], attempted=2)
        self.assertIn("1/2 produced", got.describe())

    def test_it_names_both_problem_kinds(self):
        got = re_.Envelope(
            ok={}, problems=[re_.failure("a", "x"), re_.skip("b", "y")], attempted=2
        )
        self.assertIn("1 failed", got.describe())
        self.assertIn("1 never attempted", got.describe())

    def test_a_clean_description_is_short(self):
        got = re_.Envelope(ok={"a": 1}, problems=[], attempted=1)
        self.assertEqual(got.describe(), "1/1 produced")


class TestGather(unittest.TestCase):
    def test_it_collects_successes_and_failures(self):
        def run(key):
            return (True, key.upper()) if key != "b" else (False, "refused")

        got = re_.gather(["a", "b", "c"], run)
        self.assertEqual(got.ok, {"a": "A", "c": "C"})
        self.assertEqual([p.key for p in got.failed], ["b"])
        self.assertEqual(got.attempted, 3)

    def test_an_exception_does_not_discard_the_work_already_gathered(self):
        """Which is what a plain loop does."""
        def run(key):
            if key == "b":
                raise RuntimeError("boom")
            return (True, key)

        got = re_.gather(["a", "b", "c"], run)
        self.assertEqual(sorted(got.ok), ["a", "c"])
        self.assertIn("RuntimeError", got.failed[0].reason)

    def test_a_raised_key_still_counts_in_the_denominator(self):
        def run(key):
            raise RuntimeError("boom")

        got = re_.gather(["a", "b"], run)
        self.assertEqual(got.attempted, 2)
        self.assertFalse(got.complete)

    def test_an_empty_key_set_is_complete(self):
        got = re_.gather([], lambda key: (True, key))
        self.assertTrue(got.complete)


class TestMerge(unittest.TestCase):
    def test_two_stages_combine(self):
        first = re_.Envelope(ok={"a": 1}, problems=[], attempted=1)
        second = re_.Envelope(ok={"b": 2}, problems=[re_.skip("c", "x")], attempted=2)
        got = first.merge(second)
        self.assertEqual(got.ok, {"a": 1, "b": 2})
        self.assertEqual(got.attempted, 3)
        self.assertEqual(len(got.problems), 1)

    def test_an_overlapping_key_raises(self):
        """One value would be silently discarded."""
        first = re_.Envelope(ok={"a": 1}, problems=[], attempted=1)
        second = re_.Envelope(ok={"a": 2}, problems=[], attempted=1)
        with self.assertRaises(ValueError) as caught:
            first.merge(second)
        self.assertIn("silently discarded", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
