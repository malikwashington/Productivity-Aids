import unittest

from shrink_gate import BLIND, PROCEED, PROVE_EACH, REFUSE, assess, require_actionable


class AnEmptyPopulationIsBlind(unittest.TestCase):
    def test_zero_live_against_a_known_population_is_blind_not_total(self):
        # The defining property: "everything vanished" and "the source did not
        # answer" are the same observation and opposite conclusions.
        assessment = assess(0, 1000)
        self.assertEqual(assessment.state, BLIND)
        self.assertFalse(assessment.may_act)
        self.assertIn("opposite conclusions", assessment.reason)

    def test_blind_is_reported_even_when_one_item_was_known(self):
        self.assertEqual(assess(0, 1).state, BLIND)

    def test_an_empty_known_population_has_no_shrinkage_to_judge(self):
        assessment = assess(0, 0)
        self.assertEqual(assessment.state, PROCEED)
        self.assertIsNone(assessment.vanished_share)


class ThreeBands(unittest.TestCase):
    def test_a_small_shrinkage_proceeds(self):
        assessment = assess(950, 1000)
        self.assertEqual(assessment.state, PROCEED)
        self.assertEqual(assessment.vanished, 50)

    def test_a_moderate_shrinkage_demands_per_key_proof(self):
        assessment = assess(700, 1000)
        self.assertEqual(assessment.state, PROVE_EACH)
        self.assertTrue(assessment.needs_per_key_proof)
        self.assertIn("proven individually", assessment.reason)

    def test_a_large_shrinkage_refuses(self):
        assessment = assess(200, 1000)
        self.assertEqual(assessment.state, REFUSE)
        self.assertIn("more likely than a world that did", assessment.reason)

    def test_the_lower_boundary_is_exclusive(self):
        self.assertEqual(assess(900, 1000).state, PROCEED)
        self.assertEqual(assess(899, 1000).state, PROVE_EACH)

    def test_the_upper_boundary_is_exclusive(self):
        self.assertEqual(assess(500, 1000).state, PROVE_EACH)
        self.assertEqual(assess(499, 1000).state, REFUSE)

    def test_a_growing_population_proceeds(self):
        assessment = assess(1200, 1000)
        self.assertEqual(assessment.state, PROCEED)
        self.assertEqual(assessment.vanished, 0)


class Thresholds(unittest.TestCase):
    def test_the_thresholds_are_configurable(self):
        self.assertEqual(
            assess(700, 1000, prove_above=0.4, refuse_above=0.8).state, PROCEED
        )

    def test_a_single_threshold_is_refused(self):
        with self.assertRaises(ValueError):
            assess(500, 1000, prove_above=0.5, refuse_above=0.5)

    def test_an_inverted_pair_is_refused(self):
        with self.assertRaises(ValueError):
            assess(500, 1000, prove_above=0.8, refuse_above=0.2)

    def test_a_zero_lower_threshold_is_refused(self):
        with self.assertRaises(ValueError):
            assess(500, 1000, prove_above=0.0, refuse_above=0.5)

    def test_negative_counts_are_refused(self):
        with self.assertRaises(ValueError):
            assess(-1, 1000)


class ReportedNumbers(unittest.TestCase):
    def test_the_share_and_the_count_are_both_reported(self):
        assessment = assess(750, 1000)
        self.assertEqual(assessment.vanished, 250)
        self.assertAlmostEqual(assessment.vanished_share, 0.25)
        self.assertIn("250 of 1000", assessment.reason)


class RequireActionable(unittest.TestCase):
    def test_raises_on_a_blind_read(self):
        with self.assertRaises(ValueError) as caught:
            require_actionable(0, 1000)
        self.assertIn(BLIND, str(caught.exception))

    def test_raises_when_per_key_proof_is_required(self):
        with self.assertRaises(ValueError) as caught:
            require_actionable(700, 1000)
        self.assertIn(PROVE_EACH, str(caught.exception))

    def test_a_small_shrinkage_does_not_raise(self):
        require_actionable(950, 1000)


if __name__ == "__main__":
    unittest.main()
