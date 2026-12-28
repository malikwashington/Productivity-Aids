import unittest

import _libpath  # noqa: F401
from ground_rules.verdict import FAIL, INCONCLUSIVE
from ground_rules.errors import InputError, NonFinite, Unsatisfied

from budgets.nested_budget import (
    NO_MARGIN,
    NotNested,
    Report,
    OVERRUN,
    PER_CHILD_BUDGET,
    UNBOUNDED,
    Budget,
    assert_nested,
    audit,
    worst_case,
)


def step(name, seconds, repeats=1):
    return Budget(name, seconds, repeats=repeats)


class RepeatsCountTowardsTheWorstCase(unittest.TestCase):
    def test_a_step_with_retries_is_its_budget_times_its_attempts(self):
        self.assertEqual(worst_case(step("s", 300, repeats=3)), 900)

    def test_an_enclosing_budget_set_against_one_attempt_overruns(self):
        job = Budget("job", 600, children=(step("s", 300, repeats=3),))
        report = audit(job)
        finding = report.of_kind(OVERRUN)[0]
        self.assertEqual(finding.level, "job")
        self.assertIn("900s", finding.detail)

    def test_a_budget_that_accounts_for_retries_is_clean(self):
        job = Budget("job", 1000, children=(step("s", 300, repeats=3),))
        self.assertTrue(audit(job).ok)

    def test_zero_repeats_is_refused(self):
        with self.assertRaises(ValueError):
            worst_case(step("s", 300, repeats=0))


class SequentialAndParallelChildren(unittest.TestCase):
    def test_sequential_children_sum(self):
        stage = Budget("stage", 1000, children=(step("a", 300), step("b", 400)))
        self.assertEqual(worst_case(stage), 1000)
        self.assertTrue(audit(stage).ok)

    def test_a_stage_shorter_than_its_sequential_children_overruns(self):
        stage = Budget("stage", 600, children=(step("a", 300), step("b", 400)))
        self.assertEqual(audit(stage).of_kind(OVERRUN)[0].required, 700)

    def test_parallel_children_take_the_maximum(self):
        stage = Budget(
            "stage", 500, children=(step("a", 300), step("b", 400)), parallel_children=True
        )
        self.assertTrue(audit(stage).ok)


class ThePerChildMisreading(unittest.TestCase):
    def test_a_budget_applied_to_each_child_is_named_as_such(self):
        # The defining property: nothing is misconfigured at any single level.
        stage = Budget(
            "stage",
            600,
            children=tuple(step("s%d" % n, 600) for n in range(10)),
            applies_per_child=True,
        )
        report = audit(stage)
        finding = report.of_kind(PER_CHILD_BUDGET)[0]
        self.assertIn("each of 10 children", finding.detail)
        self.assertEqual(finding.required, 6000)

    def test_the_same_shape_without_the_flag_is_judged_as_a_group_budget(self):
        stage = Budget("stage", 600, children=tuple(step("s%d" % n, 600) for n in range(10)))
        report = audit(stage)
        self.assertEqual(report.of_kind(PER_CHILD_BUDGET), ())
        self.assertTrue(report.of_kind(OVERRUN))


class UnboundedLevels(unittest.TestCase):
    def test_a_level_with_no_budget_is_reported_never_assumed(self):
        job = Budget("job", None, children=(step("s", 300),))
        finding = audit(job).of_kind(UNBOUNDED)[0]
        self.assertEqual(finding.level, "job")
        self.assertIsNone(finding.declared)
        self.assertEqual(finding.required, 300)

    def test_an_unbounded_leaf_is_reported(self):
        job = Budget("job", 600, children=(Budget("s", None),))
        self.assertEqual(len(audit(job).of_kind(UNBOUNDED)), 1)

    def test_an_unbounded_level_contributes_what_its_children_demand(self):
        job = Budget("job", None, children=(step("a", 300), step("b", 200)))
        self.assertEqual(worst_case(job), 500)


