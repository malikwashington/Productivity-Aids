"""Tests for stable_paging.

The defining behaviour: pages from two different snapshots are never returned concatenated, and an
answer that does not exist never reads as an answer with no rows. A suite covering only the happy
path would pass against a capability gutted to a plain concatenating loop.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import stable_paging as sp  # noqa: E402


def pager(pages):
    """A fetch over a fixed list of Page objects (or None), recording which pages were asked."""
    asked = []

    def fetch(page):
        asked.append(page)
        return pages[page]

    return fetch, asked


class TestTornReads(unittest.TestCase):
    def test_version_change_never_returns_stitched_items(self):
        """The defining behaviour: a snapshot swap mid-read must not produce a merged list."""
        torn = {"yet": False}

        def fetch(page):
            # The first attempt tears at page 2: the source is replaced between the two reads.
            if torn["yet"]:
                return sp.Page(items=["x", "y"], version="v2", next_page=None)
            if page == 1:
                return sp.Page(items=["a"], version="v1", next_page=2)
            torn["yet"] = True
            return sp.Page(items=["b"], version="v2", next_page=None)

        got = sp.collect_pages(fetch)
        self.assertEqual(got.items, ["x", "y"])
        self.assertNotIn("a", got.items, "items from the abandoned snapshot must be discarded")
        self.assertEqual(got.restarts, 1)
        self.assertEqual(got.version, "v2")

    def test_answer_rewritten_on_every_attempt_raises(self):
        """A source changing faster than it can be read fails loudly, not with a partial list."""
        seq = {"n": 0}

        def fetch(page):
            seq["n"] += 1
            return sp.Page(items=[page], version=f"v{seq['n']}", next_page=page + 1)

        with self.assertRaises(sp.PagingError) as caught:
            sp.collect_pages(fetch, max_restarts=2)
        self.assertIn("changed during each of 3 attempts", str(caught.exception))

    def test_restarts_are_bounded_and_reread_from_the_first_page(self):
        asked = []

        def fetch(page):
            asked.append(page)
            return sp.Page(items=[], version=f"v{len(asked)}", next_page=page + 1)

        with self.assertRaises(sp.PagingError):
            sp.collect_pages(fetch, max_restarts=1)
        # Two attempts, each reading page 1 then page 2 before the version mismatch is seen.
        self.assertEqual(asked, [1, 2, 1, 2])


class TestAbsenceIsNotEmptiness(unittest.TestCase):
    def test_absent_answer_is_none(self):
        """The defining behaviour: None back means no such answer, testable with `is None`."""
        fetch, _ = pager({1: None})
        self.assertIsNone(sp.collect_pages(fetch))

    def test_existing_answer_with_no_rows_is_not_none(self):
        fetch, _ = pager({1: sp.Page(items=[], version="v1", next_page=None)})
        got = sp.collect_pages(fetch)
        self.assertIsNotNone(got)
        self.assertEqual(got.items, [])

    def test_absent_later_page_is_a_tear_not_an_absence(self):
        fetch, _ = pager({1: sp.Page(items=["a"], version="v1", next_page=2), 2: None})
        with self.assertRaises(sp.PagingError) as caught:
            sp.collect_pages(fetch)
        self.assertIn("absent mid-read", str(caught.exception))


class TestCursorDiscipline(unittest.TestCase):
    def test_cursor_that_does_not_advance_raises(self):
        fetch, _ = pager({1: sp.Page(items=["a"], version="v1", next_page=1)})
        with self.assertRaises(sp.PagingError) as caught:
            sp.collect_pages(fetch)
        self.assertIn("does not move forward", str(caught.exception))

    def test_boolean_cursor_is_rejected(self):
        """True is an int and would otherwise read as page 1 and loop."""
        fetch, _ = pager({1: sp.Page(items=["a"], version="v1", next_page=True)})
        with self.assertRaises(sp.PagingError) as caught:
            sp.collect_pages(fetch)
        self.assertIn("not an integer cursor", str(caught.exception))

    def test_page_budget_is_enforced(self):
        def fetch(page):
            return sp.Page(items=[page], version="v1", next_page=page + 1)

        with self.assertRaises(sp.PagingError) as caught:
            sp.collect_pages(fetch, max_pages=3)
        self.assertIn("within 3 pages", str(caught.exception))


class TestVersionTokenRequired(unittest.TestCase):
    def test_page_without_a_version_token_raises(self):
        """Degrading silently to concatenation is the failure this capability exists to prevent."""
        fetch, _ = pager({1: sp.Page(items=["a"], version=None, next_page=None)})
        with self.assertRaises(sp.PagingError) as caught:
            sp.collect_pages(fetch)
        self.assertIn("no version token", str(caught.exception))


class TestHappyPath(unittest.TestCase):
    def test_pages_are_concatenated_in_source_order(self):
        fetch, asked = pager(
            {
                1: sp.Page(items=["a", "b"], version="e1", next_page=2),
                2: sp.Page(items=["c"], version="e1", next_page=5),
                5: sp.Page(items=["d"], version="e1", next_page=None),
            }
        )
        got = sp.collect_pages(fetch)
        self.assertEqual(got.items, ["a", "b", "c", "d"])
        self.assertEqual(got.pages_read, 3)
        self.assertEqual(got.restarts, 0)
        self.assertEqual(asked, [1, 2, 5], "a non-contiguous cursor is followed, not assumed")

    def test_first_page_is_configurable(self):
        fetch, asked = pager({0: sp.Page(items=["a"], version="e1", next_page=None)})
        got = sp.collect_pages(fetch, first_page=0)
        self.assertEqual(got.items, ["a"])
        self.assertEqual(asked, [0])


class TestArgumentGuards(unittest.TestCase):
    def test_bad_bounds_raise_value_error(self):
        fetch, _ = pager({1: sp.Page(items=[], version="v", next_page=None)})
        with self.assertRaises(ValueError):
            sp.collect_pages(fetch, max_pages=0)
        with self.assertRaises(ValueError):
            sp.collect_pages(fetch, max_restarts=-1)


if __name__ == "__main__":
    unittest.main()
