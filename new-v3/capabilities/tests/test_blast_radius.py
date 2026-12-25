import unittest

from blast_radius import (
    ALLOWED,
    BLOCKED_EMPTY,
    BLOCKED_EXHAUSTED,
    Rails,
    allowance,
    validate,
)

RAILS = Rails(fraction=0.1, floor=5, cap=100)


class EachRailCoversWhereTheOthersFail(unittest.TestCase):
    def test_the_floor_rescues_a_small_population(self):
        # Ten percent of six is zero, so the run would do nothing and report
        # success.
        result = allowance(6, RAILS)
        self.assertEqual(result.permitted, 5)
        self.assertEqual(result.binding_rail, "floor")

    def test_the_fraction_binds_in_the_middle(self):
        result = allowance(500, RAILS)
        self.assertEqual(result.permitted, 50)
        self.assertEqual(result.binding_rail, "fraction")

    def test_the_cap_binds_on_a_large_population(self):
        # Ten percent of four million is not a blast radius anybody agreed to.
        result = allowance(4_000_000, RAILS)
        self.assertEqual(result.permitted, 100)
        self.assertEqual(result.binding_rail, "cap")

    def test_the_binding_rail_is_named_in_the_reason(self):
        self.assertIn("bound by the cap", allowance(4_000_000, RAILS).reason)


class PriorWorkIsSubtracted(unittest.TestCase):
    def test_a_retry_does_not_re_mint_the_allowance(self):
        result = allowance(500, RAILS, already_done=30)
        self.assertEqual(result.permitted, 20)

    def test_an_exhausted_allowance_blocks(self):
        result = allowance(500, RAILS, already_done=50)
        self.assertEqual(result.status, BLOCKED_EXHAUSTED)
        self.assertEqual(result.permitted, 0)
        self.assertFalse(result.ok)

    def test_more_prior_work_than_the_allowance_still_blocks(self):
        self.assertEqual(allowance(500, RAILS, already_done=9999).status, BLOCKED_EXHAUSTED)

    def test_negative_prior_work_is_refused(self):
        with self.assertRaises(ValueError):
            allowance(500, RAILS, already_done=-1)


class AnEmptyPopulationIsBlind(unittest.TestCase):
    def test_no_population_yields_no_allowance(self):
        result = allowance(0, RAILS)
        self.assertEqual(result.status, BLOCKED_EMPTY)
        self.assertIn("blind read", result.reason)

    def test_a_negative_population_is_refused(self):
        with self.assertRaises(ValueError):
            allowance(-1, RAILS)


class ContradictoryRailsAreRefusedUpFront(unittest.TestCase):
    def test_a_cap_the_fraction_can_never_reach_is_refused(self):
        # The defining property: raising such a cap only appears to tighten the
        # guard.
        with self.assertRaises(ValueError) as caught:
            validate(Rails(fraction=0.1, floor=5, cap=100), expected_population=500)
        self.assertIn("never binds", str(caught.exception))

    def test_a_reachable_cap_validates(self):
        validate(Rails(fraction=0.1, floor=5, cap=100), expected_population=2000)

    def test_a_cap_below_the_floor_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            validate(Rails(fraction=0.5, floor=50, cap=10), expected_population=1000)
        self.assertIn("can never apply", str(caught.exception))

    def test_a_floor_of_zero_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            validate(Rails(fraction=0.1, floor=0, cap=10), expected_population=1000)
        self.assertIn("report success", str(caught.exception))

    def test_a_fraction_outside_zero_to_one_is_refused(self):
        for fraction in (0.0, 1.5, -0.1):
            with self.subTest(fraction=fraction):
                with self.assertRaises(ValueError):
                    validate(Rails(fraction, 5, 10), expected_population=100)

    def test_validation_without_an_expected_population_still_checks_the_rails(self):
        validate(Rails(fraction=0.1, floor=5, cap=100), expected_population=0)
        with self.assertRaises(ValueError):
            validate(Rails(fraction=0.1, floor=5, cap=0), expected_population=0)


class AllowedResults(unittest.TestCase):
    def test_an_allowed_result_is_positive_and_reports_every_rail(self):
        result = allowance(500, RAILS)
        self.assertEqual(result.status, ALLOWED)
        self.assertTrue(result.ok)
        for fragment in ("fraction=50", "floor=5", "cap=100"):
            self.assertIn(fragment, result.reason)


if __name__ == "__main__":
    unittest.main()
