"""Tests for test_report_gate.

The defining behaviours: a run that collected nothing is rejected, and so is one where tests were
skipped. Both exit 0 from the runner, which is exactly why the gate reads the counts instead of the
status. A suite checking only pass/fail would pass against `exit_code == 0`, the thing being replaced.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_report_gate as tg  # noqa: E402

GATE = tg.Gate()


class TestEmptyRunIsRejected(unittest.TestCase):
    def test_zero_collected_is_rejected(self):
        """The defining behaviour: fast and passing are the two properties that stop anyone looking."""
        got = GATE.judge(tg.Counts(collected=0))
        self.assertFalse(got.ok)
        self.assertTrue(any("0 tests collected" in reason for reason in got.reasons))

    def test_a_run_with_no_tests_at_all_is_rejected(self):
        got = GATE.judge(tg.Counts(passed=0))
        self.assertFalse(got.ok)
        self.assertTrue(any("expected at least 1" in reason for reason in got.reasons))

    def test_a_minimum_catches_a_suite_that_shrank(self):
        """One is a sensible floor and a terrible target."""
        gate = tg.Gate(minimum=400)
        self.assertFalse(gate.judge(tg.Counts(passed=10)).ok)
        self.assertTrue(gate.judge(tg.Counts(passed=400)).ok)

    def test_a_minimum_below_one_is_refused(self):
        with self.assertRaises(ValueError):
            tg.Gate(minimum=0)


class TestSkipsAreRejected(unittest.TestCase):
    def test_any_skip_fails_by_default(self):
        """The defining behaviour: a skipped test is a test that is not running."""
        got = GATE.judge(tg.Counts(passed=10, skipped=1))
        self.assertFalse(got.ok)
        self.assertTrue(any("skipped" in reason for reason in got.reasons))

    def test_a_declared_budget_permits_them(self):
        gate = tg.Gate(allow_skipped=2)
        self.assertTrue(gate.judge(tg.Counts(passed=10, skipped=2)).ok)
        self.assertFalse(gate.judge(tg.Counts(passed=10, skipped=3)).ok)

    def test_fewer_skips_than_declared_can_also_be_a_fault(self):
        """A tracked exclusion that silently started running, or was deleted."""
        gate = tg.Gate(allow_skipped=2, require_declared_skips=True)
        got = gate.judge(tg.Counts(passed=10, skipped=1))
        self.assertFalse(got.ok)
        self.assertTrue(any("declared" in reason for reason in got.reasons))

    def test_without_that_flag_fewer_skips_is_fine(self):
        gate = tg.Gate(allow_skipped=2)
        self.assertTrue(gate.judge(tg.Counts(passed=10, skipped=0)).ok)

    def test_a_negative_budget_is_refused(self):
        with self.assertRaises(ValueError):
            tg.Gate(allow_skipped=-1)


class TestFailuresAndErrors(unittest.TestCase):
    def test_a_failure_is_rejected(self):
        self.assertFalse(GATE.judge(tg.Counts(passed=10, failed=1)).ok)

    def test_a_collection_error_is_rejected_even_when_tests_passed(self):
        """Partial collection passes what it gathered and mentions the error above the summary."""
        got = GATE.judge(tg.Counts(passed=10, errors=1))
        self.assertFalse(got.ok)
        self.assertTrue(any("never ran" in reason for reason in got.reasons))

    def test_unaccounted_collected_tests_are_rejected(self):
        """Collected but neither run nor skipped: something stopped partway."""
        got = GATE.judge(tg.Counts(passed=5, skipped=1, collected=10))
        self.assertFalse(got.ok)
        self.assertTrue(any("accounted" in reason for reason in got.reasons))

    def test_every_reason_is_reported_at_once(self):
        """Fixing one without the other leaves the stage green and still broken."""
        got = GATE.judge(tg.Counts(passed=0, failed=2, errors=1, skipped=3, collected=0))
        self.assertGreaterEqual(len(got.reasons), 4)


class TestCleanRun(unittest.TestCase):
    def test_a_clean_run_is_accepted(self):
        got = GATE.judge(tg.Counts(passed=42, collected=42))
        self.assertTrue(got.ok)
        self.assertEqual(got.reasons, [])
        self.assertEqual(got.summary, "test run accepted")

    def test_collected_may_be_unreported(self):
        """None means 'not reported'; the gate must not read that as zero."""
        self.assertTrue(GATE.judge(tg.Counts(passed=5)).ok)


class TestParseSummary(unittest.TestCase):
    def test_a_clean_summary_parses(self):
        got = tg.parse_summary("collected 42 items\n\n42 passed in 1.23s")
        self.assertEqual((got.passed, got.collected), (42, 42))

    def test_skips_are_read(self):
        got = tg.parse_summary("3 passed, 2 skipped in 0.4s")
        self.assertEqual((got.passed, got.skipped), (3, 2))

    def test_failures_and_errors_are_read(self):
        got = tg.parse_summary("1 failed, 2 passed, 1 error in 0.5s")
        self.assertEqual((got.failed, got.passed, got.errors), (1, 2, 1))

    def test_no_tests_ran_reports_zero_collected(self):
        """The only evidence an empty run leaves, and the exit status contradicts it."""
        self.assertEqual(tg.parse_summary("no tests ran in 0.01s").collected, 0)
        self.assertEqual(tg.parse_summary("collected 0 items").collected, 0)

    def test_an_empty_run_is_then_rejected_by_the_gate(self):
        self.assertFalse(GATE.judge(tg.parse_summary("no tests ran in 0.01s")).ok)

    def test_absent_counts_are_zero_not_missing(self):
        got = tg.parse_summary("5 passed")
        self.assertEqual((got.failed, got.errors, got.skipped), (0, 0, 0))

    def test_collected_stays_none_when_unreported(self):
        self.assertIsNone(tg.parse_summary("5 passed").collected)

    def test_case_does_not_matter(self):
        self.assertEqual(tg.parse_summary("5 PASSED, 1 SKIPPED").skipped, 1)


class TestCounts(unittest.TestCase):
    def test_ran_excludes_skips(self):
        self.assertEqual(tg.Counts(passed=5, failed=1, skipped=3).ran, 6)


if __name__ == "__main__":
    unittest.main()
