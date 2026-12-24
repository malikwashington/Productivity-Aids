import unittest

from junit_gate import (
    CONTRADICTORY,
    FAIL,
    NOTHING_RAN,
    OVER_SKIP_BUDGET,
    PASS,
    audit,
    require_pass,
)


def suite(tests, failures=0, errors=0, skipped=0):
    return (
        '<testsuite name="s" tests="%d" failures="%d" errors="%d" skipped="%d"/>'
        % (tests, failures, errors, skipped)
    )


class SkippedIsNeverFoldedIntoPassed(unittest.TestCase):
    def test_a_fully_skipped_run_is_not_a_pass(self):
        # The defining property: "50 tests, 0 failed" is the most misleading
        # summary a report can carry, because the test count is honest.
        result = audit({"a.xml": suite(50, skipped=50)})
        self.assertEqual(result.status, NOTHING_RAN)
        self.assertEqual(result.tests, 50)
        self.assertEqual(result.executed, 0)
        self.assertEqual(result.skipped, 50)

    def test_the_counts_are_reported_separately(self):
        result = audit({"a.xml": suite(10, failures=1, skipped=2)})
        self.assertEqual(
            (result.tests, result.failures, result.skipped, result.executed), (10, 1, 2, 8)
        )

    def test_the_skip_ratio_over_an_empty_report_is_none_not_zero(self):
        self.assertIsNone(audit({"a.xml": suite(0)}).skip_ratio)


class NothingRan(unittest.TestCase):
    def test_an_empty_report_set_does_not_pass(self):
        self.assertEqual(audit({}).status, NOTHING_RAN)

    def test_a_report_with_no_cases_does_not_pass(self):
        self.assertEqual(audit({"a.xml": suite(0)}).status, NOTHING_RAN)

    def test_the_minimum_is_configurable(self):
        self.assertEqual(audit({"a.xml": suite(3)}, min_executed=5).status, NOTHING_RAN)
        self.assertEqual(audit({"a.xml": suite(5)}, min_executed=5).status, PASS)

    def test_a_minimum_below_one_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            audit({"a.xml": suite(1)}, min_executed=0)
        self.assertIn("is not a gate", str(caught.exception))


class SkipBudget(unittest.TestCase):
    def test_any_skip_fails_the_default_budget(self):
        result = audit({"a.xml": suite(10, skipped=1)})
        self.assertEqual(result.status, OVER_SKIP_BUDGET)
        self.assertIn("10.0%", result.reason)

    def test_a_declared_budget_admits_skips_up_to_it(self):
        self.assertEqual(audit({"a.xml": suite(10, skipped=1)}, allow_skip_ratio=0.1).status, PASS)

    def test_the_budget_is_exceeded_above_it_not_at_it(self):
        self.assertEqual(
            audit({"a.xml": suite(10, skipped=2)}, allow_skip_ratio=0.1).status,
            OVER_SKIP_BUDGET,
        )

    def test_a_budget_outside_zero_to_one_is_refused(self):
        with self.assertRaises(ValueError):
            audit({"a.xml": suite(1)}, allow_skip_ratio=1.5)


class UnparseableEvidence(unittest.TestCase):
    def test_a_malformed_report_raises_rather_than_counting_as_zero(self):
        with self.assertRaises(ValueError) as caught:
            audit({"a.xml": "<testsuite tests='1'"})
        self.assertIn("not clean evidence", str(caught.exception))

    def test_a_non_numeric_total_raises(self):
        with self.assertRaises(ValueError) as caught:
            audit({"a.xml": '<testsuite tests="many"/>'})
        self.assertIn("not a number", str(caught.exception))

    def test_a_missing_attribute_counts_as_zero_rather_than_raising(self):
        result = audit({"a.xml": '<testsuite tests="4"/>'})
        self.assertEqual((result.failures, result.skipped), (0, 0))


class ReportStructures(unittest.TestCase):
    def test_a_testsuites_wrapper_is_totalled(self):
        document = "<testsuites>%s%s</testsuites>" % (suite(3), suite(4, failures=1))
        result = audit(document and {"a.xml": document})
        self.assertEqual((result.tests, result.failures), (7, 1))

    def test_several_files_are_totalled(self):
        result = audit({"a.xml": suite(3), "b.xml": suite(4)})
        self.assertEqual((result.files, result.tests), (2, 7))

    def test_contradictory_totals_are_their_own_status(self):
        result = audit({"a.xml": suite(5, skipped=9)})
        self.assertEqual(result.status, CONTRADICTORY)
        self.assertIn("do not reconcile", result.reason)

    def test_more_failures_than_tests_is_contradictory(self):
        self.assertEqual(audit({"a.xml": suite(2, failures=5)}).status, CONTRADICTORY)


class RealOutcomes(unittest.TestCase):
    def test_a_clean_run_passes(self):
        result = audit({"a.xml": suite(12)})
        self.assertTrue(result.ok)
        self.assertIn("12 case(s) executed and passed", result.reason)

    def test_a_failing_run_fails(self):
        result = audit({"a.xml": suite(12, failures=2)})
        self.assertEqual(result.status, FAIL)

    def test_an_errored_run_fails(self):
        self.assertEqual(audit({"a.xml": suite(12, errors=1)}).status, FAIL)

    def test_the_description_carries_every_count(self):
        line = audit({"a.xml": suite(12, failures=2)}).describe()
        for fragment in ("12 test(s)", "12 executed", "0 skipped", "2 failed"):
            self.assertIn(fragment, line)


class RequirePass(unittest.TestCase):
    def test_raises_on_a_skipped_out_run(self):
        with self.assertRaises(ValueError) as caught:
            require_pass({"a.xml": suite(50, skipped=50)})
        self.assertIn("nothing-ran", str(caught.exception))

    def test_returns_the_result_on_a_real_pass(self):
        self.assertTrue(require_pass({"a.xml": suite(4)}).ok)


if __name__ == "__main__":
    unittest.main()
