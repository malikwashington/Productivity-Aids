"""Tests for leased_claim.

The defining behaviour: a refusal whose cause is unknown resolves to BUSY, never DUPLICATE, because
BUSY costs one redelivery and DUPLICATE drops the event forever. And a lease must not reach the
redelivery window, or a killed worker blocks its own retry. A suite covering only the clean
duplicate case would pass against a capability gutted to `return DUPLICATE`.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import leased_claim as lc  # noqa: E402

OWNER = "attempt-1"
OTHER = "attempt-2"


class TestUnknownResolvesToBusy(unittest.TestCase):
    def test_refusal_without_the_prior_row_is_busy(self):
        """The defining behaviour: knowing nothing must cost a retry, never an event."""
        self.assertEqual(lc.classify_refusal(None, owner=OWNER), lc.BUSY)

    def test_unrecognised_state_is_busy(self):
        """A state this code does not know is not permission to drop the event."""
        prior = {"claim_state": "SOMETHING_NEW", "claim_owner": OTHER}
        self.assertEqual(lc.classify_refusal(prior, owner=OWNER), lc.BUSY)


class TestClassification(unittest.TestCase):
    def test_finished_work_is_a_duplicate(self):
        prior = {"claim_state": lc.DONE, "claim_owner": OTHER}
        self.assertEqual(lc.classify_refusal(prior, owner=OWNER), lc.DUPLICATE)

    def test_row_with_no_state_is_a_duplicate(self):
        """A pre-lease row was only ever written after the work completed."""
        self.assertEqual(lc.classify_refusal({"first_seen": 1}, owner=OWNER), lc.DUPLICATE)

    def test_our_own_in_progress_row_is_acquired(self):
        """An earlier attempt of this same write landed; its acknowledgement was lost."""
        prior = {"claim_state": lc.IN_PROGRESS, "claim_owner": OWNER}
        self.assertEqual(lc.classify_refusal(prior, owner=OWNER), lc.ACQUIRED)

    def test_another_owners_in_progress_row_is_busy(self):
        prior = {"claim_state": lc.IN_PROGRESS, "claim_owner": OTHER}
        self.assertEqual(lc.classify_refusal(prior, owner=OWNER), lc.BUSY)

    def test_in_progress_row_with_no_owner_is_busy(self):
        prior = {"claim_state": lc.IN_PROGRESS}
        self.assertEqual(lc.classify_refusal(prior, owner=OWNER), lc.BUSY)

    def test_field_names_are_configurable(self):
        prior = {"state": lc.IN_PROGRESS, "holder": OWNER}
        self.assertEqual(
            lc.classify_refusal(prior, owner=OWNER, state_key="state", owner_key="holder"),
            lc.ACQUIRED,
        )

    def test_empty_owner_is_rejected(self):
        """An empty owner would let one worker adopt another's in-progress claim."""
        prior = {"claim_state": lc.IN_PROGRESS, "claim_owner": ""}
        with self.assertRaises(ValueError):
            lc.classify_refusal(prior, owner="")


class TestLeaseLength(unittest.TestCase):
    def test_lease_must_be_shorter_than_the_redelivery_window(self):
        """The defining behaviour: otherwise a killed worker still holds its own claim on retry."""
        with self.assertRaises(ValueError) as caught:
            lc.lease_seconds(55, margin=5, redelivery_after=60)
        self.assertIn("never be done", str(caught.exception))

    def test_lease_inside_the_window_is_returned(self):
        self.assertEqual(lc.lease_seconds(50, margin=5, redelivery_after=60), 55)

    def test_remaining_time_is_rounded_up_before_the_margin(self):
        """Rounding down would declare a still-running worker dead."""
        self.assertEqual(lc.lease_seconds(10.2, margin=5), 16)

    def test_no_runtime_signal_falls_back_to_the_default(self):
        self.assertEqual(lc.lease_seconds(None, default=125), 125)

    def test_the_default_is_also_checked_against_the_window(self):
        with self.assertRaises(ValueError):
            lc.lease_seconds(None, default=125, redelivery_after=120)

    def test_zero_margin_is_allowed(self):
        self.assertEqual(lc.lease_seconds(30, margin=0), 30)

    def test_bad_arguments_raise(self):
        with self.assertRaises(ValueError):
            lc.lease_seconds(30, margin=-1)
        with self.assertRaises(ValueError):
            lc.lease_seconds(None, default=0)
        with self.assertRaises(ValueError):
            lc.lease_seconds(-1)


class TestOutcomeVocabulary(unittest.TestCase):
    def test_the_three_outcomes_are_distinct(self):
        self.assertEqual(len({lc.ACQUIRED, lc.DUPLICATE, lc.BUSY}), 3)


if __name__ == "__main__":
    unittest.main()
