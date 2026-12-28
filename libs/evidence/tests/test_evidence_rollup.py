import unittest

import _libpath  # noqa: F401
from ground_rules.errors import InputError, LoneString, NonFinite
from ground_rules.verdict import INCONCLUSIVE, PASS
from evidence.evidence_rollup import (
    CONFIDENT,
    NONE,
    PROBABLE,
    WEAK,
    WEIGHT_ASSERTED,
    WEIGHT_DERIVED,
    WEIGHT_OBSERVED,
    Evidence,
    rollup,
)


class AgreementCombines(unittest.TestCase):
    def test_three_weak_sources_agreeing_beat_one_weak_source(self):
        # max() cannot express corroboration.
        one = rollup([Evidence("a", "x", WEIGHT_ASSERTED)])
        three = rollup(
            [Evidence(name, "x", WEIGHT_ASSERTED) for name in ("a", "b", "c")]
        )
        self.assertGreater(three.score, one.score)

    def test_an_observed_source_alone_is_confident(self):
        verdict = rollup([Evidence("a", "x", WEIGHT_OBSERVED)])
        self.assertEqual(verdict.band, CONFIDENT)
        self.assertEqual(verdict.value, "x")

    def test_a_single_asserted_source_is_weak(self):
        self.assertEqual(rollup([Evidence("a", "x", WEIGHT_ASSERTED)]).band, WEAK)

    def test_two_derived_sources_reach_the_middle_band_or_better(self):
        verdict = rollup([Evidence("a", "x", WEIGHT_DERIVED), Evidence("b", "x", WEIGHT_DERIVED)])
        self.assertIn(verdict.band, (PROBABLE, CONFIDENT))

    def test_the_supporting_count_appears_in_the_reason(self):
        verdict = rollup([Evidence("a", "x", 0.5), Evidence("b", "x", 0.5)])
        self.assertIn("2 source(s)", verdict.reason)


class DisputeIsNotUncertainty(unittest.TestCase):
    def test_a_strong_dissenter_marks_the_result_contested(self):
        # Uncertain means "we do not know"; disputed means "we have two answers
        # and one is wrong".
        verdict = rollup(
            [
                Evidence("a", "x", WEIGHT_OBSERVED),
                Evidence("b", "y", WEIGHT_OBSERVED),
            ]
        )
        self.assertTrue(verdict.disputed)
        self.assertEqual(verdict.contested_by, ("b",))
        self.assertIn("two answers, not one uncertain answer", verdict.reason)

    def test_a_weak_dissenter_does_not_contest(self):
        verdict = rollup(
            [
                Evidence("a", "x", WEIGHT_OBSERVED),
                Evidence("b", "y", WEIGHT_ASSERTED),
            ]
        )
        self.assertFalse(verdict.disputed)

    def test_a_dissenter_does_not_drag_the_winner_into_the_middle_band(self):
        # Averaging would; noisy-OR does not.
        verdict = rollup(
            [
                Evidence("a", "x", WEIGHT_OBSERVED),
                Evidence("b", "y", WEIGHT_ASSERTED),
            ]
        )
        self.assertEqual(verdict.band, CONFIDENT)

    def test_a_contested_result_needs_review(self):
        verdict = rollup(
            [Evidence("a", "x", WEIGHT_OBSERVED), Evidence("b", "y", WEIGHT_OBSERVED)]
        )
        self.assertTrue(verdict.needs_review)

    def test_the_contest_threshold_is_configurable(self):
        verdict = rollup(
            [Evidence("a", "x", WEIGHT_OBSERVED), Evidence("b", "y", WEIGHT_DERIVED)],
            contest_above=0.9,
        )
        self.assertFalse(verdict.disputed)


class ReviewStateIsDerived(unittest.TestCase):
    def test_a_confident_undeclared_subject_needs_no_review(self):
        verdict = rollup([Evidence("a", "x", WEIGHT_OBSERVED)], subject_key="k-1")
        self.assertFalse(verdict.needs_review)

    def test_a_declared_key_is_reviewed_whatever_the_score(self):
        verdict = rollup(
            [Evidence("a", "x", WEIGHT_OBSERVED)],
            declared_keys=("k-1",),
            subject_key="k-1",
        )
        self.assertTrue(verdict.needs_review)
        self.assertIn("declared key", verdict.reason)

    def test_the_state_changes_with_the_evidence_rather_than_persisting(self):
        # A stored flag goes stale the moment the evidence changes.
        weak = rollup([Evidence("a", "x", WEIGHT_ASSERTED)])
        strong = rollup([Evidence("a", "x", WEIGHT_OBSERVED)])
        self.assertTrue(weak.needs_review)
        self.assertFalse(strong.needs_review)

    def test_a_probable_result_needs_review(self):
        verdict = rollup([Evidence("a", "x", 0.6)])
        self.assertEqual(verdict.band, PROBABLE)
        self.assertTrue(verdict.needs_review)


class NoEvidence(unittest.TestCase):
    def test_an_empty_set_needs_a_person_rather_than_a_band(self):
        verdict = rollup([])
        self.assertEqual(verdict.band, NONE)
        self.assertIsNone(verdict.value)
        self.assertTrue(verdict.needs_review)


