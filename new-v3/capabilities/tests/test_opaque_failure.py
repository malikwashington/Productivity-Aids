"""Tests for opaque_failure.

The defining behaviours: the raised exception must not carry the original one (whose own message
holds the identifier), and the leak check must catch a percent-encoded identifier, because that is
the form an address takes inside a URL. A suite that only checked the plain form would pass against
a capability gutted to a substring search -- and let every URL-shaped leak through.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import opaque_failure as of  # noqa: E402

PERSON = "a.person@example.com"
SHAPE = "/people/{person}"


class Retryable(Exception):
    pass


class TestCauseChainIsSevered(unittest.TestCase):
    def test_the_original_exception_is_not_attached(self):
        """The defining behaviour: the dirty exception is gone, not merely unprinted.

        `raise ... from None` alone leaves it reachable on __context__, where a reporter that walks
        the chain rather than formatting it still finds the identifier.
        """
        try:
            try:
                raise RuntimeError(f"GET https://example.com/people/{PERSON} failed")
            except RuntimeError:
                of.clean_raise(Retryable, SHAPE, "network error")
        except Retryable as exc:
            self.assertIsNone(exc.__cause__)
            self.assertIsNone(exc.__context__, "__context__ must be cleared, not just suppressed")
            self.assertTrue(exc.__suppress_context__)
        else:  # pragma: no cover - the raise above always fires
            self.fail("clean_raise did not raise")

    def test_the_identifier_is_absent_from_the_formatted_traceback(self):
        import traceback

        try:
            try:
                raise RuntimeError(f"GET https://example.com/people/{PERSON} failed")
            except RuntimeError:
                of.clean_raise(Retryable, SHAPE, "network error")
        except Retryable as exc:
            rendered = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            of.free_of(rendered, [PERSON])  # must not raise
        else:  # pragma: no cover
            self.fail("clean_raise did not raise")

    def test_the_raised_message_names_the_shape_not_the_value(self):
        try:
            try:
                raise RuntimeError(f"https://example.com/people/{PERSON}")
            except RuntimeError:
                of.clean_raise(Retryable, SHAPE, "status 500")
        except Retryable as exc:
            self.assertEqual(str(exc), "/people/{person}: status 500")
            of.free_of(str(exc), [PERSON])  # must not raise

    def test_the_callers_exception_class_is_preserved(self):
        """A retryable/permanent split is the caller's and must not be flattened."""
        with self.assertRaises(Retryable):
            of.clean_raise(Retryable, SHAPE, "whatever")

    def test_empty_shape_is_rejected(self):
        with self.assertRaises(ValueError):
            of.clean_raise(Retryable, "", "reason")


class TestEncodedFormsAreCaught(unittest.TestCase):
    def test_percent_encoded_address_is_caught(self):
        """The defining behaviour: an address in a URL path arrives as %40, not @."""
        message = "GET https://example.com/people/a.person%40example.com failed"
        with self.assertRaises(of.LeakedIdentifier):
            of.free_of(message, [PERSON])

    def test_encoded_slash_is_caught(self):
        with self.assertRaises(of.LeakedIdentifier):
            of.free_of("path=catalog%2Fschema%2Ftable", ["catalog/schema/table"])

    def test_case_differences_are_caught(self):
        with self.assertRaises(of.LeakedIdentifier):
            of.free_of("failed for A.PERSON@EXAMPLE.COM", [PERSON])


class TestTheReportDoesNotLeakEither(unittest.TestCase):
    def test_the_exception_text_never_contains_the_value(self):
        """This error is logged by the same machinery as the message it guards."""
        try:
            of.free_of(f"failed for {PERSON}", [PERSON])
        except of.LeakedIdentifier as exc:
            self.assertNotIn(PERSON, str(exc))
            self.assertIn("value #0", str(exc))
        else:  # pragma: no cover
            self.fail("free_of did not raise")

    def test_labels_name_the_field_not_the_value(self):
        try:
            of.free_of(f"failed for {PERSON}", [PERSON], labels={PERSON: "person"})
        except of.LeakedIdentifier as exc:
            self.assertIn("person", str(exc))
            self.assertNotIn(PERSON, str(exc))
        else:  # pragma: no cover
            self.fail("free_of did not raise")

    def test_every_leaked_value_is_counted(self):
        try:
            of.free_of(f"{PERSON} and 12345", [PERSON, "12345"])
        except of.LeakedIdentifier as exc:
            self.assertIn("2 identifier(s)", str(exc))
        else:  # pragma: no cover
            self.fail("free_of did not raise")


class TestCleanTextPassesThrough(unittest.TestCase):
    def test_a_clean_message_is_returned_unchanged(self):
        message = "/people/{person}: network error"
        self.assertEqual(of.free_of(message, [PERSON, "12345"]), message)

    def test_empty_values_are_skipped(self):
        """An empty needle matches every string and would make this useless."""
        self.assertEqual(of.free_of("anything", ["", "   ", None]), "anything")

    def test_no_values_is_not_an_error(self):
        self.assertEqual(of.free_of("anything", []), "anything")

    def test_unhashable_value_with_labels_falls_back_to_the_index(self):
        with self.assertRaises(of.LeakedIdentifier) as caught:
            of.free_of("contains [1, 2]", [[1, 2]], labels={"x": "y"})
        self.assertIn("value #0", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
