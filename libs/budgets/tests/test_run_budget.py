import unittest

import _libpath  # noqa: F401
from ground_rules.verdict import UNREADABLE
from ground_rules.errors import EmptyInput, InputError, LoneString, NonFinite, Unsatisfied

from budgets.run_budget import (
    ALREADY_DONE,
    PERMISSIVE,
    PERMITTED,
    REFUSED_BUDGET,
    REFUSED_LATCHED,
    UnreadableLedger,
    charge,
    open_budget,
)


class ScopedToTheLogicalRun(unittest.TestCase):
    def test_prior_attempts_are_subtracted_by_identity(self):
        # The defining property: a retry that re-mints its own budget turns a
        # bounded operation into an unbounded one.
        state = open_budget("run-7", 3, prior=["e-1", "e-2"])
        self.assertEqual(state.spent, 2)
        self.assertEqual(state.remaining, 1)

    def test_repeating_an_effect_identity_is_not_a_second_effect(self):
        state = open_budget("run-7", 3, prior=["e-1"])
        state, decision = charge(state, "e-1")
        self.assertEqual(decision.outcome, ALREADY_DONE)
        self.assertEqual(state.spent, 1)
        self.assertFalse(decision.may_proceed)

    def test_a_new_effect_is_permitted_and_counted(self):
        state = open_budget("run-7", 3, prior=[])
        state, decision = charge(state, "e-1")
        self.assertEqual(decision.outcome, PERMITTED)
        self.assertEqual(state.spent, 1)

    def test_a_run_id_is_required(self):
        with self.assertRaises(ValueError) as caught:
            open_budget("", 3, prior=[])
        self.assertIn("resets the budget every time", str(caught.exception))


class AnUnreadableLedgerRefuses(unittest.TestCase):
    def test_prior_work_that_cannot_be_read_is_not_zero(self):
        with self.assertRaises(UnreadableLedger) as caught:
            open_budget("run-7", 3, prior=None)
        self.assertIn("rather than assuming no prior attempts", str(caught.exception))

    def test_an_empty_ledger_is_not_the_same_as_an_unreadable_one(self):
        state = open_budget("run-7", 3, prior=[])
        self.assertEqual(state.spent, 0)


class TheBreachLatches(unittest.TestCase):
    def test_the_first_refusal_latches(self):
        state = open_budget("run-7", 1, prior=[])
        state, _ = charge(state, "e-1")
        state, decision = charge(state, "e-2")
        self.assertEqual(decision.outcome, REFUSED_BUDGET)
        self.assertTrue(state.latched)
        self.assertIn("cannot reopen the budget", decision.reason)

    def test_a_latched_budget_refuses_everything_afterwards(self):
        state = open_budget("run-7", 1, prior=[])
        state, _ = charge(state, "e-1")
        state, _ = charge(state, "e-2")
        state, decision = charge(state, "e-3")
        self.assertEqual(decision.outcome, REFUSED_LATCHED)

    def test_a_latched_budget_refuses_even_an_already_done_effect(self):
        state = open_budget("run-7", 1, prior=[])
        state, _ = charge(state, "e-1")
        state, _ = charge(state, "e-2")
        state, decision = charge(state, "e-1")
        self.assertEqual(decision.outcome, REFUSED_LATCHED)

    def test_prior_work_beyond_the_limit_opens_latched(self):
        state = open_budget("run-7", 2, prior=["e-1", "e-2", "e-3"])
        self.assertTrue(state.latched)
        self.assertIn("3 effect(s) against a limit of 2", state.latch_reason)

    def test_the_latch_reason_names_the_refused_effect(self):
        state = open_budget("run-7", 1, prior=[])
        state, _ = charge(state, "e-1")
        state, _ = charge(state, "e-2")
        self.assertIn("e-2", state.latch_reason)


class Validation(unittest.TestCase):
    def test_a_limit_below_one_is_refused(self):
        with self.assertRaises(ValueError):
            open_budget("run-7", 0, prior=[])

    def test_an_unidentified_effect_is_refused(self):
        state = open_budget("run-7", 3, prior=[])
        with self.assertRaises(ValueError) as caught:
            charge(state, "")
        self.assertIn("counted once", str(caught.exception))


class NothingIsPersisted(unittest.TestCase):
    def test_charging_returns_a_new_state_rather_than_mutating(self):
        state = open_budget("run-7", 3, prior=[])
        advanced, _ = charge(state, "e-1")
        self.assertEqual(state.spent, 0)
        self.assertEqual(advanced.spent, 1)


class DefectsB3Item12(unittest.TestCase):
    """b3 12: a bare string as prior work was iterated as characters."""

    def test_b3_12_a_lone_string_prior_raises(self):
        with self.assertRaises(LoneString):
            open_budget("r", 5, prior="ab")

    def test_b3_12_a_lone_bytes_prior_raises(self):
        with self.assertRaises(LoneString):
            open_budget("r", 5, prior=b"ab")

    def test_b3_12_a_mapping_prior_raises(self):
        with self.assertRaises(InputError):
            open_budget("r", 5, prior={"e-1": 1})

    def test_b3_12_a_tuple_of_effect_ids_still_counts(self):
        self.assertEqual(open_budget("r", 5, prior=("e-1", "e-2")).spent, 2)


class RefusalsTheSpecKeeps(unittest.TestCase):
    """Spend opens a budget through these refusals, so they are pinned by type."""

    def test_an_empty_run_id_raises(self):
        with self.assertRaises(EmptyInput):
            open_budget("", 3, prior=[])

    def test_a_limit_of_zero_raises(self):
        with self.assertRaises(InputError):
            open_budget("r", 0, prior=[])

    def test_a_non_finite_or_boolean_limit_raises(self):
        for bad in (float("nan"), float("inf"), True, "3", None):
            with self.subTest(limit=bad):
                with self.assertRaises(NonFinite):
                    open_budget("r", bad, prior=[])

    def test_an_empty_effect_id_raises(self):
        state = open_budget("r", 3, prior=[])
        with self.assertRaises(EmptyInput):
            charge(state, "")

    def test_an_unreadable_ledger_is_an_unsatisfied_unreadable_not_bad_input(self):
        with self.assertRaises(Unsatisfied) as caught:
            open_budget("r", 3, prior=None)
        self.assertNotIsInstance(caught.exception, ValueError)
        self.assertEqual(caught.exception.verdict, UNREADABLE)

    def test_already_done_may_proceed_but_a_refusal_may_not(self):
        self.assertEqual(PERMISSIVE, {PERMITTED, ALREADY_DONE})
        self.assertNotIn(REFUSED_BUDGET, PERMISSIVE)
        self.assertNotIn(REFUSED_LATCHED, PERMISSIVE)


if __name__ == "__main__":
    unittest.main()
