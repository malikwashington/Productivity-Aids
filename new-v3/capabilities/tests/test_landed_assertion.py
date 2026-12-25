"""Tests for landed_assertion.

The defining behaviours: identity is compared, not existence — "the branch exists" is satisfied by
someone else's branch — and an idempotent no-op is UNCHANGED rather than LANDED, so a notification does
not claim a publication that did not happen.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import landed_assertion as la  # noqa: E402

MINE = "abc123"
THEIRS = "def456"


class TestIdentityNotExistence(unittest.TestCase):
    def test_something_else_on_the_remote_is_diverged(self):
        """The defining behaviour: 'the branch exists' is satisfied by someone else's branch."""
        got = la.confirm(MINE, observed=THEIRS)
        self.assertEqual(got.outcome, la.DIVERGED)
        self.assertFalse(got.ok)

    def test_the_reason_names_both_causes(self):
        got = la.confirm(MINE, observed=THEIRS)
        self.assertIn("another run won", got.reason)
        self.assertIn("somewhere other than", got.reason)

    def test_nothing_on_the_remote_is_missing(self):
        got = la.confirm(MINE, observed=None)
        self.assertEqual(got.outcome, la.MISSING)
        self.assertFalse(got.ok)

    def test_a_match_lands(self):
        got = la.confirm(MINE, observed=MINE)
        self.assertEqual(got.outcome, la.LANDED)
        self.assertTrue(got.ok)
        self.assertTrue(got.published)

    def test_missing_and_diverged_are_distinct(self):
        self.assertNotEqual(la.MISSING, la.DIVERGED)


class TestIdempotentNoOp(unittest.TestCase):
    def test_already_correct_before_the_write_is_unchanged(self):
        """The defining behaviour: 'Everything up-to-date' is success and is not a publication."""
        got = la.confirm(MINE, observed=MINE, previous=MINE)
        self.assertEqual(got.outcome, la.UNCHANGED)
        self.assertTrue(got.ok)
        self.assertFalse(got.published)

    def test_a_real_change_is_published(self):
        got = la.confirm(MINE, observed=MINE, previous=THEIRS)
        self.assertEqual(got.outcome, la.LANDED)
        self.assertTrue(got.published)

    def test_without_previous_it_reports_landed(self):
        """Documented consequence: supply previous when the distinction matters."""
        self.assertTrue(la.confirm(MINE, observed=MINE).published)

    def test_ok_covers_both_good_outcomes(self):
        self.assertTrue(la.confirm(MINE, observed=MINE, previous=MINE).ok)
        self.assertTrue(la.confirm(MINE, observed=MINE, previous=THEIRS).ok)


class TestGuards(unittest.TestCase):
    def test_an_unset_expected_identity_is_refused(self):
        """Almost always an identity that was never captured from the write."""
        with self.assertRaises(ValueError) as caught:
            la.confirm(None, observed=MINE)
        self.assertIn("never captured", str(caught.exception))


class TestConfirmAll(unittest.TestCase):
    def test_it_iterates_the_expectations_not_the_remote(self):
        """A write that produced nothing must be MISSING, not simply absent from the report."""
        remote = {"refs/heads/a": MINE}
        got = la.confirm_all(
            {"refs/heads/a": MINE, "refs/heads/b": THEIRS},
            observe=lambda key: remote.get(key),
        )
        self.assertEqual([landing.outcome for landing in got], [la.LANDED, la.MISSING])

    def test_order_follows_the_expectations(self):
        remote = {}
        got = la.confirm_all({"z": "1", "a": "2"}, observe=lambda key: remote.get(key))
        self.assertEqual([landing.expected for landing in got], ["1", "2"])

    def test_previous_is_applied_per_key(self):
        remote = {"a": MINE, "b": MINE}
        got = la.confirm_all(
            {"a": MINE, "b": MINE},
            observe=lambda key: remote.get(key),
            previous={"a": MINE},
        )
        self.assertEqual([landing.outcome for landing in got], [la.UNCHANGED, la.LANDED])

    def test_unlanded_filters_the_bad_outcomes(self):
        # a: landed. b: nothing on the remote. c: the remote holds someone else's.
        remote = {"a": MINE, "c": THEIRS}
        got = la.confirm_all(
            {"a": MINE, "b": MINE, "c": MINE}, observe=lambda key: remote.get(key)
        )
        bad = la.unlanded(got)
        self.assertEqual({landing.outcome for landing in bad}, {la.MISSING, la.DIVERGED})

    def test_an_all_clean_run_has_nothing_unlanded(self):
        remote = {"a": MINE}
        got = la.confirm_all({"a": MINE}, observe=lambda key: remote.get(key))
        self.assertEqual(la.unlanded(got), [])


class TestScenario(unittest.TestCase):
    def test_a_concurrent_run_overwriting_is_caught(self):
        remote = {"refs/heads/main": MINE}
        # this run pushed MINE, then another run pushed THEIRS before the read-back
        remote["refs/heads/main"] = THEIRS
        got = la.confirm(MINE, observed=remote["refs/heads/main"])
        self.assertEqual(got.outcome, la.DIVERGED)
        self.assertEqual(got.actual, THEIRS)


if __name__ == "__main__":
    unittest.main()
