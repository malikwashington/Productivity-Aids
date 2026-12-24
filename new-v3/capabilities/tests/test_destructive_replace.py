import unittest

from destructive_replace import (
    SCOPE_NOT_EQUAL,
    UNPLANNED_UNIT,
    UNREPORTED_UNIT,
    WEIGHT_MISMATCH,
    WRITE_MISMATCH,
    gate,
    plan_of,
    reported_of,
    require_replaceable,
)

UNITS = ("p-1", "p-2", "p-3")
SCOPE = ("region-a", "region-b")


def plan(units=UNITS, weight=300, scope=SCOPE):
    return plan_of(units, weight, scope)


def reported(units=UNITS, weight=300, written=300):
    return reported_of(units, weight, written)


class AllFourBarriers(unittest.TestCase):
    def test_a_sound_plan_clears_every_barrier(self):
        verdict = gate(plan(), reported(), live_scope=SCOPE)
        self.assertTrue(verdict.may_replace)
        self.assertIn("all four barriers cleared", verdict.describe())

    def test_an_unreported_unit_blocks(self):
        # It neither succeeded nor failed; a results-only check sees a clean set.
        verdict = gate(plan(), reported(units=("p-1", "p-2")), live_scope=SCOPE)
        defect = verdict.of_kind(UNREPORTED_UNIT)[0]
        self.assertIn("p-3", defect.detail)
        self.assertIn("results-only check sees a clean set", defect.detail)

    def test_a_reported_unit_that_was_not_planned_blocks(self):
        verdict = gate(plan(), reported(units=UNITS + ("p-9",)), live_scope=SCOPE)
        self.assertIn("p-9", verdict.of_kind(UNPLANNED_UNIT)[0].detail)

    def test_a_weight_shortfall_blocks(self):
        # Every unit reported success and together they cover less ground.
        verdict = gate(plan(), reported(weight=250, written=250), live_scope=SCOPE)
        defect = verdict.of_kind(WEIGHT_MISMATCH)[0]
        self.assertIn("weighs 300", defect.detail)
        self.assertIn("covering less ground", defect.detail)

    def test_a_write_that_does_not_match_the_report_blocks(self):
        verdict = gate(plan(), reported(written=280), live_scope=SCOPE)
        defect = verdict.of_kind(WRITE_MISMATCH)[0]
        self.assertIn("the write is what happened", defect.detail)


class ScopeEqualityNotSubset(unittest.TestCase):
    def test_a_plan_narrower_than_the_live_scope_blocks(self):
        # The defining property: the replace would remove live data the plan
        # never intended to touch.
        verdict = gate(
            plan(scope=("region-a",)), reported(), live_scope=SCOPE
        )
        defect = verdict.of_kind(SCOPE_NOT_EQUAL)[0]
        self.assertIn("region-b", defect.detail)
        self.assertIn("would remove them", defect.detail)

    def test_a_plan_wider_than_the_live_scope_also_blocks(self):
        verdict = gate(
            plan(scope=SCOPE + ("region-c",)), reported(), live_scope=SCOPE
        )
        self.assertIn("not present live", verdict.of_kind(SCOPE_NOT_EQUAL)[0].detail)
        self.assertIn("both directions", verdict.of_kind(SCOPE_NOT_EQUAL)[0].detail)

    def test_scope_order_does_not_matter(self):
        verdict = gate(plan(scope=("region-b", "region-a")), reported(), live_scope=SCOPE)
        self.assertTrue(verdict.may_replace)


class EmptyPlans(unittest.TestCase):
    def test_a_plan_with_no_units_blocks(self):
        verdict = gate(plan_of((), 1, SCOPE), reported(units=()), live_scope=SCOPE)
        self.assertFalse(verdict.may_replace)
        self.assertIn("supplies no new one", verdict.barriers[0].detail)

    def test_a_non_positive_plan_weight_is_refused(self):
        with self.assertRaises(ValueError):
            gate(plan_of(UNITS, 0, SCOPE), reported(), live_scope=SCOPE)

    def test_negative_reported_quantities_are_refused(self):
        with self.assertRaises(ValueError):
            gate(plan(), reported_of(UNITS, -1, 0), live_scope=SCOPE)


class SeveralBarriersAtOnce(unittest.TestCase):
    def test_each_barrier_is_reported_independently(self):
        verdict = gate(
            plan(scope=("region-a",)),
            reported(units=("p-1",), weight=100, written=90),
            live_scope=SCOPE,
        )
        kinds = {b.kind for b in verdict.barriers}
        self.assertEqual(
            kinds, {UNREPORTED_UNIT, WEIGHT_MISMATCH, SCOPE_NOT_EQUAL, WRITE_MISMATCH}
        )


class ThePureGate(unittest.TestCase):
    def test_the_gate_reads_nothing_and_is_deterministic(self):
        # A gate that reads the world can fail to read it, and its failure mode is
        # a destructive operation.
        first = gate(plan(), reported(), live_scope=SCOPE)
        second = gate(plan(), reported(), live_scope=SCOPE)
        self.assertEqual(first, second)


class RequireReplaceable(unittest.TestCase):
    def test_raises_listing_the_barriers(self):
        with self.assertRaises(ValueError) as caught:
            require_replaceable(plan(), reported(units=("p-1",)), live_scope=SCOPE)
        self.assertIn("barrier(s) not cleared", str(caught.exception))

    def test_a_cleared_gate_does_not_raise(self):
        self.assertTrue(require_replaceable(plan(), reported(), live_scope=SCOPE).may_replace)


if __name__ == "__main__":
    unittest.main()
