"""Tests for generated_artifact.

The defining behaviour: a file whose source entry was deleted is reported as orphaned. A check that
only iterates over what the generator currently emits cannot see it, which is why that file sits in
the tree for years being read as current. The newline case is the second one that matters -- it is
the usual reason a check like this gets deleted rather than fixed.

    python3 -B -m unittest discover -s libs/artifacts/tests -t libs/artifacts
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from artifacts import generated_artifact as ga
from ground_rules.errors import InputError
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS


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
        """Nothing compared is not clean: a check over zero files has shown nothing (section 1.4, R61)."""
        got = ga.compare({}, {})
        self.assertFalse(got.clean)
        self.assertEqual(got.verdict, INCONCLUSIVE)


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
        with self.assertRaises(InputError) as caught:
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


class TestVerdict(unittest.TestCase):
    def test_matching_files_only_is_pass(self):
        self.assertEqual(ga.compare({"a": b"x"}, {"a": b"x"}).verdict, PASS)

    def test_stale_missing_or_orphaned_is_fail(self):
        self.assertEqual(ga.compare({"a": b"x"}, {"a": b"y"}).verdict, FAIL)
        self.assertEqual(ga.compare({"a": b"x"}, {}).verdict, FAIL)
        self.assertEqual(ga.compare({}, {"a": b"x"}).verdict, FAIL)

    def test_one_difference_among_matches_is_still_fail(self):
        got = ga.compare({"a": b"1", "b": b"2"}, {"a": b"1", "b": b"3"})
        self.assertEqual(got.verdict, FAIL)
        self.assertEqual(got.matching, ["a"])

    def test_nothing_compared_is_inconclusive_and_says_so(self):
        got = ga.compare({}, {})
        self.assertEqual(got.verdict, INCONCLUSIVE)
        self.assertIn("nothing was compared", got.summary)


class TestBadInput(unittest.TestCase):
    def test_a_surface_that_is_not_a_mapping_is_input_error(self):
        for bad in ([("a", b"x")], None, "a", 3):
            with self.subTest(surface=bad):
                with self.assertRaises(InputError):
                    ga.compare(bad, {})
                with self.assertRaises(InputError):
                    ga.compare({}, bad)

    def test_b2_D28_non_bytes_content_is_input_error_on_either_side(self):
        for bad in ("text", None, 3, ["x"]):
            with self.subTest(content=bad):
                with self.assertRaises(InputError):
                    ga.compare({"a": bad}, {})
                with self.assertRaises(InputError):
                    ga.compare({}, {"a": bad})

    def test_a_path_that_is_not_a_string_is_input_error(self):
        with self.assertRaises(InputError):
            ga.compare({1: b"x"}, {})

    def test_the_newline_flag_must_be_a_bool(self):
        with self.assertRaises(InputError):
            ga.compare({"a": b"x"}, {"a": b"x"}, normalise_newlines="no")


if __name__ == "__main__":
    unittest.main()
