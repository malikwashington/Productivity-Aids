import unittest

from hand_count import HIGH, LOW, duplicate_files, suspect_counts


class DuplicateFiles(unittest.TestCase):
    def test_the_same_path_identical_under_two_roots_is_reported(self):
        trees = {
            "tree-a": {"config/table.csv": "sha256:aaa"},
            "tree-b": {"config/table.csv": "sha256:aaa"},
        }
        found = duplicate_files(trees)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].path, "config/table.csv")
        self.assertEqual(found[0].roots, ("tree-a", "tree-b"))
        self.assertEqual(found[0].confidence, HIGH)
        self.assertIn("edited alone", found[0].detail)

    def test_the_same_path_with_different_content_is_not_a_duplicate(self):
        trees = {
            "tree-a": {"config/table.csv": "sha256:aaa"},
            "tree-b": {"config/table.csv": "sha256:bbb"},
        }
        self.assertEqual(duplicate_files(trees), ())

    def test_a_path_present_under_one_root_only_is_not_a_duplicate(self):
        self.assertEqual(duplicate_files({"tree-a": {"x": "d"}, "tree-b": {}}), ())

    def test_three_roots_are_all_named(self):
        trees = {root: {"x": "d"} for root in ("a", "b", "c")}
        self.assertEqual(duplicate_files(trees)[0].roots, ("a", "b", "c"))

    def test_an_empty_tree_set_is_clean(self):
        self.assertEqual(duplicate_files({}), ())


class SuspectCountsAreQuestionsNotFindings(unittest.TestCase):
    def test_a_stale_number_next_to_its_population_is_surfaced(self):
        found = suspect_counts(
            "There are 16 connectors below.", populations={"connectors": 4}
        )
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0].stated, found[0].actual), (16, 4))
        self.assertEqual(found[0].population, "connectors")

    def test_every_finding_is_low_confidence_by_construction(self):
        # The detector is noisy on purpose and says so; presenting these as
        # defects is how a cross-check earns its own dismissal.
        found = suspect_counts("the 16 connectors", populations={"connectors": 4})
        self.assertEqual(found[0].confidence, LOW)
        self.assertIn("noisy by construction", found[0].detail)

    def test_a_matching_number_is_not_surfaced(self):
        self.assertEqual(
            suspect_counts("There are 4 connectors.", populations={"connectors": 4}), ()
        )

    def test_a_spelled_out_number_is_recognised(self):
        found = suspect_counts("the sixteen connectors", populations={"connectors": 4})
        self.assertEqual(found[0].stated, 16)

    def test_a_number_too_far_from_the_population_word_is_not_paired(self):
        text = "There are 16 of the things we will later describe as connectors."
        self.assertEqual(suspect_counts(text, populations={"connectors": 4}), ())

    def test_the_window_is_adjustable(self):
        text = "There are 16 of the things we call connectors."
        self.assertEqual(suspect_counts(text, populations={"connectors": 4}), ())
        self.assertEqual(len(suspect_counts(text, populations={"connectors": 4}, window=6)), 1)

    def test_a_number_with_no_declared_population_nearby_is_ignored(self):
        self.assertEqual(
            suspect_counts("version 23 of the tool", populations={"connectors": 4}), ()
        )

    def test_no_populations_means_nothing_to_check(self):
        self.assertEqual(suspect_counts("There are 16 connectors.", populations={}), ())

    def test_matching_is_case_insensitive(self):
        found = suspect_counts("The Sixteen Connectors", populations={"connectors": 4})
        self.assertEqual(len(found), 1)

    def test_the_line_and_its_number_are_carried(self):
        text = "intro\n\nthere are 16 connectors\n"
        found = suspect_counts(text, populations={"connectors": 4})
        self.assertEqual(found[0].line_number, 3)
        self.assertEqual(found[0].line, "there are 16 connectors")

    def test_a_window_below_one_is_refused(self):
        with self.assertRaises(ValueError):
            suspect_counts("x", populations={"a": 1}, window=0)


if __name__ == "__main__":
    unittest.main()
