import unittest

from watermark_advance import (
    ADVANCED,
    BUDGET_SPENT,
    HOLD_REASONS,
    INCOMPLETE_READ,
    KEPT_NEWER,
    NOTHING_NEW,
    REPLACED,
    SET,
    UNREADABLE_SOURCE,
    advance,
    hold,
)


class MaximumNotAssignment(unittest.TestCase):
    def test_a_newer_candidate_advances(self):
        outcome = advance(100, 200)
        self.assertEqual(outcome.action, ADVANCED)
        self.assertEqual(outcome.value, 200)
        self.assertTrue(outcome.moved)

    def test_an_older_candidate_keeps_the_newer_value(self):
        # The defining property: assignment moves the cursor backwards whenever a
        # slower run finishes after a faster one.
        outcome = advance(200, 100)
        self.assertEqual(outcome.action, KEPT_NEWER)
        self.assertEqual(outcome.value, 200)
        self.assertFalse(outcome.moved)

    def test_an_older_candidate_does_not_raise(self):
        # An assertion here fires constantly on normal out-of-order completion
        # and gets removed.
        self.assertIn("gets removed", advance(200, 100).reason)

    def test_an_equal_candidate_keeps_the_value(self):
        outcome = advance(200, 200)
        self.assertEqual(outcome.action, KEPT_NEWER)
        self.assertIn("nothing moved", outcome.reason)

    def test_no_previous_position_sets(self):
        outcome = advance(None, 100)
        self.assertEqual(outcome.action, SET)
        self.assertIsNone(outcome.previous)
        self.assertTrue(outcome.moved)

    def test_the_previous_value_travels_with_the_outcome(self):
        self.assertEqual(advance(100, 200).previous, 100)

    def test_string_cursors_compare(self):
        self.assertEqual(advance("2026-01-01", "2026-06-01").action, ADVANCED)


class OpaqueCursorsAreReplacedNotCompared(unittest.TestCase):
    def test_an_opaque_cursor_is_replaced(self):
        outcome = advance("tok-a", "tok-b", comparable=False)
        self.assertEqual(outcome.action, REPLACED)
        self.assertEqual(outcome.value, "tok-b")
        self.assertIn("carries no ordering", outcome.reason)

    def test_an_opaque_cursor_is_replaced_even_by_a_lexically_smaller_one(self):
        self.assertEqual(advance("tok-z", "tok-a", comparable=False).value, "tok-a")

    def test_an_opaque_cursor_with_no_previous_is_still_set(self):
        self.assertEqual(advance(None, "tok-a", comparable=False).action, SET)


class HoldReasonsTravelInThePayload(unittest.TestCase):
    def test_every_reason_is_in_the_closed_set(self):
        self.assertEqual(
            sorted(HOLD_REASONS),
            sorted([INCOMPLETE_READ, BUDGET_SPENT, UNREADABLE_SOURCE, NOTHING_NEW]),
        )

    def test_a_hold_carries_its_reason_and_detail(self):
        held = hold(INCOMPLETE_READ, "page 4 of 9 failed")
        self.assertEqual(held.reason, INCOMPLETE_READ)
        self.assertEqual(held.detail, "page 4 of 9 failed")

    def test_a_reason_outside_the_set_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            hold("because")
        self.assertIn("not a hold reason", str(caught.exception))

    def test_the_retriable_reasons_are_distinguished(self):
        # All four produce the same unchanged cursor and need different
        # responses.
        self.assertTrue(hold(BUDGET_SPENT).retriable)
        self.assertTrue(hold(NOTHING_NEW).retriable)
        self.assertFalse(hold(INCOMPLETE_READ).retriable)
        self.assertFalse(hold(UNREADABLE_SOURCE).retriable)


class CandidateValidation(unittest.TestCase):
    def test_a_none_candidate_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            advance(100, None)
        self.assertIn("use hold()", str(caught.exception))


class NothingIsPersisted(unittest.TestCase):
    def test_advance_returns_a_value_rather_than_storing_one(self):
        first = advance(100, 200)
        second = advance(100, 200)
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
