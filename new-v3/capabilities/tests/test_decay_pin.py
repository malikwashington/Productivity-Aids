"""Tests for decay_pin.

The defining behaviours: a stale fact is readable but not ASSERTABLE, and UNVERIFIED is distinct from
STALE — there is no previous confirmation to lean on. A suite over a last-updated timestamp would pass
against the field that moves when a typo is fixed.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import decay_pin as dpn  # noqa: E402

TODAY = dt.date(2026, 12, 23)


def pin(days_ago=10, good_for=180, by="alex"):
    return dpn.Pin(
        value="team-platform",
        confirmed_at=TODAY - dt.timedelta(days=days_ago),
        by=by,
        good_for_days=good_for,
    )


class TestStaleIsReadableNotAssertable(unittest.TestCase):
    def test_a_stale_fact_keeps_its_value(self):
        """A stale fact with its age attached is far more useful than an absent one."""
        got = dpn.age(pin(days_ago=400), today=TODAY)
        self.assertEqual(got.state, dpn.STALE)
        self.assertEqual(got.value, "team-platform")

    def test_a_stale_fact_is_not_assertable(self):
        """The defining behaviour: readable with its age, not quotable as current."""
        self.assertFalse(dpn.age(pin(days_ago=400), today=TODAY).assertable)

    def test_the_reason_says_both(self):
        got = dpn.age(pin(days_ago=400), today=TODAY)
        self.assertIn("readable with its age", got.reason)
        self.assertIn("not quotable as current", got.reason)

    def test_a_fresh_fact_is_assertable(self):
        got = dpn.age(pin(days_ago=10), today=TODAY)
        self.assertEqual(got.state, dpn.FRESH)
        self.assertTrue(got.assertable)


class TestDueIsStillAssertable(unittest.TestCase):
    def test_a_fact_near_its_edge_is_due(self):
        """So a review can happen before the fact stops being usable, rather than after."""
        got = dpn.age(pin(days_ago=175, good_for=180), today=TODAY)
        self.assertEqual(got.state, dpn.DUE)
        self.assertTrue(got.assertable)

    def test_the_warn_window_is_configurable(self):
        self.assertEqual(dpn.age(pin(days_ago=150, good_for=180), today=TODAY).state, dpn.FRESH)
        self.assertEqual(
            dpn.age(pin(days_ago=150, good_for=180), today=TODAY, warn_days=40).state, dpn.DUE
        )

    def test_exactly_at_the_window_is_due_not_stale(self):
        got = dpn.age(pin(days_ago=180, good_for=180), today=TODAY)
        self.assertEqual(got.state, dpn.DUE)

    def test_one_day_past_is_stale(self):
        self.assertEqual(dpn.age(pin(days_ago=181, good_for=180), today=TODAY).state, dpn.STALE)


class TestUnverified(unittest.TestCase):
    def test_a_never_confirmed_fact_is_unverified(self):
        """Not the same as stale: there is no previous confirmation to lean on."""
        got = dpn.age(dpn.Pin(value="x", confirmed_at=None), today=TODAY)
        self.assertEqual(got.state, dpn.UNVERIFIED)
        self.assertFalse(got.assertable)
        self.assertIsNone(got.age_days)

    def test_a_future_confirmation_is_unverified(self):
        got = dpn.age(pin(days_ago=-5), today=TODAY)
        self.assertEqual(got.state, dpn.UNVERIFIED)
        self.assertIn("in the future", got.reason)

    def test_unverified_is_distinct_from_stale(self):
        self.assertNotEqual(dpn.UNVERIFIED, dpn.STALE)


class TestPerFactInterval(unittest.TestCase):
    def test_different_facts_can_decay_at_different_rates(self):
        """A uniform cycle produces a batch nobody does."""
        owner = dpn.Pin(value="o", confirmed_at=TODAY - dt.timedelta(days=100), good_for_days=90)
        model = dpn.Pin(value="m", confirmed_at=TODAY - dt.timedelta(days=100), good_for_days=720)
        self.assertEqual(dpn.age(owner, today=TODAY).state, dpn.STALE)
        self.assertEqual(dpn.age(model, today=TODAY).state, dpn.FRESH)

    def test_a_non_positive_window_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            dpn.age(pin(good_for=0), today=TODAY)
        self.assertIn("instantly stale", str(caught.exception))

    def test_a_negative_warn_window_is_refused(self):
        with self.assertRaises(ValueError):
            dpn.age(pin(), today=TODAY, warn_days=-1)


class TestAudit(unittest.TestCase):
    def test_it_lists_only_the_non_fresh(self):
        """A report including the healthy ones is the uniform review cycle again."""
        pins = {
            "fresh": pin(days_ago=1),
            "stale": pin(days_ago=400),
            "unverified": dpn.Pin(value="x", confirmed_at=None),
        }
        got = dpn.audit(pins, today=TODAY)
        self.assertEqual([name for name, _aged in got], ["stale", "unverified"])

    def test_it_is_sorted_by_name(self):
        pins = {"z": pin(days_ago=400), "a": pin(days_ago=400)}
        self.assertEqual([name for name, _ in dpn.audit(pins, today=TODAY)], ["a", "z"])

    def test_an_all_fresh_set_reports_nothing(self):
        self.assertEqual(dpn.audit({"a": pin(days_ago=1)}, today=TODAY), [])

    def test_unassertable_lists_stale_and_unverified(self):
        pins = {
            "fresh": pin(days_ago=1),
            "due": pin(days_ago=175),
            "stale": pin(days_ago=400),
            "unverified": dpn.Pin(value="x", confirmed_at=None),
        }
        self.assertEqual(dpn.unassertable(pins, today=TODAY), ["stale", "unverified"])


class TestReporting(unittest.TestCase):
    def test_the_reason_names_the_confirmer(self):
        self.assertIn("by alex", dpn.age(pin(by="alex"), today=TODAY).reason)

    def test_an_anonymous_confirmation_omits_the_name(self):
        self.assertNotIn(" by ", dpn.age(pin(by=""), today=TODAY).reason)

    def test_the_age_is_reported(self):
        self.assertEqual(dpn.age(pin(days_ago=42), today=TODAY).age_days, 42)


if __name__ == "__main__":
    unittest.main()
