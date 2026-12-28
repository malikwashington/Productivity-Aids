import unittest

import _libpath  # noqa: F401
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS
from ground_rules.errors import EmptyInput, InputError, NonFinite

from budgets.threshold_margin import (
    BREACHED,
    IN_MARGIN,
    WITHIN,
    Threshold,
    evaluate,
    get,
    load,
    propose,
)

TABLE = {
    "row_drop": {"value": 100.0, "margin": 5.0},
    "latency_ms": {"value": 250.0, "margin": 25.0},
}


class MarginsMustBeRealMargins(unittest.TestCase):
    def test_a_margin_of_one_is_refused(self):
        # On an integer quantity it is the smallest possible difference, so it
        # admits the adjacent value. b3 2: that is now the caller's min_margin, not a fixed 1.
        with self.assertRaises(ValueError) as caught:
            load({"k": {"value": 100, "margin": 1}}, min_margin=1)
        self.assertIn("admits the adjacent value", str(caught.exception))

    def test_a_margin_below_one_is_refused(self):
        with self.assertRaises(ValueError):
            load({"k": {"value": 100, "margin": 0.5}}, min_margin=1)

    def test_a_margin_as_large_as_the_value_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            load({"k": {"value": 10, "margin": 10}})
        self.assertIn("swallowed the bound", str(caught.exception))

    def test_a_missing_margin_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            load({"k": {"value": 100}})
        self.assertIn("alternating verdicts", str(caught.exception))

    def test_a_missing_value_is_refused(self):
        with self.assertRaises(ValueError):
            load({"k": {"margin": 5}})

    def test_a_sound_table_loads(self):
        loaded = load(TABLE)
        self.assertEqual(sorted(loaded), ["latency_ms", "row_drop"])
        self.assertEqual(loaded["row_drop"].margin, 5.0)


class NoDefaultsInCode(unittest.TestCase):
    def test_an_empty_table_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            load({})
        self.assertIn("passes vacuously", str(caught.exception))

    def test_an_absent_key_raises_rather_than_falling_back(self):
        # The defining property: otherwise the configured value and the effective
        # value differ, and the configured one is what everybody reads.
        with self.assertRaises(ValueError) as caught:
            get(load(TABLE), "unknown")
        self.assertIn("what everybody reads", str(caught.exception))

    def test_a_present_key_is_returned(self):
        self.assertEqual(get(load(TABLE), "row_drop").value, 100.0)


class Evaluation(unittest.TestCase):
    def test_clear_of_the_margin_is_within(self):
        threshold = load(TABLE)["row_drop"]
        result = evaluate(80, threshold)
        self.assertEqual(result.state, WITHIN)
        self.assertTrue(result.ok)
        self.assertTrue(result.decisive)

    def test_inside_the_margin_is_neither(self):
        threshold = load(TABLE)["row_drop"]
        result = evaluate(98, threshold)
        self.assertEqual(result.state, IN_MARGIN)
        self.assertFalse(result.ok)
        self.assertFalse(result.decisive)
        self.assertIn("would lose the bound", result.reason)

    def test_past_the_margin_is_breached(self):
        threshold = load(TABLE)["row_drop"]
        result = evaluate(120, threshold)
        self.assertEqual(result.state, BREACHED)
        self.assertTrue(result.decisive)

    def test_exactly_at_the_threshold_is_in_the_margin(self):
        self.assertEqual(evaluate(100, load(TABLE)["row_drop"]).state, IN_MARGIN)

    def test_exactly_at_the_upper_margin_edge_is_in_the_margin(self):
        self.assertEqual(evaluate(105, load(TABLE)["row_drop"]).state, IN_MARGIN)

    def test_the_threshold_name_travels_with_the_evaluation(self):
        self.assertEqual(evaluate(80, load(TABLE)["row_drop"]).threshold, "row_drop")


