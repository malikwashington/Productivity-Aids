import unittest

from may_have_landed import (
    LANDED,
    MAY_HAVE_LANDED,
    NOT_LANDED,
    Plan,
    PlanNotPersisted,
    classify,
    reconciliation_queue,
)

PLAN = Plan("effect-1", "invoice-77", persisted=True)


class OnlyAProvenPreEffectFailureIsNotLanded(unittest.TestCase):
    def test_a_failure_proven_to_precede_the_effect_did_not_land(self):
        outcome = classify(
            PLAN, error=ValueError("rejected by validation"), proven_pre_effect=True
        )
        self.assertEqual(outcome.state, NOT_LANDED)
        self.assertTrue(outcome.safe_to_retry)
        self.assertFalse(outcome.needs_reconciliation)

    def test_a_timeout_may_have_landed(self):
        # The defining property: retrying this as though nothing happened is how
        # one payment becomes two.
        outcome = classify(PLAN, error=TimeoutError("no response"))
        self.assertEqual(outcome.state, MAY_HAVE_LANDED)
        self.assertFalse(outcome.safe_to_retry)
        self.assertTrue(outcome.needs_reconciliation)

    def test_the_reason_names_the_error_type_and_message(self):
        outcome = classify(PLAN, error=TimeoutError("no response"))
        self.assertIn("TimeoutError", outcome.reason)
        self.assertIn("no response", outcome.reason)

    def test_the_caller_declares_which_errors_precede_the_effect(self):
        # Inferring it from the exception type here would reintroduce the guess.
        same_error = ConnectionError("reset")
        self.assertEqual(
            classify(PLAN, error=same_error, proven_pre_effect=True).state, NOT_LANDED
        )
        self.assertEqual(classify(PLAN, error=same_error).state, MAY_HAVE_LANDED)


class SuccessNeedsAnAcknowledgement(unittest.TestCase):
    def test_an_acknowledged_success_landed(self):
        outcome = classify(PLAN, acknowledged=True)
        self.assertEqual(outcome.state, LANDED)
        self.assertFalse(outcome.needs_reconciliation)

    def test_an_unacknowledged_success_may_have_landed(self):
        outcome = classify(PLAN)
        self.assertEqual(outcome.state, MAY_HAVE_LANDED)
        self.assertIn("not a confirmed one", outcome.reason)


class ThePlanComesFirst(unittest.TestCase):
    def test_an_unpersisted_plan_cannot_be_classified(self):
        # The process that would have written the record afterwards is the one
        # that dies in exactly the failures this exists for.
        with self.assertRaises(PlanNotPersisted) as caught:
            classify(Plan("effect-1", "invoice-77", persisted=False), error=TimeoutError())
        self.assertIn("the one that dies", str(caught.exception))

    def test_an_unidentified_effect_is_refused(self):
        with self.assertRaises(ValueError):
            classify(Plan("", "invoice-77", persisted=True))


class TheOutcomeCarriesItsSubject(unittest.TestCase):
    def test_the_effect_and_subject_travel_with_the_outcome(self):
        outcome = classify(PLAN, error=TimeoutError())
        self.assertEqual(outcome.effect_id, "effect-1")
        self.assertEqual(outcome.subject, "invoice-77")


class ReconciliationQueue(unittest.TestCase):
    def test_only_the_uncertain_outcomes_are_queued(self):
        outcomes = [
            classify(PLAN, acknowledged=True),
            classify(Plan("e-2", "s", True), error=ValueError(), proven_pre_effect=True),
            classify(Plan("e-3", "s", True), error=TimeoutError()),
        ]
        queued = reconciliation_queue(outcomes)
        self.assertEqual([o.effect_id for o in queued], ["e-3"])

    def test_an_empty_set_queues_nothing(self):
        self.assertEqual(reconciliation_queue([]), ())


if __name__ == "__main__":
    unittest.main()
