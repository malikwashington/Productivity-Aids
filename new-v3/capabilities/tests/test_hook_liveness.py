"""Tests for hook_liveness.

The defining behaviour: a guard with no heartbeat is NEVER, not clean. A guard that finds nothing and a
guard that is not installed both produce silence, so silence cannot distinguish them — which is why the
heartbeat is emitted because the guard RAN, not because it found something.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hook_liveness as hl  # noqa: E402

NOW = 1_000_000.0
HOUR = 3600.0


def beat(at=NOW - 60, name="secret-scan", version="1.2.0", ran=42):
    return hl.Heartbeat(name=name, version=version, at=at, ran_checks=ran)


class TestNeverInstalled(unittest.TestCase):
    def test_no_heartbeat_is_never_not_clean(self):
        """The defining behaviour: the state absence-of-findings can never detect."""
        got = hl.check(None, now=NOW, max_age_seconds=HOUR, name="secret-scan")
        self.assertEqual(got.state, hl.NEVER)
        self.assertFalse(got.ok)

    def test_the_reason_names_the_likely_cause(self):
        got = hl.check(None, now=NOW, max_age_seconds=HOUR)
        self.assertIn("may never have been installed", got.reason)

    def test_never_is_distinct_from_stale(self):
        self.assertNotEqual(hl.NEVER, hl.STALE)


class TestStaleness(unittest.TestCase):
    def test_a_guard_that_stopped_reporting_is_stale(self):
        got = hl.check(beat(at=NOW - 2 * HOUR), now=NOW, max_age_seconds=HOUR)
        self.assertEqual(got.state, hl.STALE)
        self.assertFalse(got.ok)

    def test_the_reason_gives_both_numbers(self):
        got = hl.check(beat(at=NOW - 7200), now=NOW, max_age_seconds=HOUR)
        self.assertIn("7200s ago", got.reason)
        self.assertIn("3600s", got.reason)

    def test_a_recent_heartbeat_is_live(self):
        got = hl.check(beat(), now=NOW, max_age_seconds=HOUR)
        self.assertEqual(got.state, hl.LIVE)
        self.assertTrue(got.ok)

    def test_a_heartbeat_exactly_at_the_interval_is_live(self):
        got = hl.check(beat(at=NOW - HOUR), now=NOW, max_age_seconds=HOUR)
        self.assertEqual(got.state, hl.LIVE)

    def test_an_interval_of_zero_is_refused(self):
        """Without a declared interval, 'has not reported in' cannot be expressed."""
        with self.assertRaises(ValueError):
            hl.check(beat(), now=NOW, max_age_seconds=0)


class TestUnreadable(unittest.TestCase):
    def test_a_future_heartbeat_is_unreadable(self):
        """A clock that wrong means the age cannot be trusted in either direction."""
        got = hl.check(beat(at=NOW + 600), now=NOW, max_age_seconds=HOUR)
        self.assertEqual(got.state, hl.UNREADABLE)
        self.assertFalse(got.ok)

    def test_a_heartbeat_with_no_version_is_unreadable(self):
        got = hl.check(beat(version=""), now=NOW, max_age_seconds=HOUR)
        self.assertEqual(got.state, hl.UNREADABLE)
        self.assertIn("what ran is unknown", got.reason)

    def test_a_wrong_version_is_unreadable_not_stale(self):
        """The heartbeat is current and the thing behind it is unknown."""
        got = hl.check(beat(version="0.9.0"), now=NOW, max_age_seconds=HOUR, expect_version="1.2.0")
        self.assertEqual(got.state, hl.UNREADABLE)
        self.assertIn("something else is emitting", got.reason)

    def test_a_matching_version_is_live(self):
        got = hl.check(beat(), now=NOW, max_age_seconds=HOUR, expect_version="1.2.0")
        self.assertEqual(got.state, hl.LIVE)


class TestRanNothing(unittest.TestCase):
    def test_a_guard_that_ran_and_examined_nothing_is_still_live(self):
        """Alive and useless is a third state; the count makes it visible."""
        got = hl.check(beat(ran=0), now=NOW, max_age_seconds=HOUR)
        self.assertEqual(got.state, hl.LIVE)
        self.assertIn("0 subject(s)", got.reason)

    def test_the_subject_count_is_reported(self):
        got = hl.check(beat(ran=42), now=NOW, max_age_seconds=HOUR)
        self.assertIn("42 subject(s)", got.reason)


class TestCheckAll(unittest.TestCase):
    def test_it_iterates_the_expected_set_not_what_arrived(self):
        """A guard never installed has no heartbeat, so iterating arrivals would skip it."""
        got = hl.check_all(
            {"secret-scan": beat(name="secret-scan")},
            expected=["secret-scan", "licence-scan"],
            now=NOW,
            max_age_seconds=HOUR,
        )
        states = {health.name: health.state for health in got}
        self.assertEqual(states["secret-scan"], hl.LIVE)
        self.assertEqual(states["licence-scan"], hl.NEVER)

    def test_results_are_sorted_by_name(self):
        got = hl.check_all({}, expected=["z-scan", "a-scan"], now=NOW, max_age_seconds=HOUR)
        self.assertEqual([health.name for health in got], ["a-scan", "z-scan"])

    def test_an_empty_expected_set_gives_nothing(self):
        self.assertEqual(hl.check_all({}, expected=[], now=NOW, max_age_seconds=HOUR), [])

    def test_only_live_is_ok(self):
        for state in (hl.STALE, hl.NEVER, hl.UNREADABLE):
            self.assertFalse(hl.Health(state, "x", 0.0, "").ok)
        self.assertTrue(hl.Health(hl.LIVE, "x", 0.0, "").ok)


if __name__ == "__main__":
    unittest.main()
