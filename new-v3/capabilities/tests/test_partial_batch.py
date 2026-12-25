import unittest

from partial_batch import (
    BLOCKED_BY_BUDGET,
    BLOCKED_BY_DEPENDENCY,
    BLOCKED_BY_GUARD,
    BLOCKED_NOT_ATTEMPTED,
    PERFORMED,
    UNACCOUNTED,
    Block,
    reconcile,
    require_accounted,
)

PLANNED = ["a-1", "a-2", "a-3", "a-4"]


class EveryPlannedActionGetsARow(unittest.TestCase):
    def test_a_fully_performed_batch_has_a_row_per_action(self):
        ledger = reconcile(PLANNED, PLANNED, blocks={})
        self.assertEqual(ledger.planned, 4)
        self.assertEqual(ledger.performed, 4)
        self.assertTrue(ledger.complete)

    def test_a_blocked_action_carries_its_class_and_reason(self):
        ledger = reconcile(
            PLANNED,
            ["a-1", "a-2"],
            blocks={
                "a-3": Block(BLOCKED_BY_GUARD, "scope guard refused"),
                "a-4": Block(BLOCKED_BY_DEPENDENCY, "a-3 did not run"),
            },
        )
        self.assertEqual(ledger.of_class(BLOCKED_BY_GUARD)[0].reason, "scope guard refused")
        self.assertEqual(len(ledger.of_class(BLOCKED_BY_DEPENDENCY)), 1)
        self.assertTrue(ledger.complete)

    def test_the_four_absences_are_distinguishable(self):
        # The defining property: all four would otherwise leave the same empty
        # space in the record.
        ledger = reconcile(
            PLANNED,
            ["a-1"],
            blocks={
                "a-2": Block(BLOCKED_BY_GUARD, "refused"),
                "a-3": Block(BLOCKED_BY_BUDGET, "budget spent"),
                "a-4": Block(BLOCKED_NOT_ATTEMPTED, "run ended"),
            },
        )
        counts = ledger.by_class()
        self.assertEqual(counts[PERFORMED], 1)
        self.assertEqual(counts[BLOCKED_BY_GUARD], 1)
        self.assertEqual(counts[BLOCKED_BY_BUDGET], 1)
        self.assertEqual(counts[BLOCKED_NOT_ATTEMPTED], 1)

    def test_nothing_is_dropped_from_the_ledger(self):
        ledger = reconcile(PLANNED, [], blocks={})
        self.assertEqual(ledger.planned, 4)


class UnaccountedIsAlwaysADefect(unittest.TestCase):
    def test_an_unexplained_absence_is_recorded_rather_than_guessed(self):
        ledger = reconcile(PLANNED, ["a-1", "a-2", "a-3"], blocks={})
        self.assertEqual(len(ledger.unaccounted), 1)
        self.assertEqual(ledger.unaccounted[0].action, "a-4")
        self.assertIn("rather than guessed at", ledger.unaccounted[0].reason)

    def test_the_description_calls_it_out(self):
        ledger = reconcile(PLANNED, ["a-1"], blocks={})
        self.assertIn("always a defect", ledger.describe())

    def test_a_fully_explained_partial_batch_is_complete(self):
        ledger = reconcile(
            PLANNED,
            ["a-1", "a-2"],
            blocks={
                "a-3": Block(BLOCKED_BY_GUARD, "refused"),
                "a-4": Block(BLOCKED_BY_GUARD, "refused"),
            },
        )
        self.assertTrue(ledger.complete)
        self.assertEqual(ledger.unaccounted, ())


class OneClassDoesNotFailTheOthers(unittest.TestCase):
    def test_a_legitimately_blocked_class_does_not_fail_the_run(self):
        # Failing on that basis teaches operators to disable the guard.
        ledger = reconcile(
            PLANNED,
            ["a-1", "a-2", "a-3"],
            blocks={"a-4": Block(BLOCKED_BY_GUARD, "scope guard refused")},
        )
        require_accounted(ledger)
        self.assertEqual(ledger.performed, 3)

    def test_require_accounted_raises_only_on_unaccounted_rows(self):
        ledger = reconcile(PLANNED, ["a-1"], blocks={})
        with self.assertRaises(ValueError) as caught:
            require_accounted(ledger)
        self.assertIn("a-2", str(caught.exception))


class InputValidation(unittest.TestCase):
    def test_an_empty_plan_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            reconcile([], [], blocks={})
        self.assertIn("reconstructs an empty run", str(caught.exception))

    def test_a_repeated_planned_action_is_refused(self):
        with self.assertRaises(ValueError):
            reconcile(["a-1", "a-1"], [], blocks={})

    def test_an_action_performed_but_never_planned_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            reconcile(PLANNED, PLANNED + ["a-9"], blocks={})
        self.assertIn("a-9", str(caught.exception))

    def test_an_unknown_block_class_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            reconcile(PLANNED, ["a-1"], blocks={"a-2": Block("blocked_somehow", "r")})
        self.assertIn("blocked_somehow", str(caught.exception))

    def test_a_block_with_no_reason_is_refused(self):
        with self.assertRaises(ValueError):
            reconcile(PLANNED, ["a-1"], blocks={"a-2": Block(BLOCKED_BY_GUARD, "  ")})

    def test_an_action_both_performed_and_blocked_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            reconcile(PLANNED, ["a-1"], blocks={"a-1": Block(BLOCKED_BY_GUARD, "r")})
        self.assertIn("both performed and blocked", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
