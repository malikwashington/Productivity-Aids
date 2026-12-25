"""Tests for approval_digest.

The defining behaviour: an approval dies when the CONTENT changes and also when something UPSTREAM
moves — the second is invisible to a content digest, because the content really is unchanged. A suite
over content alone would pass against the hash-the-record approach this extends.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import approval_digest as ad  # noqa: E402

PLAN = {"amount": 100, "scope": "eu"}


def mark(item=None, upstream=None, by="reviewer", defaults=None):
    return ad.Mark(
        digest=ad.digest_of(PLAN if item is None else item, defaults=defaults),
        by=by,
        at="2026-12-01",
        upstream=upstream or {},
    )


class TestContentChange(unittest.TestCase):
    def test_a_changed_item_is_not_approved(self):
        got = ad.state_of(mark(), {**PLAN, "amount": 200})
        self.assertEqual(got.state, ad.CHANGED)
        self.assertFalse(got.ok)

    def test_an_unchanged_item_is_approved(self):
        got = ad.state_of(mark(), PLAN)
        self.assertEqual(got.state, ad.APPROVED)
        self.assertTrue(got.ok)

    def test_key_order_does_not_invalidate(self):
        got = ad.state_of(mark(), {"scope": "eu", "amount": 100})
        self.assertEqual(got.state, ad.APPROVED)

    def test_never_approved_is_its_own_state(self):
        """A first review, not a re-review."""
        got = ad.state_of(None, PLAN)
        self.assertEqual(got.state, ad.UNAPPROVED)

    def test_an_empty_digest_counts_as_unapproved(self):
        got = ad.state_of(ad.Mark(digest="   "), PLAN)
        self.assertEqual(got.state, ad.UNAPPROVED)


class TestUpstreamChange(unittest.TestCase):
    def test_an_unchanged_item_whose_input_moved_is_stale(self):
        """The defining behaviour: the decision was made on numbers that are gone."""
        got = ad.state_of(
            mark(upstream={"price_table": "sha256:old"}),
            PLAN,
            upstream={"price_table": "sha256:new"},
        )
        self.assertEqual(got.state, ad.STALE_UPSTREAM)
        self.assertIn("inputs that are gone", got.reason)

    def test_an_unchanged_upstream_keeps_the_approval(self):
        got = ad.state_of(
            mark(upstream={"price_table": "sha256:same"}),
            PLAN,
            upstream={"price_table": "sha256:same"},
        )
        self.assertEqual(got.state, ad.APPROVED)

    def test_a_lapsed_upstream_approval_makes_it_stale(self):
        """An approval resting on an unapproved thing is an approval of nothing."""
        got = ad.state_of(mark(), PLAN, upstream_unapproved=["step_a"])
        self.assertEqual(got.state, ad.STALE_UPSTREAM)
        self.assertIn("step_a", got.reason)

    def test_a_new_dependency_makes_it_stale(self):
        got = ad.state_of(
            mark(upstream={"a": "1"}), PLAN, upstream={"a": "1", "b": "2"}
        )
        self.assertEqual(got.state, ad.STALE_UPSTREAM)
        self.assertIn("new dependencies", got.reason)

    def test_content_change_takes_precedence_over_upstream(self):
        """Reporting a stale dependency for a changed item sends a reviewer to the wrong place."""
        got = ad.state_of(
            mark(upstream={"a": "1"}),
            {**PLAN, "amount": 999},
            upstream={"a": "2"},
        )
        self.assertEqual(got.state, ad.CHANGED)

    def test_omitting_upstream_skips_the_check(self):
        got = ad.state_of(mark(upstream={"a": "1"}), PLAN)
        self.assertEqual(got.state, ad.APPROVED)


class TestDefaultsPreserveApprovals(unittest.TestCase):
    def test_adding_a_defaulted_field_keeps_the_approval(self):
        """Otherwise a schema change invalidates every approval and the mechanism gets switched off."""
        defaults = {"currency": "eur"}
        recorded = mark(defaults=defaults)
        got = ad.state_of(recorded, {**PLAN, "currency": "eur"}, defaults=defaults)
        self.assertEqual(got.state, ad.APPROVED)

    def test_a_non_default_value_still_invalidates(self):
        defaults = {"currency": "eur"}
        recorded = mark(defaults=defaults)
        got = ad.state_of(recorded, {**PLAN, "currency": "usd"}, defaults=defaults)
        self.assertEqual(got.state, ad.CHANGED)


class TestReporting(unittest.TestCase):
    def test_the_state_carries_the_current_digest(self):
        got = ad.state_of(mark(), PLAN)
        self.assertEqual(got.digest, ad.digest_of(PLAN))

    def test_the_approved_reason_names_the_approver(self):
        got = ad.state_of(mark(by="alex"), PLAN)
        self.assertIn("alex", got.reason)

    def test_unresolved_lists_every_non_approved_name(self):
        states = {
            "a": ad.state_of(mark(), PLAN),
            "b": ad.state_of(None, PLAN),
            "c": ad.state_of(mark(), {**PLAN, "amount": 1}),
        }
        self.assertEqual(ad.unresolved(states), ["b", "c"])

    def test_the_four_states_are_distinct(self):
        self.assertEqual(
            len({ad.APPROVED, ad.CHANGED, ad.STALE_UPSTREAM, ad.UNAPPROVED}), 4
        )


if __name__ == "__main__":
    unittest.main()
