"""Tests for submission_ledger.

The defining behaviour: a crash between sending and confirming leaves the key UNKNOWN, and an UNKNOWN
key is never offered for sending again. The crash-window test below fails against the obvious
implementation -- record the outcome after the response -- which is the one that creates duplicates
in exactly the circumstances the ledger was added to prevent.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import submission_ledger as sl  # noqa: E402

A = ("skill", "prod", "alpha")
B = ("skill", "prod", "beta")


class TestCrashWindow(unittest.TestCase):
    def test_a_crash_after_sending_leaves_an_unknown_entry(self):
        """The defining behaviour: begin() before the request is what makes the truth recordable."""
        ledger = sl.Ledger()
        ledger.begin(A)
        # ... request sent, process dies here, no confirm() ...
        self.assertEqual(ledger.state(A), sl.UNKNOWN)

    def test_an_unknown_key_is_not_offered_for_sending(self):
        """The duplicate this whole capability exists to prevent."""
        ledger = sl.Ledger()
        ledger.begin(A)
        self.assertEqual(ledger.to_submit([A, B]), [B])

    def test_sending_an_unknown_key_again_raises(self):
        ledger = sl.Ledger()
        ledger.begin(A)
        with self.assertRaises(sl.UnknownSubmission) as caught:
            ledger.begin(A)
        self.assertIn("reconciled", str(caught.exception))

    def test_unknown_entries_surface_for_reconciliation(self):
        ledger = sl.Ledger()
        ledger.begin(A)
        ledger.begin(B)
        ledger.confirm(B, "uuid-b")
        pending = ledger.pending()
        self.assertEqual([entry.key for entry in pending], [A])

    def test_confirming_without_beginning_raises(self):
        """Skipping begin() removes the crash-window protection entirely."""
        ledger = sl.Ledger()
        with self.assertRaises(ValueError) as caught:
            ledger.confirm(A, "uuid-a")
        self.assertIn("without being begun", str(caught.exception))


class TestConfirmed(unittest.TestCase):
    def test_a_confirmed_key_is_not_sent_again(self):
        ledger = sl.Ledger()
        ledger.begin(A)
        ledger.confirm(A, "uuid-a")
        self.assertEqual(ledger.to_submit([A, B]), [B])

    def test_beginning_a_confirmed_key_raises(self):
        ledger = sl.Ledger()
        ledger.begin(A)
        ledger.confirm(A, "uuid-a")
        with self.assertRaises(ValueError) as caught:
            ledger.begin(A)
        self.assertIn("duplicate", str(caught.exception))

    def test_the_remote_id_is_retrievable(self):
        ledger = sl.Ledger()
        ledger.begin(A)
        ledger.confirm(A, " uuid-a ")
        self.assertEqual(ledger.remote_id(A), "uuid-a")

    def test_an_unknown_key_has_no_remote_id(self):
        """The remote may hold an id; this job never learned it, and None says exactly that."""
        ledger = sl.Ledger()
        ledger.begin(A)
        self.assertIsNone(ledger.remote_id(A))

    def test_a_confirmation_with_no_id_is_refused(self):
        ledger = sl.Ledger()
        ledger.begin(A)
        for empty in ("", "   ", None):
            with self.assertRaises(ValueError):
                ledger.confirm(A, empty)

    def test_attempts_are_counted(self):
        ledger = sl.Ledger()
        ledger.begin(A)
        ledger.confirm(A, "uuid-a")
        self.assertEqual(ledger.entry(A).attempts, 1)


class TestFirstRun(unittest.TestCase):
    def test_an_empty_ledger_offers_everything(self):
        self.assertEqual(sl.Ledger().to_submit([A, B]), [A, B])

    def test_an_absent_key_reports_absent(self):
        self.assertEqual(sl.Ledger().state(A), sl.ABSENT)

    def test_order_is_preserved(self):
        self.assertEqual(sl.Ledger().to_submit([B, A]), [B, A])


class TestManualResolution(unittest.TestCase):
    def test_resolving_with_an_id_confirms(self):
        """Someone looked through the gated API and found the record."""
        ledger = sl.Ledger()
        ledger.begin(A)
        ledger.resolve(A, "uuid-found")
        self.assertEqual(ledger.state(A), sl.CONFIRMED)
        self.assertEqual(ledger.remote_id(A), "uuid-found")

    def test_resolving_with_none_returns_the_key_to_absent(self):
        """Someone looked and there is no record, so the next run may legitimately send it."""
        ledger = sl.Ledger()
        ledger.begin(A)
        ledger.resolve(A, None)
        self.assertEqual(ledger.state(A), sl.ABSENT)
        self.assertEqual(ledger.to_submit([A]), [A])

    def test_resolving_a_key_that_is_not_pending_raises(self):
        ledger = sl.Ledger()
        with self.assertRaises(ValueError):
            ledger.resolve(A, "uuid")


class TestSerialisation(unittest.TestCase):
    def test_a_round_trip_preserves_state(self):
        ledger = sl.Ledger()
        ledger.begin(A)
        ledger.confirm(A, "uuid-a")
        ledger.begin(B)

        restored = sl.Ledger.from_dict(ledger.as_dict())
        self.assertEqual(restored.state(A), sl.CONFIRMED)
        self.assertEqual(restored.remote_id(A), "uuid-a")
        self.assertEqual(restored.state(B), sl.UNKNOWN)

    def test_an_unknown_entry_survives_a_commit_and_still_blocks(self):
        """The crash window spans runs, so the block has to span serialisation."""
        ledger = sl.Ledger()
        ledger.begin(A)
        restored = sl.Ledger.from_dict(ledger.as_dict())
        self.assertEqual(restored.to_submit([A]), [])
        with self.assertRaises(sl.UnknownSubmission):
            restored.begin(A)

    def test_tuple_keys_survive_json_shaped_data(self):
        import json

        ledger = sl.Ledger()
        ledger.begin(A)
        ledger.confirm(A, "uuid-a")
        restored = sl.Ledger.from_dict(json.loads(json.dumps(ledger.as_dict())))
        self.assertEqual(restored.state(A), sl.CONFIRMED)

    def test_output_is_sorted_for_a_stable_diff(self):
        ledger = sl.Ledger()
        ledger.begin(B)
        ledger.begin(A)
        keys = [entry["key"] for entry in ledger.as_dict()["entries"]]
        self.assertEqual(keys, sorted(keys, key=repr))

    def test_an_unrecognised_state_is_refused(self):
        with self.assertRaises(ValueError):
            sl.Ledger.from_dict({"entries": [{"key": ["x"], "state": "done"}]})

    def test_an_empty_ledger_serialises(self):
        self.assertEqual(sl.Ledger().as_dict(), {"entries": []})


class TestStateVocabulary(unittest.TestCase):
    def test_the_three_states_are_distinct(self):
        self.assertEqual(len({sl.ABSENT, sl.UNKNOWN, sl.CONFIRMED}), 3)


if __name__ == "__main__":
    unittest.main()
