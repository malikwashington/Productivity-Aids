import unittest

from subject_claim import (
    GRANTED,
    HELD_BY_OTHER,
    RENEWED,
    Lease,
    NotTheHolder,
    acquire,
    next_stamp,
    release,
    wait_plan,
)

NOW = 1000.0
TTL = 60.0


class OneLeasePerSubject(unittest.TestCase):
    def test_an_unheld_subject_is_granted(self):
        leases, claim = acquire({}, "subject-a", "worker-1", now=NOW, ttl=TTL)
        self.assertEqual(claim.outcome, GRANTED)
        self.assertTrue(claim.granted)
        self.assertEqual(leases["subject-a"].holder, "worker-1")

    def test_a_held_subject_is_refused_to_another_holder(self):
        leases, _ = acquire({}, "subject-a", "worker-1", now=NOW, ttl=TTL)
        _, claim = acquire(leases, "subject-a", "worker-2", now=NOW + 10, ttl=TTL)
        self.assertEqual(claim.outcome, HELD_BY_OTHER)
        self.assertEqual(claim.holder, "worker-1")
        self.assertFalse(claim.granted)

    def test_a_different_subject_is_independent(self):
        # Store-grain locking turns independent work into a queue.
        leases, _ = acquire({}, "subject-a", "worker-1", now=NOW, ttl=TTL)
        _, claim = acquire(leases, "subject-b", "worker-2", now=NOW, ttl=TTL)
        self.assertTrue(claim.granted)

    def test_the_refusal_reports_the_remaining_time(self):
        leases, _ = acquire({}, "subject-a", "worker-1", now=NOW, ttl=TTL)
        _, claim = acquire(leases, "subject-a", "worker-2", now=NOW + 10, ttl=TTL)
        self.assertIn("another 50s", claim.reason)


class LeasesExpire(unittest.TestCase):
    def test_an_expired_lease_is_granted_to_a_new_holder(self):
        leases, _ = acquire({}, "subject-a", "worker-1", now=NOW, ttl=TTL)
        leases, claim = acquire(leases, "subject-a", "worker-2", now=NOW + 120, ttl=TTL)
        self.assertEqual(claim.outcome, GRANTED)
        self.assertIn("expired", claim.reason)
        self.assertEqual(leases["subject-a"].holder, "worker-2")

    def test_the_existing_holder_renews_rather_than_reacquiring(self):
        leases, _ = acquire({}, "subject-a", "worker-1", now=NOW, ttl=TTL)
        _, claim = acquire(leases, "subject-a", "worker-1", now=NOW + 10, ttl=TTL)
        self.assertEqual(claim.outcome, RENEWED)
        self.assertEqual(claim.expires_at, NOW + 70)

    def test_a_non_expiring_lease_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            acquire({}, "subject-a", "worker-1", now=NOW, ttl=0)
        self.assertIn("until a person intervenes", str(caught.exception))

    def test_an_unnamed_subject_or_holder_is_refused(self):
        with self.assertRaises(ValueError):
            acquire({}, "", "worker-1", now=NOW, ttl=TTL)
        with self.assertRaises(ValueError):
            acquire({}, "subject-a", "", now=NOW, ttl=TTL)


class ReleaseIsHolderConditional(unittest.TestCase):
    def test_the_holder_may_release(self):
        leases, _ = acquire({}, "subject-a", "worker-1", now=NOW, ttl=TTL)
        self.assertEqual(release(leases, "subject-a", "worker-1"), {})

    def test_a_previous_holder_cannot_release_the_takeover_lease(self):
        # The defining property: otherwise two processes each believe they hold
        # the subject.
        leases, _ = acquire({}, "subject-a", "worker-1", now=NOW, ttl=TTL)
        leases, _ = acquire(leases, "subject-a", "worker-2", now=NOW + 120, ttl=TTL)
        with self.assertRaises(NotTheHolder) as caught:
            release(leases, "subject-a", "worker-1")
        self.assertIn("two processes believing they hold it", str(caught.exception))

    def test_releasing_an_unheld_subject_raises(self):
        with self.assertRaises(NotTheHolder):
            release({}, "subject-a", "worker-1")

    def test_release_returns_a_new_table_rather_than_mutating(self):
        leases, _ = acquire({}, "subject-a", "worker-1", now=NOW, ttl=TTL)
        release(leases, "subject-a", "worker-1")
        self.assertIn("subject-a", leases)


class MonotonicStamps(unittest.TestCase):
    def test_a_first_stamp_comes_from_the_clock(self):
        self.assertEqual(next_stamp(None, now=1234.9), 1234)

    def test_a_stamp_is_forced_past_the_recorded_maximum(self):
        # A stamp taken outside the claim can be taken by two processes at once.
        self.assertEqual(next_stamp(5000, now=1234.0), 5001)

    def test_a_later_clock_wins_over_the_recorded_maximum(self):
        self.assertEqual(next_stamp(100, now=1234.0), 1234)

    def test_consecutive_stamps_at_the_same_instant_still_increase(self):
        first = next_stamp(None, now=1000.0)
        second = next_stamp(first, now=1000.0)
        third = next_stamp(second, now=1000.0)
        self.assertEqual([first, second, third], [1000, 1001, 1002])


class TheRetryKeepsAReserve(unittest.TestCase):
    def test_a_budget_above_the_reserve_allows_some_polls(self):
        self.assertEqual(wait_plan(budget=100, reserve=40, poll=10), 6)

    def test_a_budget_at_or_below_the_reserve_allows_none(self):
        # Spending the whole budget waiting means acquiring the lease with
        # nothing left to do with it.
        self.assertEqual(wait_plan(budget=40, reserve=40, poll=10), 0)
        self.assertEqual(wait_plan(budget=10, reserve=40, poll=10), 0)

    def test_a_missing_reserve_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            wait_plan(budget=100, reserve=0, poll=10)
        self.assertIn("immediately gives up holding it", str(caught.exception))

    def test_a_non_positive_poll_interval_is_refused(self):
        with self.assertRaises(ValueError):
            wait_plan(budget=100, reserve=40, poll=0)


class ExistingTableShape(unittest.TestCase):
    def test_a_pre_built_lease_table_is_honoured(self):
        leases = {"subject-a": Lease("worker-9", NOW + 30)}
        _, claim = acquire(leases, "subject-a", "worker-1", now=NOW, ttl=TTL)
        self.assertEqual(claim.outcome, HELD_BY_OTHER)


if __name__ == "__main__":
    unittest.main()
