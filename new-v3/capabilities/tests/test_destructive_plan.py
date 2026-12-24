"""Tests for destructive_plan.

The defining behaviours: the account is asserted before anything else, and a target that matched the
selection but belongs to no known group is LEFT ALONE and reported — deleting it is the worst outcome,
skipping it silently the second worst.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import destructive_plan as dp  # noqa: E402

PHASES = ["references", "referenced"]
GROUPS = ["team-a", "team-b"]


def targets():
    return [
        dp.Target("svc-b-rule", group="team-b", phase="references"),
        dp.Target("svc-a-table", group="team-a", phase="referenced"),
        dp.Target("svc-a-rule", group="team-a", phase="references"),
    ]


def do_review(items=None, actual="prod-1", expect="prod-1", groups=None):
    return dp.review(
        items if items is not None else targets(),
        phases=PHASES,
        expect_account=expect,
        actual_account=actual,
        known_groups=GROUPS if groups is None else groups,
    )


class TestAccountIsAssertedFirst(unittest.TestCase):
    def test_the_wrong_account_refuses(self):
        """Every other check is meaningless against the wrong estate."""
        with self.assertRaises(dp.Refused) as caught:
            do_review(actual="dev-9")
        self.assertEqual(caught.exception.reason, "wrong_account")

    def test_both_accounts_are_named(self):
        with self.assertRaises(dp.Refused) as caught:
            do_review(actual="dev-9")
        self.assertIn("prod-1", str(caught.exception))
        self.assertIn("dev-9", str(caught.exception))

    def test_a_plan_with_no_expected_account_refuses(self):
        with self.assertRaises(dp.Refused) as caught:
            do_review(expect="  ")
        self.assertEqual(caught.exception.reason, "no_expected_account")

    def test_the_matching_account_proceeds(self):
        self.assertEqual(do_review().count, 3)


class TestUnrecognisedTargetsAreLeftAlone(unittest.TestCase):
    def test_a_target_in_no_known_group_is_excluded(self):
        """The defining behaviour."""
        items = targets() + [dp.Target("svc-mystery", group=None, phase="references")]
        got = do_review(items)
        self.assertEqual([t.name for t in got.unrecognised], ["svc-mystery"])
        self.assertNotIn("svc-mystery", [t.name for t in got.ordered])

    def test_a_target_in_an_unknown_group_is_excluded(self):
        items = [dp.Target("svc-x", group="team-z", phase="references")]
        got = do_review(items)
        self.assertEqual([t.name for t in got.unrecognised], ["svc-x"])

    def test_it_is_reported_not_silently_dropped(self):
        items = [dp.Target("svc-x", group=None, phase="references")]
        got = do_review(items)
        self.assertEqual(len(got.unrecognised), 1)
        self.assertEqual(got.count, 0)

    def test_recognised_targets_still_run(self):
        items = targets() + [dp.Target("svc-x", group=None, phase="references")]
        self.assertEqual(do_review(items).count, 3)


class TestPhaseOrdering(unittest.TestCase):
    def test_targets_are_ordered_by_declared_phase(self):
        """Referencing things before referenced ones."""
        got = do_review()
        self.assertEqual([t.phase for t in got.ordered],
                         ["references", "references", "referenced"])

    def test_within_a_phase_the_order_is_stable(self):
        got = do_review()
        first_phase = [t.name for t in got.ordered if t.phase == "references"]
        self.assertEqual(first_phase, sorted(first_phase))

    def test_an_undeclared_phase_refuses(self):
        """It has no position in the dependency order, so running it anywhere is a guess."""
        items = [dp.Target("x", group="team-a", phase="whenever")]
        with self.assertRaises(dp.Refused) as caught:
            do_review(items)
        self.assertEqual(caught.exception.reason, "undeclared_phase")

    def test_no_phases_declared_refuses(self):
        with self.assertRaises(dp.Refused) as caught:
            dp.review([], phases=[], expect_account="p", actual_account="p", known_groups=[])
        self.assertEqual(caught.exception.reason, "no_phases")


class TestTypedConfirmation(unittest.TestCase):
    def test_the_phrase_names_the_account_and_the_count(self):
        """So it cannot be typed from memory."""
        got = do_review()
        self.assertEqual(got.phrase_required, "delete 3 from prod-1")

    def test_the_exact_phrase_confirms(self):
        self.assertIsNone(dp.confirm("delete 3 from prod-1", expected="delete 3 from prod-1"))

    def test_surrounding_whitespace_is_tolerated(self):
        self.assertIsNone(dp.confirm("  delete 3 from prod-1\n", expected="delete 3 from prod-1"))

    def test_a_single_letter_does_not_confirm(self):
        for reflexive in ("y", "yes", "Y", "-y"):
            with self.assertRaises(dp.Refused) as caught:
                dp.confirm(reflexive, expected="delete 3 from prod-1")
            self.assertEqual(caught.exception.reason, "not_confirmed")

    def test_a_near_miss_does_not_confirm(self):
        """Any leniency makes it answerable from habit."""
        with self.assertRaises(dp.Refused):
            dp.confirm("delete 3 from prod", expected="delete 3 from prod-1")

    def test_case_matters(self):
        with self.assertRaises(dp.Refused):
            dp.confirm("DELETE 3 FROM PROD-1", expected="delete 3 from prod-1")


class TestUndoHint(unittest.TestCase):
    def test_it_states_the_count(self):
        self.assertIn("3 target(s)", dp.undo_hint(do_review()))

    def test_it_names_the_skipped_targets(self):
        items = targets() + [dp.Target("svc-x", group=None, phase="references")]
        got = dp.undo_hint(do_review(items))
        self.assertIn("svc-x", got)
        self.assertIn("leaving 1 unrecognised", got)

    def test_it_includes_a_restore_command_when_given(self):
        self.assertIn("restore --from backup", dp.undo_hint(do_review(), restore_command="restore --from backup"))

    def test_it_says_so_when_there_is_no_undo(self):
        self.assertIn("no undo path is recorded", dp.undo_hint(do_review()))


if __name__ == "__main__":
    unittest.main()
