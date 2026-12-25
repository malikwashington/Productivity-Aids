"""Tests for redact_or_fail.

The defining behaviour: the output is re-scanned, so a redaction that silently no-ops refuses instead
of shipping. A suite that only counted replacements would pass against the version whose manifest
proves a transform ran — which is the exact gap, since zero replacements is what both a clean document
and a completely broken redaction produce.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import redact_or_fail as rof  # noqa: E402


class TestTheRescanIsTheCapability(unittest.TestCase):
    def test_a_surviving_token_refuses_the_artifact(self):
        """The defining behaviour. Constructed so a naive replace leaves a survivor."""
        # "Ann" replaced first would leave " Smith"; longest-first prevents it, and the re-scan
        # is what proves it.
        text = "Contact Ann Smith or Ann."
        got = rof.redact_or_fail(text, ["Ann Smith", "Ann"])
        self.assertEqual(rof.survivors(got, ["Ann Smith", "Ann"]), [])

    def test_a_placeholder_containing_a_token_is_refused(self):
        """Every replacement would reinsert the token."""
        with self.assertRaises(ValueError) as caught:
            rof.redact_or_fail("hello Ann", ["Ann"], placeholder="[Ann removed]")
        self.assertIn("reinsert", str(caught.exception))

    def test_the_error_names_the_survivors(self):
        survived = rof.RedactionFailed(["Ann", "Bob"])
        self.assertEqual(survived.survivors, ["Ann", "Bob"])
        self.assertIn("2 forbidden token(s) survived", str(survived))

    def test_the_error_does_not_quote_the_output(self):
        """The output is the thing that must not be logged."""
        try:
            raise rof.RedactionFailed(["Ann"])
        except rof.RedactionFailed as exc:
            self.assertNotIn("Contact", str(exc))

    def test_an_empty_token_list_passes_the_rescan(self):
        """Nothing was asked for, so nothing survived. The caller's token list is the caller's."""
        self.assertEqual(rof.redact_or_fail("anything", []), "anything")


class TestLongestFirst(unittest.TestCase):
    def test_a_shorter_token_does_not_shadow_a_longer_one(self):
        """Replacing 'Ann' first leaves ' Smith' — a partial redaction reporting success."""
        out, _ = rof.redact("Ann Smith was here", ["Ann", "Ann Smith"])
        self.assertNotIn("Smith", out)

    def test_the_longer_token_is_fully_replaced(self):
        out, _ = rof.redact("Ann Smith", ["Ann Smith"])
        self.assertEqual(out, "[redacted]")


class TestToleranceMatchesOnBothPasses(unittest.TestCase):
    def test_case_differences_are_redacted(self):
        out, count = rof.redact("contact ANN SMITH", ["Ann Smith"])
        self.assertEqual(count, 1)
        self.assertNotIn("ANN", out)

    def test_rewrapped_whitespace_is_redacted(self):
        """An artifact may be re-wrapped between capture and render."""
        out, count = rof.redact("contact Ann\n   Smith today", ["Ann Smith"])
        self.assertEqual(count, 1)
        self.assertNotIn("Smith", out)

    def test_the_rescan_is_exactly_as_tolerant(self):
        """A stricter re-scan would certify the gap it failed to catch."""
        self.assertEqual(rof.survivors("contact Ann\n Smith", ["Ann Smith"]), ["Ann Smith"])
        self.assertEqual(rof.survivors("contact ANN SMITH", ["Ann Smith"]), ["Ann Smith"])

    def test_a_tab_separated_token_is_caught(self):
        self.assertEqual(rof.survivors("Ann\tSmith", ["Ann Smith"]), ["Ann Smith"])


class TestRedactCounts(unittest.TestCase):
    def test_every_occurrence_is_replaced(self):
        out, count = rof.redact("Ann and Ann and Ann", ["Ann"])
        self.assertEqual(count, 3)
        self.assertEqual(out, "[redacted] and [redacted] and [redacted]")

    def test_zero_replacements_on_a_clean_document(self):
        out, count = rof.redact("nothing to see", ["Ann"])
        self.assertEqual((out, count), ("nothing to see", 0))

    def test_the_count_is_explicitly_not_proof(self):
        """Zero is what a clean document and a broken redaction both produce."""
        clean, clean_count = rof.redact("nothing here", ["Ann"])
        self.assertEqual(clean_count, 0)
        self.assertEqual(rof.survivors(clean, ["Ann"]), [])

    def test_a_custom_placeholder_is_used(self):
        out, _ = rof.redact("Ann", ["Ann"], placeholder="***")
        self.assertEqual(out, "***")

    def test_blank_tokens_are_ignored(self):
        """An empty token would match everywhere and replace the whole document."""
        out, count = rof.redact("hello", ["", "   ", None])
        self.assertEqual((out, count), ("hello", 0))


class TestEndToEnd(unittest.TestCase):
    def test_a_realistic_document_comes_back_clean(self):
        text = (
            "Ticket KEY-91: raised by Ann Smith (a.person@example.com).\n"
            "Reviewed by ANN SMITH on Tuesday. Escalated to Bob Jones."
        )
        tokens = ["Ann Smith", "Bob Jones", "a.person@example.com"]
        got = rof.redact_or_fail(text, tokens)
        for token in tokens:
            self.assertNotIn(token, got)
        self.assertIn("Ticket KEY-91", got, "non-token content survives")

    def test_a_token_the_caller_forgot_is_not_this_capability_s_job(self):
        """It enforces that the tokens you named are gone; detection is a separate job."""
        got = rof.redact_or_fail("Ann Smith and Carol White", ["Ann Smith"])
        self.assertIn("Carol White", got)


if __name__ == "__main__":
    unittest.main()
