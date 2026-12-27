"""Tests for approval_digest.

The defining behaviour: an approval dies when the CONTENT changes and also when something UPSTREAM
moves — the second is invisible to a content digest, because the content really is unchanged. A suite
over content alone would pass against the hash-the-record approach this extends.

    python3 -B -m unittest discover -s libs/content-pins/tests -t libs/content-pins
"""
from __future__ import annotations

import os
import sys
import unittest

import _libpath  # noqa: F401

# The P6 subprocess imports this module as `tests.<name>` from this lib, so this lib's folder must come
# before ground-rules on the path it inherits: both folders hold a `tests` package.
_LIB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _LIB in sys.path:
    sys.path.remove(_LIB)
sys.path.insert(0, _LIB)
from content_pins import approval as _approval
from ground_rules.contract import Param, Subject, seed_digests
from ground_rules.errors import InputError, LoneString, NotCanonical

PLAN = {"amount": 100, "scope": "eu"}
SCOPE = "prod"


class ad:
    """The approval module with the scope these tests share filled in (the scope is mandatory)."""

    APPROVED, CHANGED = _approval.APPROVED, _approval.CHANGED
    STALE_UPSTREAM, UNAPPROVED = _approval.STALE_UPSTREAM, _approval.UNAPPROVED
    Mark = _approval.Mark
    unresolved = staticmethod(_approval.unresolved)
    digest_of = staticmethod(lambda item, **kw: _approval.digest_of(item, scope=SCOPE, **kw))
    state_of = staticmethod(lambda mark, item, **kw: _approval.state_of(mark, item, scope=SCOPE, **kw))


def mark(item=None, upstream=None, by="reviewer", defaults=None):
    return ad.Mark(
        digest=ad.digest_of(PLAN if item is None else item, defaults=defaults),
        by=by,
        at="2026-12-01",
        scope=SCOPE,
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

    def test_b1_D5_omitting_upstream_cannot_approve_a_mark_that_recorded_upstream(self):
        """b1 D5: the caller did not say whether the inputs moved, so it is not approved."""
        got = ad.state_of(mark(upstream={"a": "1"}), PLAN)
        self.assertEqual(got.state, ad.STALE_UPSTREAM)

    def test_omitting_upstream_is_fine_when_the_mark_recorded_none(self):
        self.assertEqual(ad.state_of(mark(), PLAN).state, ad.APPROVED)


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


SET_SUBJECT = Subject("approval.digest_of", call=lambda item: _approval.digest_of(item, scope="prod"),
                      valid=dict(item=PLAN), params={"item": Param("parts")})
SET_VALUE = {"s": {"b", "a", "c", "zz", "yy"}, "n": 1}


class TestDefects(unittest.TestCase):
    def test_b3_9_set_values_digest_the_same_in_every_process(self):
        """review_hash stringified a set in hash order, so a pinned approval failed the next day."""
        self.assertEqual(len(seed_digests(SET_SUBJECT, SET_VALUE)), 1)

    def test_b3_9_a_set_digests_the_same_as_its_sorted_list(self):
        self.assertEqual(ad.digest_of({"s": {"b", "a"}}), ad.digest_of({"s": ["a", "b"]}))

    def test_a_blank_scope_is_refused(self):
        with self.assertRaises(InputError):
            _approval.digest_of(PLAN, scope="   ")

    def test_the_scope_is_part_of_the_digest(self):
        self.assertNotEqual(_approval.digest_of(PLAN, scope="dev"), _approval.digest_of(PLAN, scope="prod"))

    def test_whitespace_is_only_collapsed_when_asked(self):
        loose, tight = {"d": "a   b"}, {"d": "a b"}
        self.assertNotEqual(_approval.digest_of(loose, scope="s"), _approval.digest_of(tight, scope="s"))
        self.assertEqual(_approval.digest_of(loose, scope="s", collapse_whitespace=True),
                         _approval.digest_of(tight, scope="s", collapse_whitespace=True))

    def test_a_lone_string_of_lapsed_upstreams_is_refused(self):
        with self.assertRaises(LoneString):
            ad.state_of(mark(), PLAN, upstream_unapproved="step_a")

    def test_a_non_finite_value_is_an_input_error_not_a_digest(self):
        with self.assertRaises(NotCanonical):
            ad.digest_of({"amount": float("nan")})

    def test_upstream_must_be_a_mapping(self):
        with self.assertRaises(InputError):
            ad.state_of(mark(upstream={"a": "1"}), PLAN, upstream=["a"])

    def test_every_state_has_a_verdict(self):
        verdicts = {state: _approval.State(state, "", "").verdict
                    for state in (ad.APPROVED, ad.CHANGED, ad.STALE_UPSTREAM, ad.UNAPPROVED)}
        self.assertEqual(verdicts, {"approved": "pass", "changed": "fail", "stale-upstream": "fail",
                                    "unapproved": "inconclusive"})


if __name__ == "__main__":
    unittest.main()
