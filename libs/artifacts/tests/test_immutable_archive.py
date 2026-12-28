"""Tests for immutable_archive.

The defining behaviours: the same name with different bytes is refused, and the same name with identical
bytes is a silent no-op. The second matters as much as the first — failing an idempotent retry is what
makes teams disable the check, after which the first protection is gone too.

    python3 -B -m unittest discover -s libs/artifacts/tests -t libs/artifacts
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from artifacts import immutable_archive as ia
from ground_rules.canonical import bytes_digest as digest_of
from ground_rules.errors import EmptyInput, InputError, LoneString, Unsatisfied

NAME = "thing-1.4.2.tar.gz"
DATA = b"original bytes"
OTHER = b"different bytes"


def store(**held):
    return lambda name: held.get(name)


class TestRepublishIsRefused(unittest.TestCase):
    def test_the_same_name_with_different_bytes_raises(self):
        """The defining behaviour: that filename is the consumer's cache key."""
        with self.assertRaises(ia.AlreadyPublished) as caught:
            ia.check(NAME, OTHER, existing_digest=store(**{NAME: digest_of(DATA)}))
        self.assertEqual(caught.exception.name, NAME)

    def test_the_error_carries_digests_not_bytes(self):
        """An error message is not a place to put an artifact."""
        with self.assertRaises(ia.AlreadyPublished) as caught:
            ia.check(NAME, OTHER, existing_digest=store(**{NAME: digest_of(DATA)}))
        self.assertIn("sha256:", caught.exception.existing)
        self.assertNotIn("original bytes", str(caught.exception))

    def test_the_error_says_what_to_do(self):
        with self.assertRaises(ia.AlreadyPublished) as caught:
            ia.check(NAME, OTHER, existing_digest=store(**{NAME: digest_of(DATA)}))
        self.assertIn("publish a new version", str(caught.exception))


class TestIdempotentRetryIsSilent(unittest.TestCase):
    def test_the_same_bytes_under_the_same_name_skip(self):
        """The defining behaviour: failing this is what makes the check get disabled."""
        got = ia.check(NAME, DATA, existing_digest=store(**{NAME: digest_of(DATA)}))
        self.assertEqual(got.action, ia.SKIP)
        self.assertIn("identical content", got.reason)

    def test_a_skip_is_not_an_error(self):
        got = ia.check(NAME, DATA, existing_digest=store(**{NAME: digest_of(DATA)}))
        self.assertEqual(got.name, NAME)
        self.assertEqual(got.digest, digest_of(DATA))


class TestFreeName(unittest.TestCase):
    def test_an_unused_name_is_written(self):
        got = ia.check(NAME, DATA, existing_digest=store())
        self.assertEqual(got.action, ia.WRITE)
        self.assertIn("free", got.reason)

    def test_the_decision_carries_the_incoming_digest(self):
        got = ia.check(NAME, DATA, existing_digest=store())
        self.assertEqual(got.digest, digest_of(DATA))


class TestExplicitReplacement(unittest.TestCase):
    def test_a_named_allowance_permits_the_overwrite(self):
        got = ia.check(
            NAME,
            OTHER,
            existing_digest=store(**{NAME: digest_of(DATA)}),
            allow_replace=[NAME],
        )
        self.assertEqual(got.action, ia.WRITE)

    def test_the_reason_records_what_was_replaced(self):
        got = ia.check(
            NAME,
            OTHER,
            existing_digest=store(**{NAME: digest_of(DATA)}),
            allow_replace=[NAME],
        )
        self.assertIn(digest_of(DATA), got.reason)
        self.assertIn("invalidate their caches", got.reason)

    def test_an_allowance_for_another_name_does_not_apply(self):
        """Per-name on purpose: a boolean flag gets set once and never unset."""
        with self.assertRaises(ia.AlreadyPublished):
            ia.check(
                NAME,
                OTHER,
                existing_digest=store(**{NAME: digest_of(DATA)}),
                allow_replace=["some-other-artifact"],
            )


class TestDigest(unittest.TestCase):
    def test_the_algorithm_travels_with_the_value(self):
        self.assertTrue(digest_of(DATA).startswith("sha256:"))

    def test_identical_bytes_give_identical_digests(self):
        self.assertEqual(digest_of(b"x"), digest_of(b"x"))

    def test_text_is_refused(self):
        """Hashing decoded text makes the digest depend on an encoding nobody recorded."""
        with self.assertRaises(InputError):
            ia.check(NAME, "text", existing_digest=store())

    def test_bytearray_is_accepted(self):
        got = ia.check(NAME, bytearray(DATA), existing_digest=store())
        self.assertEqual(got.digest, digest_of(DATA))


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


class TestBadInput(unittest.TestCase):
    def test_b2_D28_every_bad_data_value_is_an_input_error(self):
        for bad in ("text", None, 3, ["x"], {"a": 1}):
            with self.subTest(data=bad):
                with self.assertRaises(InputError):
                    ia.check(NAME, bad, existing_digest=store())

    def test_empty_data_is_never_written(self):
        """An artifact of no bytes is a failed build, and must not read as a permissive WRITE."""
        with self.assertRaises(EmptyInput):
            ia.check(NAME, b"", existing_digest=store())

    def test_a_lone_string_allow_replace_is_refused(self):
        """"thing" in "something" would otherwise allow the wrong artifact to be replaced."""
        with self.assertRaises(LoneString):
            ia.check("t", OTHER, existing_digest=store(t=digest_of(DATA)), allow_replace="thing")

    def test_a_non_string_name_is_refused(self):
        for bad in (None, 3, ["a"]):
            with self.subTest(name=bad):
                with self.assertRaises(InputError):
                    ia.check(bad, DATA, existing_digest=store())

    def test_allow_replace_holds_names(self):
        with self.assertRaises(InputError):
            ia.check(NAME, OTHER, existing_digest=store(**{NAME: digest_of(DATA)}), allow_replace=[3])

    def test_an_existing_digest_that_cannot_be_called_is_refused(self):
        with self.assertRaises(InputError):
            ia.check(NAME, DATA, existing_digest=None)

    def test_already_published_is_unsatisfied_with_the_fail_verdict(self):
        with self.assertRaises(Unsatisfied) as caught:
            ia.check(NAME, OTHER, existing_digest=store(**{NAME: digest_of(DATA)}))
        self.assertEqual(caught.exception.verdict, "fail")
        self.assertIsInstance(caught.exception, ia.AlreadyPublished)

    def test_both_actions_are_permissive_and_nothing_else_is(self):
        self.assertEqual(ia.PERMISSIVE, frozenset({ia.WRITE, ia.SKIP}))

    def test_digest_of_is_replaced_by_the_shared_one(self):
        self.assertFalse(hasattr(ia, "digest_of"))


class TestGoldenFromTheOldCode(unittest.TestCase):
    def test_the_digest_a_decision_carries_is_what_the_old_digest_of_gave(self):
        """Recorded from new-v3 at 6d1ae48: digest_of(b"original bytes")."""
        got = ia.check(NAME, DATA, existing_digest=store())
        self.assertEqual(got.digest, "sha256:52c3935626c104b2cbc9031291a1c4d56614c38f52072a361d658a58a9c48698")


if __name__ == "__main__":
    unittest.main()
