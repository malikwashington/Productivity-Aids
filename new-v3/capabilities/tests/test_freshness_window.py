"""Tests for freshness_window.

The defining behaviours: an empty prefix is EMPTY and never READY (a "no stale objects" check passes
on nothing), data that arrived seconds ago is UNSTABLE rather than READY (acting on it gives a
truncated load with no error), and an unreadable store fails closed as its own state. A suite that
only checked old-vs-new would pass against `newest > cutoff`.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import freshness_window as fw  # noqa: E402

NOW = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)


def ago(**kwargs):
    return NOW - timedelta(**kwargs)


class TestEmptyIsNotFresh(unittest.TestCase):
    def test_nothing_there_is_empty_not_ready(self):
        """The defining behaviour: a 'no stale objects' check passes on an empty prefix."""
        got = fw.assess(None, now=NOW, window=timedelta(hours=24))
        self.assertEqual(got.state, fw.EMPTY)
        self.assertFalse(got.ready)

    def test_empty_is_not_stale_either(self):
        """Different cause, different alert: nothing has ever landed versus nothing landed today."""
        got = fw.assess(None, now=NOW, window=timedelta(hours=24))
        self.assertNotEqual(got.state, fw.STALE)
        self.assertTrue(got.should_alert)

    def test_the_reason_says_why(self):
        got = fw.assess(None, now=NOW, window=timedelta(hours=24))
        self.assertIn("absent is not the same as not stale", got.reason)


class TestStabilityWindow(unittest.TestCase):
    def test_data_that_just_landed_is_unstable_not_ready(self):
        """The defining behaviour: an object store publishes a part the moment it exists."""
        got = fw.assess(ago(seconds=5), now=NOW, window=timedelta(hours=24), stability=90)
        self.assertEqual(got.state, fw.UNSTABLE)
        self.assertFalse(got.ready)

    def test_unstable_means_wait_not_alert(self):
        got = fw.assess(ago(seconds=5), now=NOW, window=timedelta(hours=24), stability=90)
        self.assertTrue(got.should_wait)
        self.assertFalse(got.should_alert)

    def test_settled_data_is_ready(self):
        got = fw.assess(ago(seconds=120), now=NOW, window=timedelta(hours=24), stability=90)
        self.assertEqual(got.state, fw.READY)
        self.assertTrue(got.ready)

    def test_zero_stability_disables_the_check(self):
        """Right for a store that publishes atomically, wrong for one that publishes parts."""
        got = fw.assess(ago(seconds=1), now=NOW, window=timedelta(hours=24), stability=0)
        self.assertEqual(got.state, fw.READY)

    def test_stale_data_is_not_reported_as_unstable(self):
        """The stability check only applies to data that is otherwise fresh."""
        got = fw.assess(ago(days=3), now=NOW, window=timedelta(hours=24), stability=90)
        self.assertEqual(got.state, fw.STALE)

    def test_negative_stability_raises(self):
        with self.assertRaises(ValueError):
            fw.assess(NOW, now=NOW, window=timedelta(hours=1), stability=-1)


class TestCursorBeatsLookback(unittest.TestCase):
    def test_a_cursor_takes_precedence(self):
        """Since-last-run semantics: a fixed lookback re-triggers on the same delivery."""
        cursor = ago(hours=2)
        got = fw.assess(ago(hours=1), now=NOW, cutoff=cursor, window=timedelta(hours=24))
        self.assertEqual(got.cutoff, cursor)
        self.assertEqual(got.state, fw.READY)

    def test_data_older_than_the_cursor_is_stale(self):
        """The same delivery must not re-trigger on the next run."""
        got = fw.assess(ago(hours=3), now=NOW, cutoff=ago(hours=2))
        self.assertEqual(got.state, fw.STALE)

    def test_data_exactly_at_the_cutoff_is_stale(self):
        """Inclusive cutoffs re-trigger forever on a delivery that lands on the boundary."""
        edge = ago(hours=2)
        self.assertEqual(fw.assess(edge, now=NOW, cutoff=edge).state, fw.STALE)

    def test_the_window_is_the_fallback(self):
        got = fw.assess(ago(hours=1), now=NOW, window=timedelta(hours=24))
        self.assertEqual(got.cutoff, NOW - timedelta(hours=24))

    def test_neither_cutoff_nor_window_raises(self):
        """With neither, every non-empty prefix is fresh forever."""
        with self.assertRaises(ValueError) as caught:
            fw.assess(NOW, now=NOW)
        self.assertIn("means nothing", str(caught.exception))


class TestFailsClosed(unittest.TestCase):
    def test_unreadable_is_its_own_state(self):
        """The defining behaviour: not a falsy default that happens to mean not-fresh."""
        got = fw.unreadable("the store was unreachable")
        self.assertEqual(got.state, fw.UNREADABLE)
        self.assertFalse(got.ready)
        self.assertTrue(got.should_alert)

    def test_unreadable_is_distinguishable_from_empty(self):
        """One is retryable, the other is a data problem."""
        self.assertNotEqual(fw.unreadable("x").state, fw.EMPTY)


class TestTimezoneDiscipline(unittest.TestCase):
    def test_a_naive_now_raises(self):
        naive = datetime(2026, 12, 23, 12, 0, 0)
        with self.assertRaises(ValueError) as caught:
            fw.assess(NOW, now=naive, window=timedelta(hours=1))
        self.assertIn("timezone-aware", str(caught.exception))

    def test_a_naive_newest_raises(self):
        with self.assertRaises(ValueError):
            fw.assess(datetime(2026, 12, 23, 11), now=NOW, window=timedelta(hours=1))

    def test_a_naive_cutoff_raises(self):
        with self.assertRaises(ValueError):
            fw.assess(NOW, now=NOW, cutoff=datetime(2026, 12, 23, 11))

    def test_a_non_datetime_raises(self):
        with self.assertRaises(ValueError):
            fw.assess(NOW, now="2026-12-23", window=timedelta(hours=1))


class TestEvidenceIsCarried(unittest.TestCase):
    def test_the_verdict_carries_both_timestamps(self):
        """'Stale' with no timestamps is the kind of alert people stop reading."""
        got = fw.assess(ago(days=3), now=NOW, window=timedelta(hours=24))
        self.assertEqual(got.newest, ago(days=3))
        self.assertEqual(got.cutoff, NOW - timedelta(hours=24))
        self.assertIn(ago(days=3).isoformat(), got.reason)


class TestAliases(unittest.TestCase):
    def test_a_known_alias_resolves(self):
        self.assertEqual(fw.resolve_alias("raw", {"raw": "target-one"}), "target-one")

    def test_an_unknown_alias_raises_and_lists_the_valid_ones(self):
        """Otherwise it falls through and the check reports EMPTY against nowhere."""
        with self.assertRaises(ValueError) as caught:
            fw.resolve_alias("typo", {"raw": "t", "curated": "c"})
        self.assertIn("curated, raw", str(caught.exception))

    def test_an_empty_alias_map_says_so(self):
        with self.assertRaises(ValueError) as caught:
            fw.resolve_alias("x", {})
        self.assertIn("none declared", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
