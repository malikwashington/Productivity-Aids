"""Tests for field_allowlist.

The defining behaviours: an identity field in caller-controlled input is rejected even when its value
matches the trusted channel (channel confers trust, not content), and a field accepted only for
protocol compatibility comes back recorded rather than silently dropped. A suite that only checked
the happy path would pass against `body.get(...)` with no screening at all.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import field_allowlist as fa  # noqa: E402

AUTHORIZED_EMAIL = "caller@example.com"


class TestIdentityInTheBodyIsRejected(unittest.TestCase):
    def test_an_identity_field_is_rejected(self):
        """The defining behaviour: the request fails before anyone can read the field."""
        with self.assertRaises(fa.RejectedFields) as caught:
            fa.screen({"workspace": "w", "email": "other@example.com"}, honoured=["workspace"])
        self.assertEqual(caught.exception.fields, ["email"])

    def test_rejection_does_not_depend_on_the_value_matching(self):
        """The channel confers trust, not the content. A matching value is still caller-chosen."""
        with self.assertRaises(fa.RejectedFields):
            fa.screen({"workspace": "w", "email": AUTHORIZED_EMAIL}, honoured=["workspace"])

    def test_a_token_field_is_rejected(self):
        with self.assertRaises(fa.RejectedFields) as caught:
            fa.screen({"id_token": "ey..."}, honoured=["workspace"])
        self.assertEqual(caught.exception.fields, ["id_token"])

    def test_every_rejected_name_is_reported_in_one_go(self):
        """So the caller fixes their request in one round trip rather than three."""
        with self.assertRaises(fa.RejectedFields) as caught:
            fa.screen({"sub": "x", "user_id": "y", "nonsense": "z"}, honoured=["workspace"])
        self.assertEqual(caught.exception.fields, ["nonsense", "sub", "user_id"])

    def test_the_error_names_fields_but_never_their_values(self):
        """Echoing names back is useful; echoing values back is not."""
        with self.assertRaises(fa.RejectedFields) as caught:
            fa.screen({"email": "secret@example.com"}, honoured=["workspace"])
        self.assertNotIn("secret@example.com", str(caught.exception))


class TestHonouringIdentityIsAProgrammingError(unittest.TestCase):
    def test_an_identity_field_in_the_allowlist_raises(self):
        """The dangerous refactor: someone adds 'email' to the allowlist to read it from the body."""
        with self.assertRaises(ValueError) as caught:
            fa.screen({}, honoured=["workspace", "email"])
        self.assertIn("trusted channel", str(caught.exception))

    def test_the_error_is_not_a_rejected_fields(self):
        """It is a defect in the handler, not a bad request, so it must not become a 400."""
        with self.assertRaises(ValueError) as caught:
            fa.screen({}, honoured=["sub"])
        self.assertNotIsInstance(caught.exception, fa.RejectedFields)

    def test_the_same_field_may_be_tolerated(self):
        """The documented escape: the wire format requires accepting it, so record and ignore it."""
        got = fa.screen({"email": "x@example.com"}, honoured=["workspace"], tolerated=["email"])
        self.assertEqual(got.honoured, {})
        self.assertEqual(got.requested, {"email": "x@example.com"})

    def test_a_field_cannot_be_both_honoured_and_tolerated(self):
        with self.assertRaises(ValueError) as caught:
            fa.screen({}, honoured=["scope"], tolerated=["scope"])
        self.assertIn("either acted on or recorded", str(caught.exception))


class TestToleratedFieldsAreRecorded(unittest.TestCase):
    def test_a_compatibility_field_comes_back_as_requested(self):
        """The defining behaviour: the divergence becomes a log line, not a support ticket."""
        got = fa.screen(
            {"grant_type": "exchange", "scope": "all", "client_id": "abc"},
            honoured=["grant_type"],
            tolerated=["scope", "client_id"],
        )
        self.assertEqual(got.honoured, {"grant_type": "exchange"})
        self.assertEqual(got.requested, {"scope": "all", "client_id": "abc"})

    def test_a_tolerated_field_never_reaches_honoured(self):
        got = fa.screen({"scope": "all"}, honoured=["workspace"], tolerated=["scope"])
        self.assertNotIn("scope", got.honoured)

    def test_absent_tolerated_fields_are_simply_absent(self):
        got = fa.screen({}, honoured=["workspace"], tolerated=["scope"])
        self.assertEqual(got.requested, {})


class TestHonouredFields(unittest.TestCase):
    def test_declared_fields_pass_through_unchanged(self):
        got = fa.screen({"workspace": "  W  "}, honoured=["workspace"])
        self.assertEqual(got.honoured, {"workspace": "  W  "}, "no coercion, no trimming")

    def test_an_absent_optional_field_is_not_invented(self):
        got = fa.screen({}, honoured=["workspace", "region"])
        self.assertEqual(got.honoured, {}, "no defaulting; absence stays absence")

    def test_an_empty_body_is_accepted(self):
        got = fa.screen({}, honoured=["workspace"])
        self.assertEqual((got.honoured, got.requested), ({}, {}))

    def test_an_empty_allowlist_rejects_everything(self):
        with self.assertRaises(fa.RejectedFields) as caught:
            fa.screen({"anything": 1}, honoured=[])
        self.assertIn("nothing", str(caught.exception))

    def test_falsy_values_are_preserved(self):
        got = fa.screen({"count": 0, "flag": False}, honoured=["count", "flag"])
        self.assertEqual(got.honoured, {"count": 0, "flag": False})


class TestIdentityFieldSet(unittest.TestCase):
    def test_the_usual_suspects_are_covered(self):
        for name in ("email", "sub", "user_id", "id_token", "groups", "is_admin", "on_behalf_of"):
            self.assertIn(name, fa.IDENTITY_FIELDS)

    def test_an_ordinary_parameter_is_not_identity(self):
        for name in ("workspace", "region", "grant_type", "limit"):
            self.assertNotIn(name, fa.IDENTITY_FIELDS)


if __name__ == "__main__":
    unittest.main()