class Validation(unittest.TestCase):
    def test_a_weight_outside_zero_to_one_is_refused(self):
        # Spec 2.2: 0 <= w <= 1, so only values below 0 and above 1 are refused.
        for weight in (1.5, -0.2, 1.0000001, -1e-9):
            with self.subTest(weight=weight):
                with self.assertRaises(ValueError):
                    rollup([Evidence("a", "x", weight)])

    def test_inverted_bands_are_refused(self):
        with self.assertRaises(ValueError):
            rollup([Evidence("a", "x", 0.5)], bands=(0.4, 0.8))

    def test_bands_above_one_are_refused(self):
        with self.assertRaises(ValueError):
            rollup([Evidence("a", "x", 0.5)], bands=(1.2, 0.5))


class Defects(unittest.TestCase):
    def test_b1_D19_one_source_repeating_a_value_is_one_source(self):
        # Ten copies of one reading are not ten sources: noisy-OR would call them confident.
        repeated = [Evidence("a", "x", 0.4)] * 10
        single = rollup([Evidence("a", "x", 0.4)])
        got = rollup(repeated)
        self.assertEqual(got.score, single.score)
        self.assertEqual(got.band, WEAK)
        self.assertIn("1 source(s)", got.reason)

    def test_b1_D19_the_heaviest_weight_of_a_repeating_source_is_the_one_kept(self):
        got = rollup([Evidence("a", "x", 0.2), Evidence("a", "x", 0.6), Evidence("a", "x", 0.3)])
        self.assertAlmostEqual(got.score, 0.6)

    def test_b1_D19_a_second_source_still_corroborates(self):
        got = rollup([Evidence("a", "x", 0.5), Evidence("a", "x", 0.5), Evidence("b", "x", 0.5)])
        self.assertAlmostEqual(got.score, 0.75)
        self.assertIn("2 source(s)", got.reason)

    def test_guard_a_source_naming_two_values_counts_once_for_each(self):
        got = rollup([Evidence("a", "x", 0.9), Evidence("a", "y", 0.9)])
        self.assertTrue(got.disputed)

    def test_a_weight_that_is_not_a_finite_number_is_refused(self):
        for weight in (float("nan"), float("inf"), True, "0.5", None):
            with self.subTest(weight=weight):
                with self.assertRaises(NonFinite):
                    rollup([Evidence("a", "x", weight)])

    def test_a_nan_contest_threshold_is_refused_rather_than_never_contesting(self):
        evidence = [Evidence("a", "x", 1.0), Evidence("b", "y", 1.0)]
        with self.assertRaises(NonFinite):
            rollup(evidence, contest_above=float("nan"))

    def test_nan_bands_are_refused(self):
        with self.assertRaises(NonFinite):
            rollup([Evidence("a", "x", 0.5)], bands=(float("nan"), 0.5))

    def test_a_lone_string_of_declared_keys_is_not_a_set_of_characters(self):
        with self.assertRaises(LoneString):
            rollup([Evidence("a", "x", 1.0)], declared_keys="k-1", subject_key="k")

    def test_a_declared_key_is_matched_by_value_and_type(self):
        evidence = [Evidence("a", "x", 1.0)]
        self.assertFalse(rollup(evidence, declared_keys=(1,), subject_key=True).needs_review)
        self.assertTrue(rollup(evidence, declared_keys=(1,), subject_key=1).needs_review)

    def test_values_one_and_one_point_zero_and_true_are_three_values(self):
        got = rollup([Evidence("a", 1, 1.0), Evidence("b", 1.0, 1.0), Evidence("c", True, 1.0)])
        self.assertEqual(len(got.contested_by), 2)

    def test_unhashable_values_group_by_content(self):
        got = rollup([Evidence("a", ["x"], 0.6), Evidence("b", ["x"], 0.6)])
        self.assertEqual(got.value, ["x"])
        self.assertAlmostEqual(got.score, 0.84)

    def test_a_malformed_item_is_input_error_not_an_attribute_error(self):
        for item in (None, "abc", ("a", "x"), 5):
            with self.subTest(item=item):
                with self.assertRaises(InputError):
                    rollup([item])


class ZeroWeight(unittest.TestCase):
    def test_a_zero_weight_is_accepted_and_is_inconclusive(self):
        got = rollup([Evidence("a", "x", 0.0)])
        self.assertEqual(got.score, 0.0)
        self.assertEqual(got.band, WEAK)
        self.assertEqual(got.verdict, INCONCLUSIVE)

    def test_a_zero_weight_adds_nothing_to_agreement(self):
        got = rollup([Evidence("a", "x", 0.6), Evidence("b", "x", 0.0)])
        self.assertAlmostEqual(got.score, 0.6)

    def test_a_zero_weight_dissenter_does_not_contest(self):
        self.assertFalse(rollup([Evidence("a", "x", 1.0), Evidence("b", "y", 0.0)]).disputed)


class Verdicts(unittest.TestCase):
    def test_only_a_confident_uncontested_undeclared_result_passes(self):
        self.assertEqual(rollup([Evidence("a", "x", 1.0)]).verdict, PASS)

    def test_every_other_result_is_inconclusive(self):
        cases = {
            "probable": rollup([Evidence("a", "x", 0.6)]),
            "weak": rollup([Evidence("a", "x", 0.2)]),
            "none": rollup([]),
            "contested": rollup([Evidence("a", "x", 1.0), Evidence("b", "y", 1.0)]),
            "declared": rollup([Evidence("a", "x", 1.0)], declared_keys=("k",), subject_key="k"),
        }
        for name, got in cases.items():
            with self.subTest(name):
                self.assertEqual(got.verdict, INCONCLUSIVE)


if __name__ == "__main__":
    unittest.main()
