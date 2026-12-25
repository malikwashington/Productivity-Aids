"""Tests for public_projection.

The defining behaviour: a field the whitelist does not name is absent from the output, including when
it arrives inside a nested object and including when nobody knew it existed. A suite listing the
fields it expects to see would pass against a blocklist, which leaks the field nobody thought of.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import public_projection as pp  # noqa: E402

FIELDS = {"board": True, "version": True, "summary": True}

RECORD = {
    "board": "Platform",
    "version": "2026.12.01",
    "summary": "KEY-4862 : Login page now remembers the last tenant - TAG",
    "key": "KEY-4862",
    "assignee": "a.person@example.com",
    "url": "https://tracker.example.com/browse/KEY-4862",
    "status": "Done",
}


class TestUnnamedFieldsAreAbsent(unittest.TestCase):
    def test_internal_fields_do_not_appear(self):
        """The defining behaviour: deny by default on the way out."""
        got = pp.project(RECORD, FIELDS)
        self.assertEqual(set(got), {"board", "version", "summary"})

    def test_a_field_nobody_anticipated_is_dropped(self):
        """The field that leaks is by definition the one the blocklist's author never saw."""
        record = {**RECORD, "newly_added_by_upstream": "internal detail"}
        self.assertNotIn("newly_added_by_upstream", pp.project(record, FIELDS))

    def test_a_nested_object_is_projected_not_passed_through(self):
        """A top-level whitelist that passes a nested object whole is a blocklist with extra steps."""
        record = {"item": {"name": "visible", "internal_id": "secret"}}
        got = pp.project(record, {"item": {"name": True}})
        self.assertEqual(got, {"item": {"name": "visible"}})

    def test_a_list_of_objects_is_projected_element_wise(self):
        record = {"items": [{"name": "a", "secret": 1}, {"name": "b", "secret": 2}]}
        got = pp.project(record, {"items": {"name": True}})
        self.assertEqual(got, {"items": [{"name": "a"}, {"name": "b"}]})

    def test_a_scalar_where_a_nested_shape_was_declared_is_dropped(self):
        """An unexpected shape is not what the declaration said the audience may see."""
        self.assertEqual(pp.project({"item": "surprise"}, {"item": {"name": True}}), {})

    def test_an_absent_whitelisted_field_is_absent_not_null(self):
        """A null tells a consumer the field exists and is empty, which is usually false."""
        got = pp.project({"board": "Platform"}, FIELDS)
        self.assertEqual(got, {"board": "Platform"})
        self.assertNotIn("summary", got)

    def test_a_bad_field_spec_raises(self):
        with self.assertRaises(ValueError):
            pp.project(RECORD, {"board": "yes"})


class TestScrubbing(unittest.TestCase):
    def test_an_internal_reference_inside_a_public_field_is_removed(self):
        """The field passes the whitelist; its contents still leak."""
        got = pp.project(
            RECORD,
            FIELDS,
            scrub=[("summary", [r"^\s*[A-Z][A-Z0-9_]*-\d+\s*:\s*", r"\s*-\s*TAG\s*$"])],
        )
        self.assertEqual(got["summary"], "Login page now remembers the last tenant")

    def test_scrubbing_collapses_whitespace(self):
        self.assertEqual(pp.scrubbed("a   b \n c", []), "a b c")

    def test_patterns_apply_in_order(self):
        self.assertEqual(pp.scrubbed("xxyy", [r"^xx", r"yy$"]), "")

    def test_a_non_string_field_is_left_alone(self):
        got = pp.project({"version": 3}, {"version": True}, scrub=[("version", [r"\d"])])
        self.assertEqual(got["version"], 3)


class TestTimeGate(unittest.TestCase):
    RECORDS = [
        {"summary": "shipped", "release": date(2026, 12, 1)},
        {"summary": "future plan", "release": date(2027, 6, 1)},
    ]

    def test_a_future_dated_item_is_withheld(self):
        got = pp.project_all(
            self.RECORDS,
            {"summary": True},
            published_before=date(2026, 12, 23),
            date_field="release",
        )
        self.assertEqual(got, [{"summary": "shipped"}])

    def test_an_item_with_no_date_is_withheld(self):
        """No release date is not the same as released; it must not default to public."""
        got = pp.project_all(
            [{"summary": "undated"}],
            {"summary": True},
            published_before=date(2026, 12, 23),
            date_field="release",
        )
        self.assertEqual(got, [])

    def test_an_item_dated_today_is_published(self):
        got = pp.project_all(
            [{"summary": "today", "release": date(2026, 12, 23)}],
            {"summary": True},
            published_before=date(2026, 12, 23),
            date_field="release",
        )
        self.assertEqual(len(got), 1)

    def test_a_cutoff_without_a_field_raises(self):
        with self.assertRaises(ValueError):
            pp.project_all([], {"summary": True}, published_before=date(2026, 1, 1))

    def test_a_field_without_a_cutoff_raises(self):
        with self.assertRaises(ValueError):
            pp.project_all([], {"summary": True}, date_field="release")


class TestExclusionAndDedupe(unittest.TestCase):
    def test_a_flagged_record_is_dropped_on_a_field_the_audience_never_sees(self):
        records = [{"summary": "public"}, {"summary": "hidden", "labels": ["internal"]}]
        got = pp.project_all(
            records,
            {"summary": True},
            exclude_when=lambda record: "internal" in record.get("labels", []),
        )
        self.assertEqual(got, [{"summary": "public"}])

    def test_repeats_within_a_release_are_collapsed(self):
        """Several internal items often describe one externally visible change."""
        records = [{"summary": "same"}, {"summary": "same"}, {"summary": "other"}]
        got = pp.project_all(records, {"summary": True}, dedupe_on=["summary"])
        self.assertEqual(got, [{"summary": "same"}, {"summary": "other"}])

    def test_dedupe_keeps_the_first_and_preserves_order(self):
        records = [{"summary": "b"}, {"summary": "a"}, {"summary": "b"}]
        got = pp.project_all(records, {"summary": True}, dedupe_on=["summary"])
        self.assertEqual([item["summary"] for item in got], ["b", "a"])

    def test_dedupe_works_on_several_fields(self):
        records = [
            {"board": "x", "summary": "s"},
            {"board": "y", "summary": "s"},
            {"board": "x", "summary": "s"},
        ]
        got = pp.project_all(records, {"board": True, "summary": True}, dedupe_on=["board", "summary"])
        self.assertEqual(len(got), 2)

    def test_dedupe_handles_nested_values(self):
        records = [{"item": {"name": "a"}}, {"item": {"name": "a"}}]
        got = pp.project_all(records, {"item": {"name": True}}, dedupe_on=["item"])
        self.assertEqual(len(got), 1)


class TestEndToEnd(unittest.TestCase):
    def test_a_full_projection_carries_only_the_whitelist(self):
        got = pp.project_all(
            [RECORD],
            FIELDS,
            scrub=[("summary", [r"^\s*[A-Z][A-Z0-9_]*-\d+\s*:\s*", r"\s*-\s*TAG\s*$"])],
        )
        rendered = repr(got)
        for internal in ("KEY-4862", "a.person@example.com", "tracker.example.com", "Done"):
            self.assertNotIn(internal, rendered)


if __name__ == "__main__":
    unittest.main()
