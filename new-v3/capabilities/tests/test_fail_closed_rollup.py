import unittest

from fail_closed_rollup import (
    ALLOW,
    DENY,
    NOT_EVALUATED,
    Result,
    combine,
    require_allowed,
)

EXPECTED = ["scope", "quota", "window"]


def allowing(*names):
    return [Result(name, ALLOW) for name in names]


class AbsenceIsNotPermission(unittest.TestCase):
    def test_every_expected_rule_running_and_allowing_allows(self):
        verdict = combine(allowing(*EXPECTED), expected=EXPECTED)
        self.assertTrue(verdict.allowed)

    def test_a_rule_that_produced_no_result_denies(self):
        # The defining property: a rule that failed to load contributes nothing,
        # and nothing is not a denial.
        verdict = combine(allowing("scope", "quota"), expected=EXPECTED)
        self.assertEqual(verdict.outcome, DENY)
        self.assertEqual(verdict.missing, ("window",))
        self.assertIn("as loud as a denial", verdict.reason)

    def test_an_empty_result_list_denies(self):
        verdict = combine([], expected=EXPECTED)
        self.assertEqual(verdict.outcome, DENY)
        self.assertEqual(len(verdict.missing), 3)

    def test_an_empty_expected_set_is_not_evaluated(self):
        verdict = combine([], expected=[])
        self.assertEqual(verdict.outcome, NOT_EVALUATED)
        self.assertIn("not a permission", verdict.reason)

    def test_the_expected_set_is_required(self):
        with self.assertRaises(ValueError) as caught:
            combine([], expected=None)
        self.assertIn("silent consent", str(caught.exception))


class UnrecognisedDecisionsDeny(unittest.TestCase):
    def test_a_decision_the_combiner_does_not_know_denies(self):
        results = allowing("scope", "quota") + [Result("window", "indeterminate")]
        verdict = combine(results, expected=EXPECTED)
        self.assertEqual(verdict.outcome, DENY)
        self.assertEqual(len(verdict.unrecognised), 1)
        self.assertIn("indeterminate", verdict.unrecognised[0])

    def test_a_none_decision_denies(self):
        results = allowing("scope", "quota") + [Result("window", None)]
        self.assertEqual(combine(results, expected=EXPECTED).outcome, DENY)

    def test_an_unrecognised_value_is_named(self):
        results = allowing("scope", "quota") + [Result("window", "ALLOW")]
        verdict = combine(results, expected=EXPECTED)
        self.assertIn("'ALLOW'", verdict.reason)


class RealDenials(unittest.TestCase):
    def test_a_denial_is_reported_with_its_detail(self):
        results = allowing("scope", "quota") + [Result("window", DENY, "outside hours")]
        verdict = combine(results, expected=EXPECTED)
        self.assertIn("outside hours", verdict.denied_by[0])

    def test_a_single_denial_cannot_be_outvoted(self):
        results = allowing("scope", "quota") + [Result("window", DENY)]
        self.assertEqual(combine(results, expected=EXPECTED).outcome, DENY)

    def test_every_class_appears_in_one_verdict(self):
        results = [
            Result("scope", DENY, "out of scope"),
            Result("quota", "weird"),
        ]
        verdict = combine(results, expected=EXPECTED)
        self.assertEqual(len(verdict.denied_by), 1)
        self.assertEqual(len(verdict.unrecognised), 1)
        self.assertEqual(verdict.missing, ("window",))


class UnexpectedResults(unittest.TestCase):
    def test_a_result_from_a_rule_not_expected_denies(self):
        verdict = combine(allowing(*EXPECTED, "extra"), expected=EXPECTED)
        self.assertEqual(verdict.outcome, DENY)
        self.assertEqual(verdict.unexpected, ("extra",))
        self.assertIn("not the one that was configured", verdict.reason)


class DuplicateResults(unittest.TestCase):
    def test_the_first_result_for_a_rule_is_the_one_used(self):
        results = [Result("scope", DENY, "first"), Result("scope", ALLOW)] + allowing(
            "quota", "window"
        )
        self.assertEqual(combine(results, expected=EXPECTED).outcome, DENY)


class RequireAllowed(unittest.TestCase):
    def test_raises_with_the_outcome_and_reason(self):
        with self.assertRaises(ValueError) as caught:
            require_allowed(allowing("scope"), expected=EXPECTED)
        message = str(caught.exception)
        self.assertIn(DENY, message)
        self.assertIn("quota", message)

    def test_a_full_allow_does_not_raise(self):
        self.assertTrue(require_allowed(allowing(*EXPECTED), expected=EXPECTED).allowed)


if __name__ == "__main__":
    unittest.main()
