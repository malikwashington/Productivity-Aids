"""Tests for deferral_markers.

The defining behaviour: both directions fail — a marker citing an unknown id AND a marker citing a
closed one. Checking only the first lets the register become a graveyard of closed rows with live
markers pointing at them. The parse floor is the second: a changed table format must be loud.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import deferral_markers as dm  # noqa: E402

ROWS = [
    ("DEF-1", "open"),
    ("DEF-2", "done (2026-11)"),
    ("DEF-3", "in progress"),
    ("DEF-4", "Dropped - superseded"),
    ("DEF-5", "open"),
]


def register(rows=None, floor=3):
    return dm.parse_register(rows or ROWS, floor=floor)


class TestBothDirectionsFail(unittest.TestCase):
    def test_a_marker_citing_an_unknown_id_is_reported(self):
        got = dm.dangling([("a.py", 12, "DEF-99")], register())
        self.assertEqual(len(got), 1)
        self.assertIn("not in the register", got[0])

    def test_a_marker_citing_a_closed_row_is_reported(self):
        """The defining behaviour: following it teaches the next reader markers are stale."""
        got = dm.dangling([("a.py", 12, "DEF-2")], register())
        self.assertEqual(len(got), 1)
        self.assertIn("is closed", got[0])

    def test_the_closed_case_says_both_remedies(self):
        got = dm.dangling([("a.py", 12, "DEF-2")], register())
        self.assertIn("remove the marker or reopen the row", got[0])

    def test_a_marker_citing_an_open_row_is_clean(self):
        self.assertEqual(dm.dangling([("a.py", 12, "DEF-1")], register()), [])

    def test_several_closed_words_are_recognised(self):
        for word in ("done", "dropped", "closed", "resolved", "withdrawn", "superseded"):
            reg = dm.parse_register([("DEF-1", word), ("DEF-2", "open"), ("DEF-3", "open")], floor=3)
            self.assertNotIn("DEF-1", reg.open, word)

    def test_status_matching_is_case_insensitive_and_prefix_based(self):
        reg = dm.parse_register(
            [("DEF-1", "DONE (shipped)"), ("DEF-2", "open"), ("DEF-3", "open")], floor=3
        )
        self.assertNotIn("DEF-1", reg.open)

    def test_problems_are_sorted(self):
        got = dm.dangling([("z.py", 1, "DEF-99"), ("a.py", 1, "DEF-98")], register())
        self.assertTrue(got[0].startswith("a.py"))


class TestParseFloor(unittest.TestCase):
    def test_too_few_rows_raises(self):
        """A changed table format yields nothing, after which every marker looks fine."""
        with self.assertRaises(dm.ParseTooThin) as caught:
            dm.parse_register([("DEF-1", "open")], floor=10)
        self.assertIn("has the table format changed?", str(caught.exception))

    def test_it_is_an_assertion_error_so_it_reads_as_a_broken_check(self):
        self.assertTrue(issubclass(dm.ParseTooThin, AssertionError))

    def test_an_empty_parse_raises(self):
        with self.assertRaises(dm.ParseTooThin):
            dm.parse_register([], floor=1)

    def test_a_floor_below_one_is_refused(self):
        with self.assertRaises(ValueError):
            dm.parse_register(ROWS, floor=0)

    def test_meeting_the_floor_parses(self):
        self.assertEqual(len(register().rows), 5)


class TestRegister(unittest.TestCase):
    def test_known_covers_every_row(self):
        self.assertEqual(len(register().known), 5)

    def test_open_excludes_the_closed_rows(self):
        self.assertEqual(register().open, {"DEF-1", "DEF-3", "DEF-5"})

    def test_a_duplicate_id_is_refused(self):
        """Two rows for one id means two answers about whether it is open."""
        with self.assertRaises(ValueError):
            dm.parse_register([("DEF-1", "open"), ("DEF-1", "done")], floor=1)

    def test_ids_are_trimmed(self):
        reg = dm.parse_register([(" DEF-1 ", "open")], floor=1)
        self.assertEqual(reg.known, {"DEF-1"})


class TestFindMarkers(unittest.TestCase):
    def test_it_finds_the_cited_id_and_line(self):
        text = "x = 1\n# TODO(DEF-1): handle tenants\ny = 2\n"
        self.assertEqual(dm.find_markers(text), [(2, "DEF-1")])

    def test_several_marker_words_are_recognised(self):
        text = "# FIXME(DEF-1)\n# DEFER(DEF-2)\n# XXX(DEF-3)\n# HACK(DEF-4)\n"
        self.assertEqual([ident for _line, ident in dm.find_markers(text)],
                         ["DEF-1", "DEF-2", "DEF-3", "DEF-4"])

    def test_a_bare_marker_with_no_id_is_not_matched(self):
        """It is an oversight, not a tracked deferral; a different check catches those."""
        self.assertEqual(dm.find_markers("# TODO: fix this\n"), [])

    def test_two_markers_on_one_line_both_match(self):
        got = dm.find_markers("# TODO(DEF-1) and TODO(DEF-2)\n")
        self.assertEqual(len(got), 2)

    def test_no_markers_gives_an_empty_list(self):
        self.assertEqual(dm.find_markers("clean code\n"), [])


class TestUnreferenced(unittest.TestCase):
    def test_open_rows_with_no_marker_are_listed(self):
        got = dm.unreferenced([("a.py", 1, "DEF-1")], register())
        self.assertEqual(got, ["DEF-3", "DEF-5"])

    def test_closed_rows_are_not_expected_to_have_markers(self):
        got = dm.unreferenced([("a.py", 1, "DEF-1"), ("a.py", 2, "DEF-3"), ("a.py", 3, "DEF-5")],
                              register())
        self.assertEqual(got, [])


if __name__ == "__main__":
    unittest.main()
