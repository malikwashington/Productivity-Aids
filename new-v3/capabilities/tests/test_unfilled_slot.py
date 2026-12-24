import unittest

from unfilled_slot import Pattern, assert_filled, sweep


class NoExtensionIsExempt(unittest.TestCase):
    def test_a_slot_in_configuration_is_found(self):
        # The defining property: skipping code, config and data is skipping
        # exactly where a surviving placeholder does the most harm.
        report = sweep({"deploy/service.yaml": "host: <hostname>\nport: 8080\n"})
        self.assertEqual(len(report.slots), 1)
        self.assertEqual(report.slots[0].path, "deploy/service.yaml")

    def test_a_slot_in_source_is_found(self):
        report = sweep({"src/app.py": 'TOKEN = "${TOKEN}"\n'})
        self.assertEqual(len(report.slots), 1)

    def test_a_slot_in_a_document_is_found(self):
        report = sweep({"README.md": "Owned by <owner>.\n"})
        self.assertEqual(len(report.slots), 1)


class HitsCarryTheirLocation(unittest.TestCase):
    def test_the_line_number_and_the_line_are_reported(self):
        report = sweep({"a.md": "fine\nstill fine\nOwner: <owner>\n"})
        hit = report.slots[0]
        self.assertEqual(hit.line_number, 3)
        self.assertEqual(hit.text, "Owner: <owner>")

    def test_the_pattern_that_matched_is_named(self):
        self.assertEqual(sweep({"a.md": "{{ name }}"}).slots[0].pattern, "mustache-slot")

    def test_one_finding_per_line_is_enough_to_act_on(self):
        report = sweep({"a.md": "<owner> and {{name}} on one line"})
        self.assertEqual(len(report.slots), 1)

    def test_a_single_character_inside_angles_is_not_treated_as_a_slot(self):
        # Prose and markup use short angle pairs constantly; a slot name is not
        # one character long, and flagging <a> would drown the sweep in noise.
        self.assertTrue(sweep({"a.md": "see <a> below"}).ok)


class LeftoverTemplatesAreThemselvesFindings(unittest.TestCase):
    def test_a_surviving_template_file_is_reported(self):
        report = sweep({"out/config.yaml.template": "host: real.example.com\n"})
        self.assertEqual(len(report.templates), 1)
        self.assertIn("did not run", report.templates[0].text)

    def test_a_template_is_not_also_swept_for_slots(self):
        report = sweep({"out/c.j2": "host: <hostname>\n"})
        self.assertEqual(len(report.slots), 0)
        self.assertEqual(len(report.templates), 1)

    def test_clean_output_beside_a_template_still_fails(self):
        report = sweep({"out/c.yaml": "host: real.example.com\n", "out/c.tmpl": "x"})
        self.assertFalse(report.ok)


class PatternCoverage(unittest.TestCase):
    def test_todo_markers_count_as_slots(self):
        for marker in ("TODO", "TBD", "FIXME", "XXX"):
            with self.subTest(marker=marker):
                self.assertEqual(len(sweep({"a.md": "note: %s here" % marker}).slots), 1)

    def test_a_trailing_ellipsis_counts_as_a_slot(self):
        self.assertEqual(len(sweep({"a.md": "the reason is ..."}).slots), 1)

    def test_prose_containing_a_comparison_is_not_a_slot(self):
        self.assertTrue(sweep({"a.md": "when a < b and b > c"}).ok)

    def test_the_pattern_set_can_be_replaced(self):
        report = sweep({"a.md": "<owner>"}, patterns=(Pattern("at", r"@@.+@@"),))
        self.assertTrue(report.ok)


class AllowedPathsAreExplicit(unittest.TestCase):
    def test_a_declared_path_is_skipped(self):
        report = sweep(
            {"templates/base.yaml": "host: <hostname>\n"}, allow_paths=("templates/",)
        )
        self.assertTrue(report.ok)

    def test_an_allowance_does_not_extend_to_neighbouring_paths(self):
        report = sweep(
            {"templates/base.yaml": "<hostname>", "out/final.yaml": "<hostname>"},
            allow_paths=("templates/",),
        )
        self.assertEqual([hit.path for hit in report.slots], ["out/final.yaml"])


class CleanTrees(unittest.TestCase):
    def test_a_fully_filled_tree_is_clean(self):
        report = sweep(
            {"out/a.yaml": "host: a.example.com\n", "out/b.md": "Owned by data-owner.\n"}
        )
        self.assertTrue(report.ok)
        self.assertEqual(report.files_swept, 2)

    def test_an_empty_tree_is_clean(self):
        self.assertTrue(sweep({}).ok)


class AssertFilled(unittest.TestCase):
    def test_raises_listing_slots_and_templates(self):
        with self.assertRaises(ValueError) as caught:
            assert_filled({"out/a.yaml": "host: <hostname>\n", "out/b.tmpl": "x"})
        message = str(caught.exception)
        self.assertIn("1 unfilled slot(s)", message)
        self.assertIn("1 leftover template(s)", message)
        self.assertIn("out/a.yaml:1", message)

    def test_a_clean_tree_does_not_raise(self):
        assert_filled({"out/a.yaml": "host: a.example.com\n"})


if __name__ == "__main__":
    unittest.main()
