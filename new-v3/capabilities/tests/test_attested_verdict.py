import unittest

from attested_verdict import (
    EMPTY,
    FAIL,
    INCOMPLETE,
    INCONSISTENT,
    PASS,
    attest,
    require_pass,
)


class AnEmptyPopulationIsNotAPass(unittest.TestCase):
    def test_nothing_judged_is_its_own_status(self):
        # The defining property: nothing failed because nothing ran, and that
        # must not share a word with a real pass.
        verdict = attest(eligible=0, judged=0, unjudgeable=0, failed=0)
        self.assertEqual(verdict.status, EMPTY)
        self.assertIn("nothing ran", verdict.detail)

    def test_a_floor_can_demand_more_than_one(self):
        self.assertEqual(
            attest(eligible=3, judged=3, unjudgeable=0, failed=0, floor=10).status, EMPTY
        )

    def test_coverage_over_an_empty_population_is_none_not_one(self):
        self.assertIsNone(attest(eligible=0, judged=0, unjudgeable=0, failed=0).coverage)


class UnjudgeableIsItsOwnThing(unittest.TestCase):
    def test_passing_items_plus_unjudgeable_ones_is_incomplete_not_a_pass(self):
        verdict = attest(eligible=400, judged=4, unjudgeable=396, failed=0)
        self.assertEqual(verdict.status, INCOMPLETE)
        self.assertIn("396 of 400", verdict.detail)

    def test_coverage_uses_the_eligible_population_as_denominator(self):
        verdict = attest(eligible=400, judged=4, unjudgeable=396, failed=0)
        self.assertAlmostEqual(verdict.coverage, 0.01)

    def test_a_failure_outranks_incompleteness(self):
        verdict = attest(eligible=10, judged=5, unjudgeable=5, failed=1)
        self.assertEqual(verdict.status, FAIL)


class CountsMustReconcile(unittest.TestCase):
    def test_items_lost_between_discovery_and_judgement_are_inconsistent(self):
        verdict = attest(eligible=10, judged=4, unjudgeable=3, failed=0)
        self.assertEqual(verdict.status, INCONSISTENT)
        self.assertIn("lost between discovery and judgement", verdict.detail)

    def test_more_failures_than_judged_items_is_inconsistent(self):
        verdict = attest(eligible=5, judged=2, unjudgeable=3, failed=3)
        self.assertEqual(verdict.status, INCONSISTENT)
        self.assertIn("only 2 were judged", verdict.detail)

    def test_inconsistency_is_detected_before_the_floor(self):
        verdict = attest(eligible=10, judged=0, unjudgeable=0, failed=0)
        self.assertEqual(verdict.status, INCONSISTENT)


class FullPass(unittest.TestCase):
    def test_every_eligible_item_judged_and_passing(self):
        verdict = attest(eligible=12, judged=12, unjudgeable=0, failed=0)
        self.assertEqual(verdict.status, PASS)
        self.assertTrue(verdict.ok)
        self.assertEqual(verdict.coverage, 1.0)

    def test_a_real_failure_fails(self):
        verdict = attest(eligible=12, judged=12, unjudgeable=0, failed=2)
        self.assertEqual(verdict.status, FAIL)
        self.assertIn("2 of 12", verdict.detail)


class CountsAreRequiredAndChecked(unittest.TestCase):
    def test_a_negative_count_raises(self):
        with self.assertRaises(ValueError):
            attest(eligible=1, judged=-1, unjudgeable=2, failed=0)

    def test_a_boolean_is_not_an_integer_count(self):
        with self.assertRaises(ValueError):
            attest(eligible=True, judged=1, unjudgeable=0, failed=0)

    def test_a_float_count_raises(self):
        with self.assertRaises(ValueError):
            attest(eligible=1.0, judged=1, unjudgeable=0, failed=0)


class TheVerdictCannotDisagreeWithItsCounts(unittest.TestCase):
    def test_no_verdict_word_is_accepted_from_the_caller(self):
        # attest takes only counts, so there is no way to assert a pass that the
        # population does not support.
        with self.assertRaises(TypeError):
            attest(status=PASS, eligible=0, judged=0, unjudgeable=0, failed=0)


class Describe(unittest.TestCase):
    def test_the_line_carries_every_count(self):
        line = attest(eligible=10, judged=8, unjudgeable=2, failed=1).describe()
        for fragment in ("fail", "8 judged", "10 eligible", "2 unjudgeable", "1 failed"):
            self.assertIn(fragment, line)


class RequirePass(unittest.TestCase):
    def test_raises_on_anything_but_a_full_pass(self):
        for verdict in (
            attest(eligible=0, judged=0, unjudgeable=0, failed=0),
            attest(eligible=2, judged=1, unjudgeable=1, failed=0),
            attest(eligible=2, judged=2, unjudgeable=0, failed=1),
        ):
            with self.subTest(status=verdict.status):
                with self.assertRaises(ValueError):
                    require_pass(verdict)

    def test_a_full_pass_does_not_raise(self):
        require_pass(attest(eligible=3, judged=3, unjudgeable=0, failed=0))


if __name__ == "__main__":
    unittest.main()
