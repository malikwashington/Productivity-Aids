"""Tests for qualified_name.

The defining behaviours: two aliases of one namespace compare equal, and an unresolvable prefix
raises instead of passing through. The second is the one that matters -- pass-through is the tolerant-
looking choice that turns every unregistered prefix into "the item is missing", which gets
investigated as a data problem for weeks.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import qualified_name as qn  # noqa: E402

# Two prefixes bound to the same namespace: the aliasing case.
PREFIXES = {
    "core": "https://example.com/ns/core/",
    "anchors": "https://example.com/ns/anchor/",
    "alt_anchor": "https://example.com/ns/anchor/",
    "other": "https://example.com/ns/other/",
}


class TestAliasesCompareEqual(unittest.TestCase):
    def test_two_prefixes_for_one_namespace_denote_the_same_thing(self):
        """The defining behaviour: the written forms differ, the things do not."""
        self.assertTrue(qn.same("anchors:Thing", "alt_anchor:Thing", PREFIXES))

    def test_different_namespaces_do_not(self):
        self.assertFalse(qn.same("core:Thing", "other:Thing", PREFIXES))

    def test_different_local_parts_do_not(self):
        self.assertFalse(qn.same("anchors:One", "alt_anchor:Two", PREFIXES))

    def test_expansion_is_the_comparison_key(self):
        self.assertEqual(
            qn.expand("alt_anchor:Thing", PREFIXES), "https://example.com/ns/anchor/Thing"
        )


class TestUnknownPrefixRaises(unittest.TestCase):
    def test_an_unregistered_prefix_raises_rather_than_passing_through(self):
        """The defining behaviour: a gap in the map must not become an item that matches nothing."""
        with self.assertRaises(qn.UnknownPrefix) as caught:
            qn.expand("missing:Thing", PREFIXES)
        self.assertEqual(caught.exception.prefix, "missing")

    def test_the_error_says_what_to_add(self):
        with self.assertRaises(qn.UnknownPrefix) as caught:
            qn.expand("typo:Thing", PREFIXES)
        self.assertIn("typo", str(caught.exception))
        self.assertIn("prefix map", str(caught.exception))

    def test_a_typo_surfaces_as_a_prefix_problem_not_a_non_match(self):
        """Otherwise the investigation goes looking for missing data."""
        with self.assertRaises(qn.UnknownPrefix):
            qn.same("anchros:Thing", "anchors:Thing", PREFIXES)

    def test_canonicalise_raises_on_the_first_bad_name(self):
        """One missing registration must not come back as a hundred absent items."""
        with self.assertRaises(qn.UnknownPrefix):
            qn.canonicalise(["core:A", "missing:B", "core:C"], PREFIXES)

    def test_it_is_a_key_error_so_existing_handlers_still_catch_it(self):
        with self.assertRaises(KeyError):
            qn.expand("missing:Thing", PREFIXES)


class TestBareNames(unittest.TestCase):
    def test_a_bare_name_is_not_given_a_namespace_by_default(self):
        """An implicit default is the same silent-absence bug with better manners."""
        self.assertEqual(qn.expand("Thing", PREFIXES), "Thing")

    def test_a_declared_default_is_applied(self):
        self.assertEqual(
            qn.expand("Thing", PREFIXES, default="https://example.com/ns/core/"),
            "https://example.com/ns/core/Thing",
        )

    def test_a_bare_name_and_a_prefixed_one_differ_without_a_default(self):
        self.assertFalse(qn.same("Thing", "core:Thing", PREFIXES))

    def test_they_match_once_the_default_is_declared(self):
        self.assertTrue(
            qn.same("Thing", "core:Thing", PREFIXES, default="https://example.com/ns/core/")
        )


class TestSplit(unittest.TestCase):
    def test_a_prefixed_name_splits(self):
        self.assertEqual(qn.split("core:Thing"), ("core", "Thing"))

    def test_a_bare_name_has_no_prefix(self):
        self.assertEqual(qn.split("Thing"), (None, "Thing"))

    def test_only_the_first_separator_splits(self):
        """A local part containing the separator survives intact."""
        self.assertEqual(qn.split("urn:x:y:z"), ("urn", "x:y:z"))

    def test_a_leading_separator_is_not_a_prefix(self):
        self.assertEqual(qn.split(":Thing"), (None, "Thing"))

    def test_a_custom_separator_works(self):
        self.assertEqual(qn.split("catalog.schema.table", separator="."), ("catalog", "schema.table"))


class TestCanonicalise(unittest.TestCase):
    def test_the_written_form_stays_as_the_key(self):
        """A report that can only speak in canonical form is accurate and unreadable."""
        got = qn.canonicalise(["anchors:A", "alt_anchor:B"], PREFIXES)
        self.assertEqual(sorted(got), ["alt_anchor:B", "anchors:A"])

    def test_aliased_names_map_to_one_namespace(self):
        got = qn.canonicalise(["anchors:A", "alt_anchor:A"], PREFIXES)
        self.assertEqual(len(set(got.values())), 1)

    def test_it_supports_the_missing_items_comparison(self):
        """The real use: expected vs present, compared on expansion, reported by written form."""
        expected = qn.canonicalise(["anchors:A", "anchors:B"], PREFIXES)
        present = set(qn.canonicalise(["alt_anchor:A"], PREFIXES).values())
        missing = [written for written, full in expected.items() if full not in present]
        self.assertEqual(missing, ["anchors:B"], "A matched across its alias; only B is missing")

    def test_an_empty_input_is_an_empty_map(self):
        self.assertEqual(qn.canonicalise([], PREFIXES), {})


class TestLocalPartIsNotNormalised(unittest.TestCase):
    def test_case_is_preserved(self):
        """Case significance differs per system; guessing would merge or split real things."""
        self.assertFalse(qn.same("core:thing", "core:Thing", PREFIXES))


if __name__ == "__main__":
    unittest.main()
