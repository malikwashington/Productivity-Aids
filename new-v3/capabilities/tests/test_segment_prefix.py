"""Tests for segment_prefix.

The defining behaviour: `billing` matches `billing.invoices` and NOT `billing_admin`, while still
matching the key `billing` itself. Both halves are needed — `startswith(prefix)` grants too much and
`startswith(prefix + sep)` excludes the prefix. A suite over one of them would pass against the bug.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import segment_prefix as sp  # noqa: E402


class TestWholeSegmentMatching(unittest.TestCase):
    def test_a_sibling_that_merely_starts_the_same_does_not_match(self):
        """The defining behaviour, and the direction that grants rather than denies."""
        for impostor in ("billing_admin.keys", "billingsandbox.data", "billing-archive"):
            self.assertFalse(sp.under(impostor, "billing"), impostor)

    def test_a_child_matches(self):
        self.assertTrue(sp.under("billing.invoices", "billing"))

    def test_a_deep_child_matches(self):
        self.assertTrue(sp.under("billing.invoices.2026.q1", "billing"))

    def test_the_prefix_itself_matches(self):
        """The usual attempted fix excludes this, so a rule about `billing` misses the key."""
        self.assertTrue(sp.under("billing", "billing"))

    def test_a_parent_does_not_match_its_child_prefix(self):
        self.assertFalse(sp.under("billing", "billing.invoices"))

    def test_an_unrelated_key_does_not_match(self):
        self.assertFalse(sp.under("shipping.rates", "billing"))

    def test_an_empty_prefix_matches_everything(self):
        self.assertTrue(sp.under("anything.at.all", ""))

    def test_a_trailing_delimiter_on_the_prefix_is_not_significant(self):
        """Half the callers write it and half do not."""
        self.assertTrue(sp.under("billing.invoices", "billing."))
        self.assertTrue(sp.under("billing", "billing."))

    def test_an_empty_delimiter_is_refused(self):
        with self.assertRaises(ValueError):
            sp.under("a", "b", sep="")


class TestOtherDelimiters(unittest.TestCase):
    def test_a_storage_prefix_uses_a_slash(self):
        self.assertTrue(sp.under("data/2026/file", "data", sep="/"))
        self.assertFalse(sp.under("database/x", "data", sep="/"))

    def test_a_scope_uses_a_colon(self):
        self.assertTrue(sp.under("read:billing", "read", sep=":"))
        self.assertFalse(sp.under("readonly:billing", "read", sep=":"))


class TestFilterUnder(unittest.TestCase):
    def test_it_keeps_only_matching_keys(self):
        keys = ["billing", "billing.a", "billing_admin", "shipping"]
        self.assertEqual(sp.filter_under(keys, "billing"), ["billing", "billing.a"])

    def test_order_is_preserved(self):
        """A precedence list or a pipeline sequence must not be silently reordered."""
        self.assertEqual(sp.filter_under(["billing.z", "billing.a"], "billing"),
                         ["billing.z", "billing.a"])

    def test_no_matches_gives_an_empty_list(self):
        self.assertEqual(sp.filter_under(["shipping"], "billing"), [])


class TestLongestMatch(unittest.TestCase):
    def test_the_most_specific_prefix_wins(self):
        """A rule on billing.invoices overrides one on billing."""
        got = sp.longest_match("billing.invoices.q1", ["billing", "billing.invoices"])
        self.assertEqual(got, "billing.invoices")

    def test_a_non_matching_prefix_is_ignored(self):
        got = sp.longest_match("billing.invoices", ["shipping", "billing"])
        self.assertEqual(got, "billing")

    def test_no_match_is_none(self):
        self.assertIsNone(sp.longest_match("shipping", ["billing"]))

    def test_an_impostor_prefix_never_wins(self):
        self.assertIsNone(sp.longest_match("billing_admin.k", ["billing", "billing.invoices"]))

    def test_no_prefixes_is_none(self):
        self.assertIsNone(sp.longest_match("a", []))


class TestCommonPrefix(unittest.TestCase):
    def test_it_is_segment_wise_not_character_wise(self):
        """Character-wise would claim billing.a and billingsandbox.b share `billing`."""
        self.assertEqual(sp.common_prefix(["billing.a", "billingsandbox.b"]), "")

    def test_a_shared_segment_is_found(self):
        self.assertEqual(sp.common_prefix(["billing.a.x", "billing.a.y"]), "billing.a")

    def test_a_single_key_is_its_own_prefix(self):
        self.assertEqual(sp.common_prefix(["billing.a"]), "billing.a")

    def test_no_keys_gives_empty(self):
        self.assertEqual(sp.common_prefix([]), "")

    def test_a_key_that_is_a_prefix_of_another_bounds_it(self):
        self.assertEqual(sp.common_prefix(["billing", "billing.a"]), "billing")

    def test_an_empty_delimiter_is_refused(self):
        with self.assertRaises(ValueError):
            sp.common_prefix(["a", "b"], sep="")


if __name__ == "__main__":
    unittest.main()
