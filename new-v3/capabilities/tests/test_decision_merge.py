"""Tests for decision_merge.

The defining behaviours, in the order they matter: a re-run on unchanged input changes nothing
(so the job is safe to schedule), a decided row is never overwritten, a decided row whose source has
moved is challenged rather than silently left wrong, and refreshing an unreviewed derived field never
creates a version. A suite that only tested "proposal wins" would pass against the implementation
that erases months of review in one nightly run.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import decision_merge as dm  # noqa: E402

REVIEWED = ["target_table", "target_column"]


def proposal(key, table="t", column="c", derived=None):
    return dm.Row(
        key=key,
        state=dm.PROPOSED,
        fields={"target_table": table, "target_column": column},
        derived=derived or {},
    )


def settled(key, state, table="t", column="c", version=1, derived=None):
    fields = {"target_table": table, "target_column": column}
    return dm.Row(
        key=key,
        state=state,
        fields=fields,
        derived=derived or {},
        fingerprint=dm.fingerprint_of(fields, REVIEWED),
        version=version,
    )


def by_key(rows, key):
    return [row for row in rows if row.key == key]


class TestIdempotentOnUnchangedInput(unittest.TestCase):
    def test_a_rerun_on_identical_input_changes_nothing(self):
        """The defining behaviour: this is what makes the pipeline safe to schedule."""
        existing = [settled("a", dm.APPROVED), settled("b", dm.PROPOSED)]
        rows, outcome = dm.merge(existing, [proposal("a"), proposal("b")], reviewed=REVIEWED)
        self.assertEqual(outcome.unchanged, ["a", "b"])
        self.assertEqual(outcome.versioned, [])
        self.assertEqual(outcome.added, [])
        self.assertEqual(outcome.challenged, [])
        self.assertEqual(len(rows), 2)

    def test_merging_twice_gives_the_same_table(self):
        first, _ = dm.merge([settled("a", dm.APPROVED)], [proposal("a")], reviewed=REVIEWED)
        second, outcome = dm.merge(first, [proposal("a")], reviewed=REVIEWED)
        self.assertEqual(first, second)
        self.assertEqual(outcome.needs_review, [])


class TestDecisionsAreNeverOverwritten(unittest.TestCase):
    def test_an_approved_row_keeps_its_values_when_the_source_moves(self):
        """The defining behaviour: the nightly job must not erase months of review."""
        existing = [settled("a", dm.APPROVED, table="steward_choice")]
        rows, outcome = dm.merge(existing, [proposal("a", table="machine_guess")], reviewed=REVIEWED)
        decided = [row for row in by_key(rows, "a") if row.state == dm.APPROVED][0]
        self.assertEqual(decided.fields["target_table"], "steward_choice")
        self.assertEqual(outcome.challenged, ["a"])

    def test_a_manual_row_is_protected_too(self):
        existing = [settled("a", dm.MANUAL, table="hand_written")]
        rows, _ = dm.merge(existing, [proposal("a", table="machine")], reviewed=REVIEWED)
        decided = [row for row in by_key(rows, "a") if row.state == dm.MANUAL][0]
        self.assertEqual(decided.fields["target_table"], "hand_written")

    def test_a_rejected_row_is_not_re_proposed_in_place(self):
        """Re-proposing a rejection every night is how a review queue becomes noise."""
        existing = [settled("a", dm.REJECTED)]
        rows, outcome = dm.merge(existing, [proposal("a")], reviewed=REVIEWED)
        self.assertEqual(outcome.unchanged, ["a"])
        self.assertEqual([row.state for row in by_key(rows, "a")], [dm.REJECTED])


class TestChallengeRatherThanSilence(unittest.TestCase):
    def test_a_moved_source_adds_a_proposal_beside_the_decision(self):
        """The defining behaviour: protected from being changed, not from being challenged."""
        existing = [settled("a", dm.APPROVED, column="old_col")]
        rows, outcome = dm.merge(existing, [proposal("a", column="new_col")], reviewed=REVIEWED)

        versions = by_key(rows, "a")
        self.assertEqual(len(versions), 2, "the decision and the new proposal both exist")
        states = {row.state for row in versions}
        self.assertEqual(states, {dm.APPROVED, dm.PROPOSED})
        self.assertEqual(outcome.challenged, ["a"])

    def test_the_decision_points_at_the_proposal_that_challenges_it(self):
        existing = [settled("a", dm.APPROVED, column="old_col", version=3)]
        rows, _ = dm.merge(existing, [proposal("a", column="new_col")], reviewed=REVIEWED)
        decided = [row for row in by_key(rows, "a") if row.state == dm.APPROVED][0]
        offered = [row for row in by_key(rows, "a") if row.state == dm.PROPOSED][0]
        self.assertEqual(decided.superseded_by, 4)
        self.assertEqual(offered.version, 4)

    def test_challenges_are_reported_for_review(self):
        existing = [settled("a", dm.APPROVED, column="old")]
        _, outcome = dm.merge(existing, [proposal("a", column="new")], reviewed=REVIEWED)
        self.assertIn("a", outcome.needs_review)


class TestDerivedFieldsDoNotVersion(unittest.TestCase):
    def test_refreshing_a_derived_field_creates_no_version(self):
        """The defining behaviour: unreviewed churn must not reach the review queue."""
        existing = [settled("a", dm.PROPOSED, derived={"owner": "old"})]
        rows, outcome = dm.merge(
            existing, [proposal("a", derived={"owner": "new"})], reviewed=REVIEWED
        )
        self.assertEqual(outcome.refreshed, ["a"])
        self.assertEqual(outcome.versioned, [])
        self.assertEqual(by_key(rows, "a")[0].version, 1)
        self.assertEqual(by_key(rows, "a")[0].derived, {"owner": "new"})

    def test_a_decided_row_still_gets_its_derived_fields_refreshed(self):
        """The decision stands; the lookup beside it stays current."""
        existing = [settled("a", dm.APPROVED, derived={"owner": "old"})]
        rows, outcome = dm.merge(
            existing, [proposal("a", derived={"owner": "new"})], reviewed=REVIEWED
        )
        self.assertEqual(by_key(rows, "a")[0].derived, {"owner": "new"})
        self.assertEqual(by_key(rows, "a")[0].state, dm.APPROVED)
        self.assertEqual(outcome.challenged, [])

    def test_a_derived_field_is_outside_the_fingerprint(self):
        self.assertEqual(
            dm.fingerprint_of({"target_table": "t", "target_column": "c"}, REVIEWED),
            dm.fingerprint_of(
                {"target_table": "t", "target_column": "c", "owner": "anything"}, REVIEWED
            ),
        )

    def test_a_reviewed_field_is_inside_it(self):
        self.assertNotEqual(
            dm.fingerprint_of({"target_table": "t", "target_column": "c"}, REVIEWED),
            dm.fingerprint_of({"target_table": "t", "target_column": "d"}, REVIEWED),
        )

    def test_a_reviewed_field_disappearing_is_a_change(self):
        """'The source stopped providing this' is a change worth a review."""
        self.assertNotEqual(
            dm.fingerprint_of({"target_table": "t", "target_column": "c"}, REVIEWED),
            dm.fingerprint_of({"target_table": "t"}, REVIEWED),
        )


class TestUndecidedRows(unittest.TestCase):
    def test_an_undecided_row_is_replaced_and_versioned(self):
        existing = [settled("a", dm.PROPOSED, column="old", version=2)]
        rows, outcome = dm.merge(existing, [proposal("a", column="new")], reviewed=REVIEWED)
        self.assertEqual(outcome.versioned, ["a"])
        row = by_key(rows, "a")[0]
        self.assertEqual(row.fields["target_column"], "new")
        self.assertEqual(row.version, 3)

    def test_a_new_key_is_added_as_proposed(self):
        rows, outcome = dm.merge([], [proposal("a")], reviewed=REVIEWED)
        self.assertEqual(outcome.added, ["a"])
        self.assertEqual(rows[0].state, dm.PROPOSED)
        self.assertEqual(rows[0].version, 1)
        self.assertTrue(rows[0].fingerprint)


class TestAbsenceIsNotDeletion(unittest.TestCase):
    def test_a_row_missing_from_the_proposals_is_left_alone(self):
        """An empty extract must not delete a steward's approved mapping."""
        existing = [settled("a", dm.APPROVED), settled("b", dm.PROPOSED)]
        rows, outcome = dm.merge(existing, [], reviewed=REVIEWED)
        self.assertEqual(sorted(row.key for row in rows), ["a", "b"])
        self.assertEqual(outcome.needs_review, [])


class TestArgumentGuards(unittest.TestCase):
    def test_an_empty_reviewed_list_raises(self):
        """A fingerprint over nothing is constant, so every change would read as no change."""
        with self.assertRaises(ValueError):
            dm.merge([], [proposal("a")], reviewed=[])

    def test_a_custom_decided_set_is_honoured(self):
        existing = [settled("a", "exception", column="kept")]
        rows, outcome = dm.merge(
            existing,
            [proposal("a", column="new")],
            reviewed=REVIEWED,
            decided=frozenset({"exception"}),
        )
        self.assertEqual(outcome.challenged, ["a"])
        kept = [row for row in by_key(rows, "a") if row.state == "exception"][0]
        self.assertEqual(kept.fields["target_column"], "kept")


if __name__ == "__main__":
    unittest.main()
