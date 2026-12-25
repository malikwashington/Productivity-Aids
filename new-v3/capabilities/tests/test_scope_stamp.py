"""Tests for scope_stamp.

The defining behaviours: a narrowed run cannot claim completeness over the population it did not
cover, and narrowing a wider dimension also forfeits the claim on narrower ones. A suite that only
checked the label would pass against a capability that lets a one-schema debug run report 100% estate
coverage -- which is the bug, and the reason the label exists at all.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scope_stamp as ss  # noqa: E402

DIMENSIONS = ("estate", "catalog", "schema")


def scope(catalog=None, schema=None):
    return ss.Scope({"estate": None, "catalog": catalog, "schema": schema})


class TestCompletenessClaimsAreRefused(unittest.TestCase):
    def test_a_narrowed_run_cannot_claim_the_whole_estate(self):
        """The defining behaviour: the claim nobody checks by hand must fail where it is made."""
        with self.assertRaises(ss.ScopeTooNarrow) as caught:
            scope(catalog=["sales"]).claim_complete_over("estate")
        self.assertIn("narrow the claim or widen the run", str(caught.exception))

    def test_a_full_run_can(self):
        self.assertIsNone(scope().claim_complete_over("estate"))
        self.assertIsNone(scope().claim_complete_over("schema"))

    def test_a_catalog_scoped_run_may_still_speak_for_what_is_inside_it(self):
        """Grain `catalog` covers every schema in the given catalog -- the filters qualify it."""
        narrowed = scope(catalog=["sales"])
        self.assertTrue(narrowed.covers("schema"))
        self.assertIsNone(narrowed.claim_complete_over("schema"))
        self.assertEqual(narrowed.stamp()["scope_filters"], {"catalog": ["sales"]})

    def test_a_schema_scoped_run_forfeits_both_wider_claims(self):
        narrowed = scope(schema=["public"])
        self.assertFalse(narrowed.covers("estate"))
        self.assertFalse(narrowed.covers("catalog"))
        self.assertTrue(narrowed.covers("schema"))
        for wider in ("estate", "catalog"):
            with self.assertRaises(ss.ScopeTooNarrow):
                narrowed.claim_complete_over(wider)

    def test_the_error_names_what_the_run_actually_covered(self):
        with self.assertRaises(ss.ScopeTooNarrow) as caught:
            scope(catalog=["sales"]).claim_complete_over("estate")
        self.assertIn("sales", str(caught.exception))
        self.assertIn("catalog", str(caught.exception))


class TestLabel(unittest.TestCase):
    def test_the_label_is_the_narrowest_dimension_applied(self):
        self.assertEqual(scope(catalog=["sales"]).label, "catalog")
        self.assertEqual(scope(catalog=["sales"], schema=["public"]).label, "schema")

    def test_an_unnarrowed_run_is_labelled_with_the_widest_dimension(self):
        """A positive statement of grain, not an absence a consumer has to interpret."""
        self.assertEqual(scope().label, "estate")

    def test_an_empty_list_is_the_same_as_all(self):
        self.assertEqual(scope(catalog=[]).label, "estate")
        self.assertFalse(scope(catalog=[]).narrowed)

    def test_narrowed_reports_truthfully(self):
        self.assertFalse(scope().narrowed)
        self.assertTrue(scope(catalog=["sales"]).narrowed)


class TestStamp(unittest.TestCase):
    def test_the_stamp_carries_the_grain_and_the_filters(self):
        got = scope(catalog=["sales"]).stamp()
        self.assertEqual(got, {"scope": "catalog", "scope_filters": {"catalog": ["sales"]}})

    def test_a_full_run_stamps_an_empty_filter_set(self):
        self.assertEqual(scope().stamp(), {"scope": "estate", "scope_filters": {}})

    def test_two_runs_at_one_grain_over_different_values_are_distinguishable(self):
        """A consumer combining them needs to be able to tell."""
        left = scope(catalog=["sales"]).stamp()
        right = scope(catalog=["finance"]).stamp()
        self.assertEqual(left["scope"], right["scope"])
        self.assertNotEqual(left["scope_filters"], right["scope_filters"])

    def test_the_stamp_is_plain_data(self):
        import json

        json.dumps(scope(catalog=["sales"], schema=["public"]).stamp())


class TestFilters(unittest.TestCase):
    def test_filters_keep_declaration_order(self):
        got = scope(catalog=["c"], schema=["s"]).filters()
        self.assertEqual(list(got), ["catalog", "schema"])

    def test_filters_omit_unnarrowed_dimensions(self):
        self.assertEqual(scope(schema=["s"]).filters(), {"schema": ("s",)})

    def test_values_returns_the_declared_narrowing(self):
        self.assertEqual(scope(catalog=["a", "b"]).values("catalog"), ("a", "b"))

    def test_values_for_an_unnarrowed_dimension_is_empty(self):
        self.assertEqual(scope().values("catalog"), ())


class TestArgumentGuards(unittest.TestCase):
    def test_an_undeclared_dimension_raises(self):
        for call in (lambda: scope().covers("region"), lambda: scope().values("region")):
            with self.assertRaises(KeyError):
                call()

    def test_a_scope_with_no_dimensions_is_refused(self):
        with self.assertRaises(ValueError):
            ss.Scope({})

    def test_equal_scopes_compare_equal(self):
        self.assertEqual(scope(catalog=["a"]), scope(catalog=["a"]))
        self.assertNotEqual(scope(catalog=["a"]), scope(catalog=["b"]))


if __name__ == "__main__":
    unittest.main()
