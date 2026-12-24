"""Tests for generated_artifact.

The defining behaviour: a file whose source entry was deleted is reported as orphaned. A check that
only iterates over what the generator currently emits cannot see it, which is why that file sits in
the tree for years being read as current. The newline case is the second one that matters -- it is
the usual reason a check like this gets deleted rather than fixed.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import generated_artifact as ga  # noqa: E402


class TestOrphansAreFound(unittest.TestCase):
    def test_a_file_whose_source_entry_was_deleted_is_orphaned(self):
        """The defining behaviour: invisible to any check that iterates only over `rendered`."""
        rendered = {"config/dev.yaml": b"a"}
        present = {"config/dev.yaml": b"a", "config/retired.yaml": b"old"}
        got = ga.compare(rendered, present)
        self.assertEqual(got.orphaned, ["config/retired.yaml"])
        self.assertFalse(got.clean)

    def test_an_orphan_alone_fails_the_check(self):
        got = ga.compare({}, {"config/retired.yaml": b"old"})
        self.assertFalse(got.clean)
        self.assertEqual(got.stale, [])
        self.assertEqual(got.missing, [])

    def test_the_summary_names_the_orphan(self):
        got = ga.compare({}, {"config/retired.yaml": b"old"})
        self.assertIn("config/retired.yaml", got.summary)
        self.assertIn("orphaned", got.summary)


class TestStaleAndMissing(unittest.TestCase):
    def test_edited_output_is_stale(self):
        got = ga.compare({"a.yaml": b"generated"}, {"a.yaml": b"hand edited"})
        self.assertEqual(got.stale, ["a.yaml"])
        self.assertFalse(got.clean)

    def test_a_new_source_entry_is_missing(self):
        got = ga.compare({"a.yaml": b"x", "b.yaml": b"y"}, {"a.yaml": b"x"})
        self.assertEqual(got.missing, ["b.yaml"])
        self.assertEqual(got.matching, ["a.yaml"])

    def test_all_three_groups_can_coexist(self):
        got = ga.compare(
            {"same.yaml": b"s", "edited.yaml": b"new", "added.yaml": b"a"},
            {"same.yaml": b"s", "edited.yaml": b"old", "gone.yaml": b"g"},
        )
        self.assertEqual(got.stale, ["edited.yaml"])
        self.assertEqual(got.missing, ["added.yaml"])
        self.assertEqual(got.orphaned, ["gone.yaml"])
        self.assertEqual(got.matching, ["same.yaml"])


class TestCleanRun(unittest.TestCase):
    def test_identical_surfaces_are_clean(self):
        files = {"a.yaml": b"x", "b.yaml": b"y"}
        got = ga.compare(files, dict(files))
        self.assertTrue(got.clean)
        self.assertEqual(got.matching, ["a.yaml", "b.yaml"])

    def test_a_clean_summary_says_how_much_was_checked(self):
        """So a passing run is evidence rather than silence."""
        got = ga.compare({"a.yaml": b"x"}, {"a.yaml": b"x"})
        self.assertIn("1 generated file(s) match", got.summary)

    def test_two_empty_surfaces_are_clean(self):
        got = ga.compare({}, {})
        self.assertTrue(got.clean)


class TestNewlineHandling(unittest.TestCase):
    def test_crlf_checkout_is_not_reported_as_drift_by_default(self):
        """The defining behaviour for platform sanity: otherwise every file is stale on Windows."""
        got = ga.compare({"a.yaml": b"one\ntwo\n"}, {"a.yaml": b"one\r\ntwo\r\n"})
        self.assertTrue(got.clean)

    def test_lone_cr_is_also_normalised(self):
        got = ga.compare({"a.yaml": b"one\ntwo"}, {"a.yaml": b"one\rtwo"})
        self.assertTrue(got.clean)

    def test_byte_exact_mode_treats_a_newline_as_a_difference(self):
        """For a surface that is signed or hashed elsewhere, a newline really is a difference."""
        got = ga.compare(
            {"a.yaml": b"one\ntwo\n"},
            {"a.yaml": b"one\r\ntwo\r\n"},
            normalise_newlines=False,
        )
        self.assertEqual(got.stale, ["a.yaml"])

    def test_real_content_differences_survive_normalisation(self):
        got = ga.compare({"a.yaml": b"one\n"}, {"a.yaml": b"two\r\n"})
        self.assertEqual(got.stale, ["a.yaml"])


class TestTypeDiscipline(unittest.TestCase):
    def test_text_instead_of_bytes_is_refused(self):
        """Comparing decoded text hides an encoding difference a consumer will hit."""
        with self.assertRaises(TypeError) as caught:
            ga.compare({"a.yaml": "text"}, {})
        self.assertIn("a.yaml", str(caught.exception))

    def test_bytearray_is_accepted(self):
        got = ga.compare({"a.yaml": bytearray(b"x")}, {"a.yaml": b"x"})
        self.assertTrue(got.clean)

    def test_an_encoding_difference_is_visible(self):
        got = ga.compare({"a.yaml": "é".encode("utf-8")}, {"a.yaml": "é".encode("latin-1")})
        self.assertEqual(got.stale, ["a.yaml"])


class TestStableOrdering(unittest.TestCase):
    def test_paths_come_back_sorted(self):
        got = ga.compare({"z.yaml": b"1", "a.yaml": b"1"}, {})
        self.assertEqual(got.missing, ["a.yaml", "z.yaml"])


if __name__ == "__main__":
    unittest.main()
