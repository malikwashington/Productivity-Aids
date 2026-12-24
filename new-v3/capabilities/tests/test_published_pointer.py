"""Tests for published_pointer.

The defining behaviours: a version the pointer does not name is invisible however new it is -- that
is what makes a half-written or refused run harmless -- and the pointer never moves backwards. A
suite that only read the pointer's current value would pass against `max(listing)`, which is the bug.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import published_pointer as pp  # noqa: E402

MON_1 = date(2026, 12, 7)
MON_2 = date(2026, 12, 14)
MON_3 = date(2026, 12, 21)


class TestNewerThanThePointerIsInvisible(unittest.TestCase):
    def test_a_version_past_the_pointer_cannot_be_read(self):
        """The defining behaviour: being newest in the listing grants nothing."""
        pointer = pp.Pointer(version=MON_2)
        self.assertFalse(pp.visible(pointer, MON_3))

    def test_a_half_written_run_is_skipped_by_newest_visible(self):
        """MON_3's files exist but the pointer does not name it, so readers stay on MON_2."""
        pointer = pp.Pointer(version=MON_2)
        self.assertEqual(pp.newest_visible(pointer, [MON_1, MON_2, MON_3]), MON_2)

    def test_a_refused_run_stays_invisible_permanently(self):
        """Refusing to publish accomplishes nothing if publication means 'the files exist'."""
        pointer = pp.Pointer(version=MON_2)
        # MON_3 failed its sanity gate, so the pointer was never advanced.
        for _ in range(3):
            self.assertEqual(pp.newest_visible(pointer, [MON_2, MON_3]), MON_2)

    def test_the_pointed_version_itself_is_visible(self):
        self.assertTrue(pp.visible(pp.Pointer(version=MON_2), MON_2))

    def test_older_versions_stay_visible(self):
        self.assertTrue(pp.visible(pp.Pointer(version=MON_2), MON_1))


class TestNothingPublishedYet(unittest.TestCase):
    def test_no_pointer_means_nothing_is_readable(self):
        """Before the first success, the versioned keys that exist are the ones that failed."""
        self.assertFalse(pp.visible(None, MON_1))
        self.assertIsNone(pp.newest_visible(None, [MON_1, MON_2]))

    def test_the_first_advance_needs_no_predecessor(self):
        got = pp.advance(None, MON_1, now="2026-12-08T00:00:00Z")
        self.assertEqual(got.version, MON_1)
        self.assertEqual(got.updated_at, "2026-12-08T00:00:00Z")


class TestForwardOnly(unittest.TestCase):
    def test_moving_backwards_is_refused(self):
        """The defining behaviour: data already seen by readers must not vanish."""
        pointer = pp.Pointer(version=MON_3)
        with self.assertRaises(pp.BackwardMove):
            pp.advance(pointer, MON_1)

    def test_republishing_the_same_version_is_refused(self):
        pointer = pp.Pointer(version=MON_2)
        with self.assertRaises(pp.BackwardMove):
            pp.advance(pointer, MON_2)

    def test_a_backfill_does_not_drag_the_view_back(self):
        """A restatement of an older period writes its key but leaves the pointer alone."""
        pointer = pp.Pointer(version=MON_3)
        with self.assertRaises(pp.BackwardMove):
            pp.advance(pointer, MON_2)
        self.assertEqual(pp.newest_visible(pointer, [MON_1, MON_2, MON_3]), MON_3)

    def test_moving_forwards_is_allowed(self):
        got = pp.advance(pp.Pointer(version=MON_2), MON_3, now="t")
        self.assertEqual(got.version, MON_3)

    def test_integer_run_numbers_work_too(self):
        self.assertEqual(pp.advance(pp.Pointer(version=7), 8).version, 8)
        with self.assertRaises(pp.BackwardMove):
            pp.advance(pp.Pointer(version=7), 7)


class TestRetention(unittest.TestCase):
    def test_a_pointed_version_removed_by_retention_falls_back(self):
        """The pointer may name something no longer present; the reader needs what is both."""
        pointer = pp.Pointer(version=MON_3)
        self.assertEqual(pp.newest_visible(pointer, [MON_1, MON_2]), MON_2)

    def test_an_empty_listing_gives_none(self):
        self.assertIsNone(pp.newest_visible(pp.Pointer(version=MON_3), []))


class TestArgumentGuards(unittest.TestCase):
    def test_a_pointer_naming_nothing_is_refused(self):
        with self.assertRaises(ValueError):
            pp.advance(None, None)

    def test_unorderable_versions_raise_a_clear_error(self):
        with self.assertRaises(ValueError) as caught:
            pp.advance(pp.Pointer(version=MON_1), "2026-12-21")
        self.assertIn("cannot be ordered", str(caught.exception))

    def test_updated_at_is_the_callers_value_not_a_fresh_clock_read(self):
        """Two clock reads for one publication is how an artifact disagrees with its own ledger."""
        stamp = "2026-12-22T09:00:00Z"
        self.assertEqual(pp.advance(None, MON_1, now=stamp).updated_at, stamp)


if __name__ == "__main__":
    unittest.main()
