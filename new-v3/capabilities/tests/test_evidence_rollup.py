import unittest

from evidence_rollup import (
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
        for weight in (0.0, 1.5, -0.2):
            with self.subTest(weight=weight):
                with self.assertRaises(ValueError):
                    rollup([Evidence("a", "x", weight)])

    def test_inverted_bands_are_refused(self):
        with self.assertRaises(ValueError):
            rollup([Evidence("a", "x", 0.5)], bands=(0.4, 0.8))

    def test_bands_above_one_are_refused(self):
        with self.assertRaises(ValueError):
            rollup([Evidence("a", "x", 0.5)], bands=(1.2, 0.5))


if __name__ == "__main__":
    unittest.main()
