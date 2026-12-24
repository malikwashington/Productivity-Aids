"""Tests for spec_loader.

The defining behaviours: NaN and Infinity are refused AT THE PARSE BOUNDARY (afterwards they are
ordinary floats), and a key the author set that the consumer never reads is a finding — the inert
setting, which almost nothing checks.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import spec_loader as sl  # noqa: E402

KNOWN = ["threshold", "enabled", "label"]


class TestNonFiniteRefusedAtTheBoundary(unittest.TestCase):
    def test_infinity_is_refused(self):
        """A threshold of Infinity makes every comparison silently false."""
        with self.assertRaises(sl.SpecError) as caught:
            sl.load("rule", '{"id": "rule", "threshold": Infinity}', known=KNOWN)
        self.assertIn("Infinity", str(caught.exception))

    def test_nan_is_refused(self):
        with self.assertRaises(sl.SpecError):
            sl.load("rule", '{"id": "rule", "threshold": NaN}', known=KNOWN)

    def test_negative_infinity_is_refused(self):
        with self.assertRaises(sl.SpecError):
            sl.load("rule", '{"id": "rule", "threshold": -Infinity}', known=KNOWN)

    def test_parse_strict_refuses_them_directly(self):
        with self.assertRaises(ValueError):
            sl.parse_strict("NaN")

    def test_ordinary_numbers_parse(self):
        self.assertEqual(sl.parse_strict('{"a": 1.5}'), {"a": 1.5})


class TestIdEqualsFileStem(unittest.TestCase):
    def test_a_mismatched_id_is_refused(self):
        """Two names would circulate, and a lookup by either succeeds somewhere."""
        with self.assertRaises(sl.SpecError) as caught:
            sl.load("orders", '{"id": "order"}', known=KNOWN)
        self.assertIn("two names would circulate", str(caught.exception))

    def test_a_matching_id_loads(self):
        got = sl.load("orders", '{"id": "orders"}', known=KNOWN)
        self.assertEqual(got["id"], "orders")

    def test_a_missing_id_is_refused(self):
        with self.assertRaises(sl.SpecError) as caught:
            sl.load("orders", "{}", known=KNOWN)
        self.assertIn("cannot be its own index", str(caught.exception))


class TestDuplicateIds(unittest.TestCase):
    def test_a_duplicate_is_refused(self):
        """Which file wins depends on directory order, which differs between filesystems."""
        with self.assertRaises(sl.SpecError) as caught:
            sl.load_all(
                [("a", '{"id": "a"}'), ("a", '{"id": "a"}')], known=KNOWN
            )
        self.assertIn("duplicate id", str(caught.exception))

    def test_distinct_ids_load(self):
        got = sl.load_all([("a", '{"id": "a"}'), ("b", '{"id": "b"}')], known=KNOWN)
        self.assertEqual(sorted(got), ["a", "b"])


class TestInertSettings(unittest.TestCase):
    def test_a_key_the_consumer_never_reads_is_refused(self):
        """The defining behaviour: the author believes something is configured; nothing is listening."""
        with self.assertRaises(sl.SpecError) as caught:
            sl.load(
                "rule",
                '{"id": "rule", "threshold": 5, "label": "x"}',
                known=KNOWN,
                consumed=["threshold"],
            )
        self.assertIn("never read by the consumer", str(caught.exception))
        self.assertIn("label", str(caught.exception))

    def test_a_consumed_key_is_fine(self):
        got = sl.load(
            "rule", '{"id": "rule", "threshold": 5}', known=KNOWN, consumed=["threshold"]
        )
        self.assertEqual(got["threshold"], 5)

    def test_omitting_consumed_skips_the_check(self):
        got = sl.load("rule", '{"id": "rule", "label": "x"}', known=KNOWN)
        self.assertEqual(got["label"], "x")

    def test_the_message_names_declared_but_unread_keys_too(self):
        with self.assertRaises(sl.SpecError) as caught:
            sl.load(
                "rule", '{"id": "rule", "label": "x"}', known=KNOWN, consumed=["threshold"]
            )
        self.assertIn("unread declared keys", str(caught.exception))


class TestUnknownAndRequired(unittest.TestCase):
    def test_an_unknown_key_is_refused(self):
        with self.assertRaises(sl.SpecError) as caught:
            sl.load("rule", '{"id": "rule", "mystery": 1}', known=KNOWN)
        self.assertIn("unknown key", str(caught.exception))

    def test_a_missing_required_key_is_refused(self):
        with self.assertRaises(sl.SpecError) as caught:
            sl.load("rule", '{"id": "rule"}', known=KNOWN, required=["threshold"])
        self.assertIn("missing required", str(caught.exception))

    def test_id_is_always_a_known_key(self):
        self.assertEqual(sl.load("r", '{"id": "r"}', known=[])["id"], "r")

    def test_a_non_object_spec_is_refused(self):
        with self.assertRaises(sl.SpecError) as caught:
            sl.load("rule", "[1, 2]", known=KNOWN)
        self.assertIn("must be an object", str(caught.exception))

    def test_malformed_json_is_a_spec_error_not_a_crash(self):
        with self.assertRaises(sl.SpecError):
            sl.load("rule", "{not json", known=KNOWN)


class TestBatchReporting(unittest.TestCase):
    def test_every_fault_is_reported_in_one_run(self):
        """One run reports every structural fault rather than the first."""
        with self.assertRaises(sl.SpecError) as caught:
            sl.load_all(
                [("a", '{"id": "wrong"}'), ("b", '{"id": "b", "mystery": 1}')], known=KNOWN
            )
        text = str(caught.exception)
        self.assertIn("2 problem(s)", text)
        self.assertIn("a:", text)
        self.assertIn("b:", text)

    def test_a_clean_batch_loads(self):
        got = sl.load_all(
            [("a", '{"id": "a", "threshold": 1}'), ("b", '{"id": "b", "threshold": 2}')],
            known=KNOWN,
        )
        self.assertEqual(got["a"]["threshold"], 1)

    def test_an_empty_batch_is_empty(self):
        self.assertEqual(sl.load_all([], known=KNOWN), {})


if __name__ == "__main__":
    unittest.main()
