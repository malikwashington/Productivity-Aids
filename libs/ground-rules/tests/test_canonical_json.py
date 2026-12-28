"""Tests for canonical_json.

The defining behaviour: `sort_keys=True` is not a fingerprint, so every ambiguity it leaves open is
resolved here — separators, ASCII escaping, integral floats (kept distinct unless asked), mixed key types, sets, and non-finite
values. A suite that hashed one tidy dict would pass against `json.dumps(obj, sort_keys=True)`.

    python3 -B -m unittest discover -s libs/ground-rules/tests -t libs/ground-rules
"""
from __future__ import annotations

import json
import unittest

import _libpath  # noqa: F401
from ground_rules import canonical as cj


class TestTheDefaultsThatBreakIt(unittest.TestCase):
    def test_separators_are_fixed(self):
        """A caller forgetting separators=(",",":") hashes the same object differently."""
        self.assertEqual(cj.encode({"a": 1, "b": 2}), b'{"a":1,"b":2}')

    def test_non_ascii_is_not_escaped(self):
        """ensure_ascii defaults to True, so one path emits \\u00e9 and another the byte."""
        self.assertEqual(cj.encode({"name": "José"}), '{"name":"José"}'.encode("utf-8"))

    def test_an_integral_float_equals_the_integer(self):
        """Only when asked: by default 1.0 and 1 differ (X1, Malik 2026-12-26)."""
        self.assertEqual(cj.digest({"n": 1.0}, unify_numbers=True), cj.digest({"n": 1}))

    def test_a_non_integral_float_is_kept(self):
        self.assertNotEqual(cj.digest({"n": 1.5}), cj.digest({"n": 1}))

    def test_mixed_key_types_do_not_raise(self):
        """sort_keys=True raises here, so the fingerprint function crashes on ordinary data."""
        with self.assertRaises(TypeError):
            json.dumps({1: "a", "b": 2}, sort_keys=True)
        self.assertEqual(cj.encode({1: "a", "b": 2}), b'{"1":"a","b":2}')

    def test_key_order_does_not_matter(self):
        self.assertEqual(cj.digest({"b": 2, "a": 1}), cj.digest({"a": 1, "b": 2}))

    def test_a_set_is_sorted_not_left_in_iteration_order(self):
        """A set's iteration order is hash-dependent, so the digest would change between runs."""
        self.assertEqual(cj.digest({"tags": {"b", "a"}}), cj.digest({"tags": {"a", "b"}}))

    def test_a_tuple_and_a_list_agree(self):
        self.assertEqual(cj.digest({"xs": (1, 2)}), cj.digest({"xs": [1, 2]}))

    def test_list_order_is_preserved(self):
        """Sorting a list would erase a real difference."""
        self.assertNotEqual(cj.digest([1, 2]), cj.digest([2, 1]))


class TestRefusals(unittest.TestCase):
    def test_nan_is_refused(self):
        """It serializes to a token no two readers agree about."""
        with self.assertRaises(cj.NotCanonical):
            cj.encode({"n": float("nan")})

    def test_infinity_is_refused(self):
        for value in (float("inf"), float("-inf")):
            with self.assertRaises(cj.NotCanonical):
                cj.encode({"n": value})

    def test_bytes_are_refused(self):
        with self.assertRaises(cj.NotCanonical) as caught:
            cj.encode({"blob": b"\x00"})
        self.assertIn("declared encoding", str(caught.exception))

    def test_an_arbitrary_object_is_refused(self):
        class Thing:
            pass

        with self.assertRaises(cj.NotCanonical):
            cj.encode({"x": Thing()})


class TestDefaultsAreOmitted(unittest.TestCase):
    def test_adding_a_defaulted_field_keeps_the_digest(self):
        """The defining behaviour for schema evolution: stored approvals stay valid."""
        defaults = {"enabled": True}
        before = cj.digest({"name": "x"}, defaults=defaults)
        after = cj.digest({"name": "x", "enabled": True}, defaults=defaults)
        self.assertEqual(before, after)

    def test_a_field_set_away_from_its_default_changes_the_digest(self):
        defaults = {"enabled": True}
        self.assertNotEqual(
            cj.digest({"name": "x"}, defaults=defaults),
            cj.digest({"name": "x", "enabled": False}, defaults=defaults),
        )

    def test_without_defaults_the_explicit_field_counts(self):
        self.assertNotEqual(cj.digest({"name": "x"}), cj.digest({"name": "x", "enabled": True}))

    def test_defaults_apply_to_the_top_level_only(self):
        """A nested default table is a schema, and a schema belongs in the caller."""
        defaults = {"enabled": True}
        nested = {"inner": {"enabled": True}}
        self.assertEqual(cj.canonical(nested, defaults=defaults), {"inner": {"enabled": True}})

    def test_defaults_on_a_non_mapping_are_ignored(self):
        self.assertEqual(cj.canonical([1, 2], defaults={"a": 1}), [1, 2])


class TestDigest(unittest.TestCase):
    def test_the_algorithm_travels_with_the_value(self):
        self.assertTrue(cj.digest({"a": 1}).startswith("sha256:"))

    def test_it_is_stable_across_calls(self):
        self.assertEqual(cj.digest({"a": [1, {"b": 2}]}), cj.digest({"a": [1, {"b": 2}]}))

    def test_booleans_are_not_integers_here(self):
        self.assertNotEqual(cj.digest({"x": True}), cj.digest({"x": 1}))

    def test_none_survives(self):
        self.assertEqual(cj.encode({"x": None}), b'{"x":null}')


if __name__ == "__main__":
    unittest.main()
