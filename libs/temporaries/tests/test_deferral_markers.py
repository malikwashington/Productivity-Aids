"""Tests for deferral_markers.

The defining behaviour: both directions fail — a marker citing an unknown id AND a marker citing a
closed one. Checking only the first lets the register become a graveyard of closed rows with live
markers pointing at them. The parse floor is the second: a changed table format must be loud.

    python3 -B -m unittest discover -s libs/temporaries/tests -t libs/temporaries
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from ground_rules.errors import DuplicateName, InputError, LoneString, Unsatisfied
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

from temporaries import deferral_markers as dm  # noqa: E402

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

    def test_it_is_an_inconclusive_unsatisfied_so_it_reads_as_a_broken_check(self):
        """Not a ValueError (bad input, exit 2) and not an AssertionError: the world is not as required,
        and nothing was judged."""
        self.assertTrue(issubclass(dm.ParseTooThin, Unsatisfied))
        self.assertFalse(issubclass(dm.ParseTooThin, ValueError))
        with self.assertRaises(dm.ParseTooThin) as caught:
            dm.parse_register([], floor=1)
        self.assertEqual(caught.exception.verdict, INCONCLUSIVE)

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


class TestVerdict(unittest.TestCase):
    def test_no_markers_is_inconclusive_never_clean(self):
        """A pattern that stopped matching finds none either."""
        self.assertEqual(dm.verdict([], register()), INCONCLUSIVE)

    def test_a_dangling_marker_fails(self):
        self.assertEqual(dm.verdict([("a.py", 1, "DEF-99")], register()), FAIL)

    def test_a_marker_on_a_closed_row_fails(self):
        self.assertEqual(dm.verdict([("a.py", 1, "DEF-2")], register()), FAIL)

    def test_an_open_row_nobody_cites_fails(self):
        self.assertEqual(dm.verdict([("a.py", 1, "DEF-1")], register()), FAIL)

    def test_every_open_row_cited_passes(self):
        cited = [("a.py", n, "DEF-%d" % n) for n in (1, 3, 5)]
        self.assertEqual(dm.verdict(cited, register()), PASS)

    def test_unreferenced_is_public(self):
        self.assertIn("unreferenced", dm.__all__)


class TestBadInput(unittest.TestCase):
    def test_a_floor_that_is_not_a_whole_number_is_refused(self):
        for bad in (True, 1.5, float("nan"), "1", None):
            with self.assertRaises(InputError):
                dm.parse_register(ROWS, floor=bad)

    def test_a_lone_string_of_rows_is_refused(self):
        with self.assertRaises(LoneString):
            dm.parse_register("DEF-1", floor=1)

    def test_a_duplicate_id_is_a_duplicate_name(self):
        with self.assertRaises(DuplicateName):
            dm.parse_register([("DEF-1", "open"), (" DEF-1", "done")], floor=1)

    def test_a_register_that_is_not_one_is_refused(self):
        with self.assertRaises(InputError):
            dm.dangling([("a.py", 1, "DEF-1")], {"DEF-1": "open"})


if __name__ == "__main__":
    unittest.main()
