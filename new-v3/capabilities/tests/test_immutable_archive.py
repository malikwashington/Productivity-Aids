"""Tests for immutable_archive.

The defining behaviours: the same name with different bytes is refused, and the same name with identical
bytes is a silent no-op. The second matters as much as the first — failing an idempotent retry is what
makes teams disable the check, after which the first protection is gone too.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import immutable_archive as ia  # noqa: E402

NAME = "thing-1.4.2.tar.gz"
DATA = b"original bytes"
OTHER = b"different bytes"


def store(**held):
    return lambda name: held.get(name)


class TestRepublishIsRefused(unittest.TestCase):
    def test_the_same_name_with_different_bytes_raises(self):
        """The defining behaviour: that filename is the consumer's cache key."""
        with self.assertRaises(ia.AlreadyPublished) as caught:
            ia.check(NAME, OTHER, existing_digest=store(**{NAME: ia.digest_of(DATA)}))
        self.assertEqual(caught.exception.name, NAME)

    def test_the_error_carries_digests_not_bytes(self):
        """An error message is not a place to put an artifact."""
        with self.assertRaises(ia.AlreadyPublished) as caught:
            ia.check(NAME, OTHER, existing_digest=store(**{NAME: ia.digest_of(DATA)}))
        self.assertIn("sha256:", caught.exception.existing)
        self.assertNotIn("original bytes", str(caught.exception))

    def test_the_error_says_what_to_do(self):
        with self.assertRaises(ia.AlreadyPublished) as caught:
            ia.check(NAME, OTHER, existing_digest=store(**{NAME: ia.digest_of(DATA)}))
        self.assertIn("publish a new version", str(caught.exception))


class TestIdempotentRetryIsSilent(unittest.TestCase):
    def test_the_same_bytes_under_the_same_name_skip(self):
        """The defining behaviour: failing this is what makes the check get disabled."""
        got = ia.check(NAME, DATA, existing_digest=store(**{NAME: ia.digest_of(DATA)}))
        self.assertEqual(got.action, ia.SKIP)
        self.assertIn("identical content", got.reason)

    def test_a_skip_is_not_an_error(self):
        got = ia.check(NAME, DATA, existing_digest=store(**{NAME: ia.digest_of(DATA)}))
        self.assertEqual(got.name, NAME)
        self.assertEqual(got.digest, ia.digest_of(DATA))


class TestFreeName(unittest.TestCase):
    def test_an_unused_name_is_written(self):
        got = ia.check(NAME, DATA, existing_digest=store())
        self.assertEqual(got.action, ia.WRITE)
        self.assertIn("free", got.reason)

    def test_the_decision_carries_the_incoming_digest(self):
        got = ia.check(NAME, DATA, existing_digest=store())
        self.assertEqual(got.digest, ia.digest_of(DATA))


class TestExplicitReplacement(unittest.TestCase):
    def test_a_named_allowance_permits_the_overwrite(self):
        got = ia.check(
            NAME,
            OTHER,
            existing_digest=store(**{NAME: ia.digest_of(DATA)}),
            allow_replace=[NAME],
        )
        self.assertEqual(got.action, ia.WRITE)

    def test_the_reason_records_what_was_replaced(self):
        got = ia.check(
            NAME,
            OTHER,
            existing_digest=store(**{NAME: ia.digest_of(DATA)}),
            allow_replace=[NAME],
        )
        self.assertIn(ia.digest_of(DATA), got.reason)
        self.assertIn("invalidate their caches", got.reason)

    def test_an_allowance_for_another_name_does_not_apply(self):
        """Per-name on purpose: a boolean flag gets set once and never unset."""
        with self.assertRaises(ia.AlreadyPublished):
            ia.check(
                NAME,
                OTHER,
                existing_digest=store(**{NAME: ia.digest_of(DATA)}),
                allow_replace=["some-other-artifact"],
            )


class TestDigest(unittest.TestCase):
    def test_the_algorithm_travels_with_the_value(self):
        self.assertTrue(ia.digest_of(DATA).startswith("sha256:"))

    def test_identical_bytes_give_identical_digests(self):
        self.assertEqual(ia.digest_of(b"x"), ia.digest_of(b"x"))

    def test_text_is_refused(self):
        """Hashing decoded text makes the digest depend on an encoding nobody recorded."""
        with self.assertRaises(TypeError):
            ia.digest_of("text")

    def test_bytearray_is_accepted(self):
        self.assertEqual(ia.digest_of(bytearray(b"x")), ia.digest_of(b"x"))


class TestArgumentGuards(unittest.TestCase):
    def test_an_empty_name_is_refused(self):
        with self.assertRaises(ValueError):
            ia.check("  ", DATA, existing_digest=store())

    def test_the_store_is_consulted_once_per_check(self):
        calls = []

        def counting(name):
            calls.append(name)
            return None

        ia.check(NAME, DATA, existing_digest=counting)
        self.assertEqual(calls, [NAME])


class TestScenario(unittest.TestCase):
    def test_a_partial_write_retry_then_a_real_change(self):
        held = {}

        first = ia.check(NAME, DATA, existing_digest=lambda n: held.get(n))
        self.assertEqual(first.action, ia.WRITE)
        held[NAME] = first.digest

        retry = ia.check(NAME, DATA, existing_digest=lambda n: held.get(n))
        self.assertEqual(retry.action, ia.SKIP, "the retry is normal and must not fail")

        with self.assertRaises(ia.AlreadyPublished):
            ia.check(NAME, OTHER, existing_digest=lambda n: held.get(n))


if __name__ == "__main__":
    unittest.main()