class ProposalsAreReviewedNotApplied(unittest.TestCase):
    def test_a_proposal_records_who_and_why_and_changes_nothing(self):
        thresholds = load(TABLE)
        proposal = propose(
            thresholds, "row_drop", 150, reason="volume tripled", by="data-owner"
        )
        self.assertEqual(proposal.current_value, 100.0)
        self.assertEqual(proposal.proposed_value, 150.0)
        self.assertEqual(thresholds["row_drop"].value, 100.0)

    def test_the_description_names_the_direction(self):
        thresholds = load(TABLE)
        self.assertIn(
            "loosen",
            propose(thresholds, "row_drop", 150, reason="r", by="o").describe(),
        )
        self.assertIn(
            "tighten",
            propose(thresholds, "row_drop", 50, reason="r", by="o").describe(),
        )

    def test_a_proposal_without_a_reason_is_refused(self):
        with self.assertRaises(ValueError):
            propose(load(TABLE), "row_drop", 150, reason="  ", by="o")

    def test_a_proposal_without_a_proposer_is_refused(self):
        with self.assertRaises(ValueError):
            propose(load(TABLE), "row_drop", 150, reason="r", by="")

    def test_a_no_op_proposal_is_refused(self):
        with self.assertRaises(ValueError):
            propose(load(TABLE), "row_drop", 100, reason="r", by="o")

    def test_proposing_an_unknown_threshold_raises(self):
        with self.assertRaises(ValueError):
            propose(load(TABLE), "unknown", 1, reason="r", by="o")


class DefectsB3Item2(unittest.TestCase):
    """b3 2: a margin had to exceed 1, so no fractional quantity could be configured."""

    def test_b3_2_a_fractional_margin_loads_by_default(self):
        loaded = load({"ratio": {"value": 0.9, "margin": 0.05}})
        self.assertEqual(loaded["ratio"].margin, 0.05)

    def test_b3_2_a_margin_of_one_loads_by_default(self):
        self.assertEqual(load({"k": {"value": 100, "margin": 1}})["k"].margin, 1.0)

    def test_b3_2_min_margin_is_the_floor_the_margin_must_exceed(self):
        load({"k": {"value": 100, "margin": 1.5}}, min_margin=1)
        with self.assertRaises(InputError):
            load({"k": {"value": 100, "margin": 1}}, min_margin=1)

    def test_b3_2_a_zero_margin_is_refused_by_default(self):
        with self.assertRaises(InputError):
            load({"k": {"value": 100, "margin": 0}})

    def test_b3_2_a_negative_margin_is_refused(self):
        with self.assertRaises(InputError):
            load({"k": {"value": 100, "margin": -2}})

    def test_b3_2_the_margin_must_be_smaller_than_the_magnitude_of_a_negative_value(self):
        with self.assertRaises(InputError) as caught:
            load({"k": {"value": -10, "margin": 10}})
        self.assertIn("swallowed the bound", str(caught.exception))
        self.assertEqual(load({"k": {"value": -10, "margin": 9}})["k"].margin, 9.0)

    def test_b3_2_a_zero_value_cannot_hold_a_margin(self):
        with self.assertRaises(InputError):
            load({"k": {"value": 0, "margin": 0.5}})

    def test_b3_2_non_finite_margins_and_values_raise(self):
        for bad in (float("nan"), float("inf"), float("-inf"), True, "5"):
            with self.subTest(bad=bad):
                with self.assertRaises(NonFinite):
                    load({"k": {"value": 100, "margin": bad}})
                with self.assertRaises(NonFinite):
                    load({"k": {"value": bad, "margin": 5}})

    def test_b3_2_min_margin_must_be_finite_and_not_negative(self):
        with self.assertRaises(NonFinite):
            load({"k": {"value": 100, "margin": 5}}, min_margin=float("nan"))
        with self.assertRaises(InputError):
            load({"k": {"value": 100, "margin": 5}}, min_margin=-1)

    def test_an_empty_table_is_empty_input(self):
        with self.assertRaises(EmptyInput):
            load({})


class DefectsB3Item15(unittest.TestCase):
    """b3 15: a NaN observation read as WITHIN, so the check failed open."""

    TH = Threshold("x", 10.0, 3.0)

    def test_b3_15_a_nan_observation_raises(self):
        with self.assertRaises(NonFinite):
            evaluate(float("nan"), self.TH)

    def test_b3_15_infinite_observations_raise(self):
        for bad in (float("inf"), float("-inf")):
            with self.assertRaises(NonFinite):
                evaluate(bad, self.TH)

    def test_b3_15_a_nan_value_in_a_table_is_refused_before_it_can_be_evaluated(self):
        with self.assertRaises(NonFinite):
            load({"x": {"value": "nan", "margin": 5}})

    def test_the_verdict_follows_the_state(self):
        self.assertEqual(evaluate(0.0, self.TH).verdict, PASS)
        self.assertEqual(evaluate(10.0, self.TH).verdict, INCONCLUSIVE)
        self.assertEqual(evaluate(99.0, self.TH).verdict, FAIL)


if __name__ == "__main__":
    unittest.main()
