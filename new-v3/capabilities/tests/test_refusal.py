"""Tests for refusal.

The defining behaviour: the refusal carries no sentence, so two surfaces render the same facts into
completely different wording without either inheriting the other's vocabulary. A suite that checked
the message text would pass against a baked-in string, which is the thing being replaced.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import refusal as rf  # noqa: E402

REASONS = rf.Reasons(["held", "quota_spent", "superseded"])

# Two surfaces, one set of facts, deliberately unlike wordings.
INTERACTIVE = {
    "held": "this graph is being loaded by another submission ({holder}) — run `status` to watch it",
    "quota_spent": "you have used this month's {limit} loads",
    "superseded": "version {version} has been replaced",
}
FEED = {
    "held": "held by tag {holder}; retry after it releases",
    "quota_spent": "quota {limit} exhausted",
    "superseded": "version {version} superseded",
}


class TestOneRefusalTwoSurfaces(unittest.TestCase):
    def test_the_same_facts_render_differently_per_surface(self):
        """The defining behaviour: no surface inherits the other's vocabulary."""
        refused = REASONS.refuse("held", holder="nightly")
        self.assertIn("run `status`", rf.render(refused, INTERACTIVE))
        self.assertIn("retry after it releases", rf.render(refused, FEED))

    def test_the_api_surface_does_not_tell_a_machine_to_run_a_command(self):
        refused = REASONS.refuse("held", holder="nightly")
        self.assertNotIn("status", rf.render(refused, FEED))

    def test_the_facts_are_available_without_parsing_prose(self):
        """A regex over an error message must never become load-bearing."""
        refused = REASONS.refuse("held", holder="nightly")
        self.assertEqual(refused.fact("holder"), "nightly")
        self.assertEqual(refused.reason, "held")


class TestNoProseInTheRefusal(unittest.TestCase):
    def test_str_is_the_reason_and_the_facts_not_a_sentence(self):
        """Obviously not a sentence, so nothing is tempted to show it to a person."""
        refused = REASONS.refuse("held", holder="nightly")
        self.assertEqual(str(refused), "held(holder='nightly')")

    def test_facts_render_sorted_for_stability(self):
        refused = REASONS.refuse("held", holder="n", expires=5)
        self.assertEqual(str(refused), "held(expires=5, holder='n')")

    def test_a_refusal_with_no_facts_still_renders(self):
        refused = REASONS.refuse("quota_spent")
        self.assertEqual(str(refused), "quota_spent()")

    def test_it_is_an_exception_and_can_be_raised(self):
        with self.assertRaises(rf.Refused):
            raise REASONS.refuse("held", holder="nightly")


class TestClosedReasonSet(unittest.TestCase):
    def test_an_undeclared_reason_is_refused(self):
        """An open set is a message string in disguise."""
        with self.assertRaises(ValueError) as caught:
            REASONS.refuse("not_declared", holder="x")
        self.assertIn("not a declared reason", str(caught.exception))

    def test_the_declared_set_is_listed_in_the_error(self):
        with self.assertRaises(ValueError) as caught:
            REASONS.refuse("typo")
        self.assertIn("held", str(caught.exception))

    def test_an_empty_reason_set_is_refused(self):
        with self.assertRaises(ValueError):
            rf.Reasons([])

    def test_a_reason_with_a_space_is_refused(self):
        """Reason codes must be branchable and countable."""
        with self.assertRaises(ValueError):
            rf.Reasons(["is held by someone"])

    def test_the_codes_are_exposed_so_a_surface_can_be_exhaustive(self):
        self.assertEqual(REASONS.codes, frozenset({"held", "quota_spent", "superseded"}))
        self.assertEqual(set(INTERACTIVE), set(REASONS.codes))
        self.assertEqual(set(FEED), set(REASONS.codes))


class TestFactAccess(unittest.TestCase):
    def test_a_missing_fact_raises_rather_than_rendering_none(self):
        """A template silently rendering None reads as if it knew."""
        refused = REASONS.refuse("held", holder="nightly")
        with self.assertRaises(KeyError) as caught:
            refused.fact("expires")
        self.assertIn("holder", str(caught.exception))

    def test_a_refusal_with_no_facts_says_so(self):
        with self.assertRaises(KeyError) as caught:
            REASONS.refuse("held").fact("holder")
        self.assertIn("nothing", str(caught.exception))


class TestRendering(unittest.TestCase):
    def test_a_surface_with_no_wording_for_a_reason_raises(self):
        """It should fail in that surface's own tests, not fall back to a useless sentence."""
        partial = {"held": "held by {holder}"}
        with self.assertRaises(KeyError) as caught:
            rf.render(REASONS.refuse("quota_spent", limit=5), partial)
        self.assertIn("no wording for refusal", str(caught.exception))

    def test_a_template_naming_an_absent_fact_raises(self):
        bad = {"held": "held by {holder} until {expires}"}
        with self.assertRaises(KeyError) as caught:
            rf.render(REASONS.refuse("held", holder="nightly"), bad)
        self.assertIn("expires", str(caught.exception))
        self.assertIn("holder", str(caught.exception))

    def test_extra_facts_beyond_the_template_are_harmless(self):
        """A surface chooses what to say; carrying more facts than it uses is correct."""
        got = rf.render(REASONS.refuse("held", holder="n", expires=5), {"held": "held by {holder}"})
        self.assertEqual(got, "held by n")

    def test_a_surface_can_decline_to_show_a_sensitive_fact(self):
        """The holder is fine internally and not in a public response."""
        public = {"held": "this resource is busy; try again shortly"}
        got = rf.render(REASONS.refuse("held", holder="a.person@example.com"), public)
        self.assertNotIn("a.person@example.com", got)


class TestConstructionNotRaising(unittest.TestCase):
    def test_refuse_returns_rather_than_raises(self):
        """So the traceback is rooted at the caller's raise, where the refusal happened."""
        got = REASONS.refuse("held", holder="n")
        self.assertIsInstance(got, rf.Refused)


if __name__ == "__main__":
    unittest.main()
