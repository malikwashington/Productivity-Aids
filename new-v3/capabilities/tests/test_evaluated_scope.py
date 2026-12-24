import unittest

from evaluated_scope import (
    FAIL,
    PASS,
    UNEVALUATED,
    Outcome,
    exit_code,
    require_clean,
    rollup,
)

REGISTERED = ["rule-a", "rule-b", "rule-c"]


def passing(name, compared=4, expected=4):
    return Outcome(name, PASS, compared, expected)


class TheDenominatorIsTheRegistry(unittest.TestCase):
    def test_a_registered_rule_with_no_result_is_unevaluated(self):
        # The case a results-only rollup cannot see at all.
        summary = rollup([passing("rule-a")], registered=REGISTERED)
        self.assertEqual(summary.unevaluated, 2)
        self.assertEqual(summary.ran, 1)
        self.assertEqual(summary.registered, 3)

    def test_the_summary_prints_ran_of_registered(self):
        line = rollup([passing("rule-a")], registered=REGISTERED).describe()
        self.assertIn("1 of 3 registered check(s) ran", line)

    def test_the_registry_is_required(self):
        with self.assertRaises(ValueError) as caught:
            rollup([], registered=None)
        self.assertIn("gets it wrong", str(caught.exception))

    def test_a_result_from_an_unregistered_rule_is_reported(self):
        summary = rollup([passing("rule-z")], registered=REGISTERED)
        self.assertEqual(summary.unregistered, ("rule-z",))
        self.assertIn("unregistered checks", summary.describe())


class ShortComparisons(unittest.TestCase):
    def test_a_rule_that_compared_fewer_operands_than_intended_is_reported(self):
        outcomes = [
            Outcome("rule-a", PASS, compared=4, expected=16),
            passing("rule-b"),
            passing("rule-c"),
        ]
        summary = rollup(outcomes, registered=REGISTERED)
        self.assertEqual(summary.failed, 0)
        self.assertEqual(summary.short_comparisons, ("rule-a (4 of 16)",))
        self.assertFalse(summary.clean)

    def test_a_rule_declaring_no_operand_count_is_not_short(self):
        outcomes = [Outcome(name, PASS) for name in REGISTERED]
        self.assertEqual(rollup(outcomes, registered=REGISTERED).short_comparisons, ())

    def test_comparing_more_than_intended_is_not_short(self):
        outcomes = [
            Outcome("rule-a", PASS, compared=20, expected=16),
            passing("rule-b"),
            passing("rule-c"),
        ]
        self.assertTrue(rollup(outcomes, registered=REGISTERED).clean)


class Counting(unittest.TestCase):
    def test_passes_and_failures_are_counted_separately(self):
        outcomes = [passing("rule-a"), Outcome("rule-b", FAIL), passing("rule-c")]
        summary = rollup(outcomes, registered=REGISTERED)
        self.assertEqual((summary.passed, summary.failed, summary.ran), (2, 1, 3))

    def test_an_explicit_unevaluated_result_is_counted_as_such(self):
        outcomes = [passing("rule-a"), Outcome("rule-b", UNEVALUATED), passing("rule-c")]
        summary = rollup(outcomes, registered=REGISTERED)
        self.assertEqual(summary.unevaluated, 1)
        self.assertEqual(summary.ran, 2)

    def test_an_unknown_state_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            rollup([Outcome("rule-a", "maybe")], registered=["rule-a"])
        self.assertIn("maybe", str(caught.exception))

    def test_a_full_clean_run_is_clean(self):
        outcomes = [passing(name) for name in REGISTERED]
        self.assertTrue(rollup(outcomes, registered=REGISTERED).clean)


class ExitCode(unittest.TestCase):
    def test_a_clean_run_exits_zero(self):
        summary = rollup([passing(name) for name in REGISTERED], registered=REGISTERED)
        self.assertEqual(exit_code(summary), 0)

    def test_a_failure_exits_one(self):
        outcomes = [Outcome("rule-a", FAIL), passing("rule-b"), passing("rule-c")]
        self.assertEqual(exit_code(rollup(outcomes, registered=REGISTERED)), 1)

    def test_incomplete_coverage_exits_non_zero(self):
        # If unevaluated maps to zero, every one of these ships green no matter
        # how good the summary is.
        summary = rollup([passing("rule-a")], registered=REGISTERED)
        self.assertEqual(exit_code(summary), 2)

    def test_opting_out_is_a_visible_decision_at_the_call_site(self):
        summary = rollup([passing("rule-a")], registered=REGISTERED)
        self.assertEqual(exit_code(summary, unevaluated_is_failure=False), 0)

    def test_an_empty_registry_exits_non_zero(self):
        self.assertEqual(exit_code(rollup([], registered=[])), 2)

    def test_a_failure_outranks_an_opt_out(self):
        outcomes = [Outcome("rule-a", FAIL)]
        summary = rollup(outcomes, registered=REGISTERED)
        self.assertEqual(exit_code(summary, unevaluated_is_failure=False), 1)


class RequireClean(unittest.TestCase):
    def test_raises_with_the_full_summary(self):
        with self.assertRaises(ValueError) as caught:
            require_clean(rollup([passing("rule-a")], registered=REGISTERED))
        self.assertIn("1 of 3 registered", str(caught.exception))

    def test_a_clean_summary_does_not_raise(self):
        require_clean(rollup([passing(name) for name in REGISTERED], registered=REGISTERED))


if __name__ == "__main__":
    unittest.main()
