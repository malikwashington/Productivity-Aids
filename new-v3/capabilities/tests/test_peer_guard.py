import unittest

from peer_guard import PROCEED, REFUSE, SKIP, assess, asymmetric_waits

PEER = "reconciler"


class UnreadableAnswersRefuse(unittest.TestCase):
    def test_an_unreadable_answer_refuses_rather_than_reading_as_empty(self):
        # The defining property: the guard is most likely to fail when the system
        # is unhealthy, which is when a collision matters most.
        decision = assess(None, peer=PEER)
        self.assertEqual(decision.action, REFUSE)
        self.assertFalse(decision.may_start)
        self.assertIn("opposite conclusions", decision.reason)

    def test_an_explicitly_unreadable_flag_refuses(self):
        self.assertEqual(assess([], peer=PEER, readable=False).action, REFUSE)

    def test_an_ambiguous_answer_refuses(self):
        decision = assess(["run-1"], peer=PEER, ambiguous=True)
        self.assertEqual(decision.action, REFUSE)
        self.assertIn("disagrees with itself", decision.reason)

    def test_an_empty_readable_answer_proceeds(self):
        decision = assess([], peer=PEER)
        self.assertEqual(decision.action, PROCEED)
        self.assertTrue(decision.may_start)
        self.assertIn("read successfully", decision.reason)


class ActivePeersCauseASkip(unittest.TestCase):
    def test_an_active_peer_skips(self):
        decision = assess(["run-1"], peer=PEER)
        self.assertEqual(decision.action, SKIP)
        self.assertEqual(decision.active, 1)

    def test_the_wait_allowance_is_reported_while_it_remains(self):
        decision = assess(["run-1"], peer=PEER, wait_seconds=900, waited_seconds=300)
        self.assertIn("600s of the 900s wait allowance remains", decision.reason)

    def test_an_exhausted_allowance_skips_rather_than_waiting_further(self):
        decision = assess(["run-1"], peer=PEER, wait_seconds=900, waited_seconds=900)
        self.assertEqual(decision.action, SKIP)
        self.assertIn("deadlocks", decision.reason)

    def test_the_active_run_names_appear_in_the_reason(self):
        decision = assess(["run-1", "run-2"], peer=PEER, wait_seconds=0, waited_seconds=0)
        self.assertIn("run-1", decision.reason)


class Validation(unittest.TestCase):
    def test_an_unnamed_peer_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            assess([], peer="")
        self.assertIn("guards nothing", str(caught.exception))

    def test_negative_wait_durations_are_refused(self):
        with self.assertRaises(ValueError):
            assess([], peer=PEER, wait_seconds=-1)


class TheWaitIsAsymmetric(unittest.TestCase):
    def test_one_side_waits_and_the_other_does_not(self):
        waits = asymmetric_waits(waiting_side="a", eager_side="b", seconds=900)
        self.assertEqual(waits, {"a": 900.0, "b": 0.0})

    def test_the_two_sides_must_differ(self):
        # If both sides derive their own setting they end up with the same one,
        # and the deadlock or the collision comes back.
        with self.assertRaises(ValueError):
            asymmetric_waits(waiting_side="a", eager_side="a")

    def test_the_waiting_allowance_must_be_positive(self):
        with self.assertRaises(ValueError):
            asymmetric_waits(waiting_side="a", eager_side="b", seconds=0)


class NothingIsPolled(unittest.TestCase):
    def test_the_decision_is_derived_from_a_supplied_observation(self):
        # No sleeping, no querying: assess folds what the caller already saw.
        self.assertEqual(assess(["run-1"], peer=PEER), assess(["run-1"], peer=PEER))


if __name__ == "__main__":
    unittest.main()
