"""Tests for loosening_audit.

The defining behaviour: direction is declared per knob, so raising a timeout reports and raising a
coverage threshold does not. A suite that flagged every numeric change would be the thing this
replaces — a report that fires on everything is read as noise and then ignored.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import loosening_audit as la  # noqa: E402

KNOBS = [
    la.Knob("timeout-minutes", la.UP),
    la.Knob("retries", la.UP),
    la.Knob("threshold", la.DOWN),
    la.Knob("min_tests", la.DOWN),
]


class TestDirectionIsDeclared(unittest.TestCase):
    def test_raising_a_timeout_is_a_loosening(self):
        got = la.audit(
            [("ci.yml:12", "timeout-minutes: 15", "timeout-minutes: 90")], KNOBS
        )
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0].knob, got[0].before, got[0].after), ("timeout-minutes", 15.0, 90.0))

    def test_lowering_a_timeout_is_not(self):
        self.assertEqual(
            la.audit([("ci.yml:12", "timeout-minutes: 90", "timeout-minutes: 15")], KNOBS), []
        )

    def test_lowering_a_threshold_is_a_loosening(self):
        """The defining behaviour: the same arithmetic, the opposite verdict."""
        got = la.audit([("cfg:3", "threshold: 80", "threshold: 50")], KNOBS)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].knob, "threshold")

    def test_raising_a_threshold_is_not(self):
        self.assertEqual(la.audit([("cfg:3", "threshold: 50", "threshold: 80")], KNOBS), [])

    def test_lowering_a_minimum_test_count_is_a_loosening(self):
        got = la.audit([("cfg:9", "min_tests = 400", "min_tests = 10")], KNOBS)
        self.assertEqual(len(got), 1)

    def test_raising_retries_is_a_loosening(self):
        got = la.audit([("cfg:4", "retries: 1", "retries: 10")], KNOBS)
        self.assertEqual(len(got), 1)


class TestWhatIsNotReported(unittest.TestCase):
    def test_an_unchanged_value_is_not_reported(self):
        self.assertEqual(
            la.audit([("ci.yml", "timeout-minutes: 15", "timeout-minutes: 15 # bumped?")], KNOBS), []
        )

    def test_a_line_mentioning_no_declared_knob_is_ignored(self):
        self.assertEqual(la.audit([("cfg", "workers: 2", "workers: 64")], KNOBS), [])

    def test_a_knob_named_on_only_one_side_is_ignored(self):
        """A rename or a restructure is a change this cannot read, and must not guess at."""
        self.assertEqual(la.audit([("cfg", "threshold: 80", "coverage: 50")], KNOBS), [])

    def test_a_side_with_no_number_is_skipped(self):
        self.assertEqual(
            la.audit([("cfg", "threshold: 80", "threshold: ${COVERAGE_MIN}")], KNOBS), []
        )

    def test_the_knob_name_is_matched_as_a_whole_word(self):
        """A fuzzy match turns a request_timeout change into a CI-timeout report."""
        knobs = [la.Knob("timeout", la.UP)]
        self.assertEqual(la.audit([("cfg", "request_timeouts: 5", "request_timeouts: 50")], knobs), [])


class TestNumberParsing(unittest.TestCase):
    def test_underscores_are_stripped(self):
        got = la.audit([("cfg", "threshold: 10_000", "threshold: 1_000")], KNOBS)
        self.assertEqual((got[0].before, got[0].after), (10000.0, 1000.0))

    def test_decimals_are_read(self):
        got = la.audit([("cfg", "threshold: 0.95", "threshold: 0.5")], KNOBS)
        self.assertEqual((got[0].before, got[0].after), (0.95, 0.5))

    def test_the_first_number_on_each_side_is_the_value(self):
        """Comparing every number would make a comment's year into a threshold change."""
        got = la.audit(
            [("cfg", "threshold: 80  # set 2024", "threshold: 50  # relaxed 2026")], KNOBS
        )
        self.assertEqual((got[0].before, got[0].after), (80.0, 50.0))

    def test_numbers_in_reads_every_number(self):
        self.assertEqual(la.numbers_in("a 1 b 2_000 c 3.5"), [1.0, 2000.0, 3.5])

    def test_numbers_in_on_a_line_with_none(self):
        self.assertEqual(la.numbers_in("no digits here"), [])


class TestReporting(unittest.TestCase):
    def test_the_location_is_carried_through_untouched(self):
        got = la.audit([("abc123 ci.yml:12", "retries: 1", "retries: 5")], KNOBS)
        self.assertEqual(got[0].where, "abc123 ci.yml:12")

    def test_the_factor_ranks_a_loosening(self):
        """5 -> 90 and 30 -> 31 are both loosenings; only one is worth a conversation."""
        big = la.audit([("a", "timeout-minutes: 5", "timeout-minutes: 90")], KNOBS)[0]
        small = la.audit([("b", "timeout-minutes: 30", "timeout-minutes: 31")], KNOBS)[0]
        self.assertGreater(big.factor, small.factor)

    def test_the_factor_is_none_when_before_is_zero(self):
        got = la.audit([("a", "retries: 0", "retries: 5")], KNOBS)[0]
        self.assertIsNone(got.factor)

    def test_describe_is_readable(self):
        got = la.audit([("ci.yml:12", "timeout-minutes: 15", "timeout-minutes: 90")], KNOBS)[0]
        self.assertEqual(got.describe(), "ci.yml:12: timeout-minutes 15 -> 90")

    def test_several_knobs_on_one_line_each_report(self):
        knobs = [la.Knob("retries", la.UP), la.Knob("threshold", la.DOWN)]
        got = la.audit([("cfg", "retries=1 threshold=80", "retries=5 threshold=50")], knobs)
        self.assertEqual({finding.knob for finding in got}, {"retries", "threshold"})


class TestArgumentGuards(unittest.TestCase):
    def test_no_knobs_is_refused(self):
        """Which way is weaker cannot be inferred from the number."""
        with self.assertRaises(ValueError):
            la.audit([("a", "x: 1", "x: 2")], [])

    def test_an_invalid_direction_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            la.audit([], [la.Knob("x", "sideways")])
        self.assertIn("expected UP or DOWN", str(caught.exception))

    def test_no_changes_gives_no_findings(self):
        self.assertEqual(la.audit([], KNOBS), [])


class TestHistoricalSequence(unittest.TestCase):
    def test_a_ladder_of_relaxations_is_each_reported(self):
        """The sequence nobody ever looks at: 5 -> 15 -> 30 -> 90 over a year."""
        changes = [
            ("c1", "timeout-minutes: 5", "timeout-minutes: 15"),
            ("c2", "timeout-minutes: 15", "timeout-minutes: 30"),
            ("c3", "timeout-minutes: 30", "timeout-minutes: 90"),
        ]
        got = la.audit(changes, KNOBS)
        self.assertEqual([finding.where for finding in got], ["c1", "c2", "c3"])


if __name__ == "__main__":
    unittest.main()