class Margin(unittest.TestCase):
    def test_an_exactly_equal_pair_is_a_no_margin_finding_even_with_no_margin_required(self):
        # b2 D13: an equal pair has no slack at all, so it was the one case the default never showed.
        job = Budget("job", 300, children=(step("s", 300),))
        report = audit(job)
        self.assertFalse(report.ok)
        self.assertEqual([f.kind for f in report.findings], [NO_MARGIN])

    def test_an_exactly_equal_pair_is_reported_once_a_margin_is_required(self):
        # The default is zero so an exactly-equal pair stays visible rather than
        # being quietly accepted by a built-in slack.
        job = Budget("job", 300, children=(step("s", 300),))
        finding = audit(job, margin_seconds=30).of_kind(NO_MARGIN)[0]
        self.assertIn("inside the required margin", finding.detail)

    def test_a_negative_margin_is_refused(self):
        with self.assertRaises(ValueError):
            audit(Budget("job", 300), margin_seconds=-1)


class DeepNesting(unittest.TestCase):
    def test_every_level_is_walked(self):
        tree = Budget(
            "job",
            1000,
            children=(
                Budget("stage", 100, children=(step("step", 300),)),
                step("other", 100),
            ),
        )
        report = audit(tree)
        self.assertEqual([f.level for f in report.of_kind(OVERRUN)], ["stage"])

    def test_a_leaf_only_budget_is_clean(self):
        self.assertTrue(audit(step("s", 300)).ok)


class AssertNested(unittest.TestCase):
    def test_raises_with_the_worst_case_in_the_message(self):
        job = Budget("job", 600, children=(step("s", 300, repeats=3),))
        with self.assertRaises(NotNested) as caught:  # an Unsatisfied: exit 1, not bad input
            assert_nested(job)
        message = str(caught.exception)
        self.assertIn("worst case", message)
        self.assertIn("job", message)

    def test_a_sound_nest_does_not_raise(self):
        assert_nested(Budget("job", 1000, children=(step("s", 300, repeats=3),)))


class DefectsB2D13(unittest.TestCase):
    """b2 D13: an exactly-equal pair passed, and NaN or negative seconds were not refused."""

    def test_b2_D13_equal_pair_is_its_own_no_margin_finding(self):
        job = Budget("job", 300, children=(step("s", 300),))
        report = audit(job, margin_seconds=0.0)
        self.assertEqual([(f.kind, f.level) for f in report.findings], [(NO_MARGIN, "job")])
        self.assertEqual(report.verdict, FAIL)

    def test_b2_D13_equal_pair_stays_a_finding_when_children_are_sequential(self):
        job = Budget("job", 300, children=(step("a", 100), step("b", 200)))
        self.assertEqual([f.kind for f in audit(job).findings], [NO_MARGIN])

    def test_b2_D13_one_second_of_slack_is_clean(self):
        job = Budget("job", 301, children=(step("a", 100), step("b", 200)))
        self.assertTrue(audit(job).ok)

    def test_b2_D13_slack_equal_to_the_margin_is_accepted(self):
        job = Budget("job", 330, children=(step("s", 300),))
        self.assertTrue(audit(job, margin_seconds=30).ok)

    def test_b2_D13_nan_seconds_raise(self):
        with self.assertRaises(NonFinite):
            audit(Budget("job", float("nan"), children=(step("s", 300),)))

    def test_b2_D13_infinite_seconds_raise(self):
        with self.assertRaises(NonFinite):
            worst_case(Budget("job", float("inf")))

    def test_b2_D13_negative_seconds_raise(self):
        with self.assertRaises(InputError):
            audit(Budget("job", 300, children=(step("s", -5),)))

    def test_b2_D13_nan_margin_raises(self):
        with self.assertRaises(NonFinite):
            audit(Budget("job", 300), margin_seconds=float("nan"))

    def test_a_failing_nest_is_unsatisfied_not_bad_input(self):
        job = Budget("job", 300, children=(step("s", 300),))
        with self.assertRaises(Unsatisfied) as caught:
            assert_nested(job)
        self.assertNotIsInstance(caught.exception, ValueError)
        self.assertEqual(caught.exception.result.findings[0].kind, NO_MARGIN)

    def test_an_audit_that_walked_nothing_is_not_a_pass(self):
        self.assertEqual(Report(()).verdict, INCONCLUSIVE)


if __name__ == "__main__":
    unittest.main()
