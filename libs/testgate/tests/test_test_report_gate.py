"""Tests for test_report_gate.

The defining behaviours: a run that collected nothing is rejected, and so is one where tests were
skipped. Both exit 0 from the runner, which is exactly why the gate reads the counts instead of the
status. A suite checking only pass/fail would pass against `exit_code == 0`, the thing being replaced.

    python3 -B -m unittest discover -s libs/testgate/tests -t libs/testgate
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from ground_rules.errors import InputError
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS
from testgate import report_gate as tg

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


class TestVerdicts(unittest.TestCase):
    """Zero tests run is never a pass, and the four-state verdict says which way it is wrong."""

    def test_nothing_at_all_is_inconclusive_never_pass(self):
        for counts in (tg.Counts(), tg.Counts(collected=0), tg.Counts(skipped=5), tg.Counts(collected=0, skipped=3)):
            with self.subTest(counts=counts):
                got = GATE.judge(counts)
                self.assertFalse(got.ok)
                self.assertEqual(got.verdict, INCONCLUSIVE)
                self.assertEqual(got.state, tg.NOTHING_RAN)

    def test_a_clean_run_is_the_only_pass(self):
        got = GATE.judge(tg.Counts(passed=3))
        self.assertEqual((got.ok, got.verdict, got.state), (True, PASS, tg.ACCEPTED))

    def test_a_failure_outranks_a_run_that_collected_nothing(self):
        got = GATE.judge(tg.Counts(failed=2, collected=0))
        self.assertEqual((got.verdict, got.state), (FAIL, tg.FAILED))
        self.assertGreaterEqual(len(got.reasons), 2)

    def test_collection_errors_fail(self):
        self.assertEqual(GATE.judge(tg.Counts(passed=10, errors=1)).verdict, FAIL)

    def test_skips_over_budget_fail_unless_nothing_ran_first(self):
        self.assertEqual(GATE.judge(tg.Counts(passed=10, skipped=1)).state, tg.OVER_SKIP_BUDGET)
        self.assertEqual(GATE.judge(tg.Counts(passed=0, skipped=5)).state, tg.NOTHING_RAN)

    def test_tests_that_neither_ran_nor_were_skipped_are_inconclusive(self):
        got = GATE.judge(tg.Counts(passed=5, skipped=1, collected=10))
        self.assertEqual((got.state, got.verdict), (tg.UNACCOUNTED, INCONCLUSIVE))

    def test_a_changed_tracked_exclusion_fails(self):
        got = tg.Gate(allow_skipped=2, require_declared_skips=True).judge(tg.Counts(passed=10, skipped=1))
        self.assertEqual((got.state, got.verdict), (tg.SKIPS_CHANGED, FAIL))

    def test_every_state_is_mapped_to_a_verdict(self):
        for state in (tg.ACCEPTED, tg.FAILED, tg.NOTHING_RAN, tg.UNACCOUNTED, tg.OVER_SKIP_BUDGET, tg.SKIPS_CHANGED):
            self.assertIn(tg.VERDICT_OF[state], (PASS, INCONCLUSIVE, FAIL))


class TestSkipRatio(unittest.TestCase):
    def test_a_ratio_admits_skips_up_to_it_and_not_past_it(self):
        gate = tg.Gate(allow_skip_ratio=0.1)
        self.assertTrue(gate.judge(tg.Counts(passed=9, skipped=1)).ok)
        self.assertFalse(gate.judge(tg.Counts(passed=8, skipped=2)).ok)

    def test_a_skip_must_fit_every_budget_that_was_given(self):
        gate = tg.Gate(allow_skipped=1, allow_skip_ratio=0.1)
        self.assertFalse(gate.judge(tg.Counts(passed=3, skipped=1)).ok)    # 25%: over the ratio
        self.assertFalse(gate.judge(tg.Counts(passed=90, skipped=10)).ok)  # 10 skips: over the count
        self.assertFalse(gate.judge(tg.Counts(passed=8, skipped=2)).ok)
        self.assertTrue(gate.judge(tg.Counts(passed=19, skipped=1)).ok)    # 5% and one skip

    def test_a_budget_not_given_does_not_bind_and_none_given_allows_no_skip(self):
        self.assertTrue(tg.Gate(allow_skipped=5).judge(tg.Counts(passed=6, skipped=5)).ok)
        self.assertTrue(tg.Gate(allow_skip_ratio=0.5).judge(tg.Counts(passed=1, skipped=1)).ok)
        self.assertFalse(tg.Gate().judge(tg.Counts(passed=10, skipped=1)).ok)
        self.assertTrue(tg.Gate().judge(tg.Counts(passed=10)).ok)

    def test_the_ratio_is_taken_over_the_collected_when_that_is_larger(self):
        self.assertFalse(tg.Gate(allow_skip_ratio=0.1).judge(tg.Counts(passed=8, skipped=1, collected=10)).ok)

    def test_a_ratio_outside_zero_to_one_or_not_finite_is_refused(self):
        for bad in (1.5, -0.1, float("nan"), float("inf"), "0.1", True):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    tg.Gate(allow_skip_ratio=bad)


class TestBadCountsAreInputErrors(unittest.TestCase):
    def test_a_count_that_is_not_a_whole_non_negative_number_is_refused(self):
        for field in ("passed", "failed", "errors", "skipped", "collected"):
            for bad in (-1, 1.5, "3", True, float("nan"), float("inf")):
                with self.subTest(field=field, bad=bad):
                    with self.assertRaises(InputError):
                        GATE.judge(tg.Counts(**{field: bad}))

    def test_only_counts_are_judged(self):
        for bad in (None, {}, [], (1, 0, 0, 0, 1), "5 passed"):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    GATE.judge(bad)

    def test_gate_options_are_refused_when_malformed(self):
        for kwargs in ({"minimum": True}, {"minimum": 1.5}, {"allow_skipped": True}, {"allow_skipped": -1},
                       {"require_declared_skips": 1}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(InputError):
                    tg.Gate(**kwargs)

    def test_a_summary_must_be_text(self):
        for bad in (None, 5, b"5 passed", ["5 passed"]):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    tg.parse_summary(bad)


if __name__ == "__main__":
    unittest.main()
