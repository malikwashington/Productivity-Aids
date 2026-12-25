import unittest

from experiment_quarantine import assert_isolated, check, imports_of

PRODUCT = {
    "src/app.py": "import json\nfrom pathlib import Path\n",
    "src/util.py": "from . import helpers\n",
}


class ImportExtraction(unittest.TestCase):
    def test_plain_imports_are_collected_at_top_level(self):
        found = imports_of({"a.py": "import a.b.c\nimport d\n"})
        self.assertEqual(found, {"a", "d"})

    def test_from_imports_are_collected(self):
        self.assertEqual(imports_of({"a.py": "from pkg.sub import thing\n"}), {"pkg"})

    def test_relative_imports_are_skipped(self):
        # A relative import cannot reach outside its package, so it cannot reach
        # a quarantined tree by this route.
        self.assertEqual(imports_of({"a.py": "from . import sibling\n"}), set())

    def test_several_aliases_on_one_statement_are_all_collected(self):
        self.assertEqual(imports_of({"a.py": "import a, b.c\n"}), {"a", "b"})

    def test_unparseable_source_is_skipped_rather_than_raising(self):
        self.assertEqual(imports_of({"a.py": "import (\n"}), set())


class TheClaimBecomesATest(unittest.TestCase):
    def test_a_clean_tree_is_isolated(self):
        report = check(PRODUCT, quarantined=("experiment",))
        self.assertTrue(report.ok)
        self.assertEqual(report.files_parsed, 2)

    def test_an_import_of_a_quarantined_module_is_a_breach(self):
        files = dict(PRODUCT, **{"src/calc.py": "import json\nfrom experiment.helpers import f\n"})
        report = check(files, quarantined=("experiment",))
        breach = report.breaches[0]
        self.assertEqual((breach.path, breach.line_number, breach.module), ("src/calc.py", 2, "experiment"))
        self.assertIn("experiment.helpers", breach.statement)

    def test_a_submodule_import_is_matched_at_the_top_level(self):
        files = {"a.py": "import experiment.deep.thing\n"}
        self.assertEqual(len(check(files, quarantined=("experiment",)).breaches), 1)

    def test_a_quarantined_name_given_as_a_submodule_is_reduced(self):
        files = {"a.py": "import experiment\n"}
        self.assertEqual(len(check(files, quarantined=("experiment.helpers",)).breaches), 1)

    def test_several_breaches_are_all_reported(self):
        files = {"a.py": "import experiment\n", "b.py": "from experiment import x\n"}
        self.assertEqual(len(check(files, quarantined=("experiment",)).breaches), 2)


class NoRelaxationForTests(unittest.TestCase):
    def test_a_test_file_importing_the_experiment_is_still_a_breach(self):
        # A test importing a quarantined experiment is how the experiment
        # becomes undeletable.
        files = {"tests/test_x.py": "import experiment\n"}
        self.assertFalse(check(files, quarantined=("experiment",)).ok)


class UnparseableFilesAreReported(unittest.TestCase):
    def test_a_file_that_does_not_parse_is_not_silently_clean(self):
        report = check({"a.py": "import (\n"}, quarantined=("experiment",))
        self.assertFalse(report.ok)
        self.assertEqual(len(report.unparsed), 1)
        self.assertEqual(report.files_parsed, 0)

    def test_the_unparsed_file_appears_in_the_raised_message(self):
        with self.assertRaises(ValueError) as caught:
            assert_isolated({"a.py": "import (\n"}, quarantined=("experiment",))
        self.assertIn("did not parse", str(caught.exception))


class DeclaredSetIsRequired(unittest.TestCase):
    def test_an_empty_quarantine_set_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            check(PRODUCT, quarantined=())
        self.assertIn("passes on every tree", str(caught.exception))


class NoResolution(unittest.TestCase):
    def test_a_module_that_does_not_exist_is_still_a_declared_dependency(self):
        # Resolution is not attempted: the import statement is the claim.
        files = {"a.py": "import experiment_that_was_deleted\n"}
        report = check(files, quarantined=("experiment_that_was_deleted",))
        self.assertEqual(len(report.breaches), 1)


class AssertIsolated(unittest.TestCase):
    def test_raises_naming_the_path_line_and_module(self):
        with self.assertRaises(ValueError) as caught:
            assert_isolated({"src/a.py": "import experiment\n"}, quarantined=("experiment",))
        message = str(caught.exception)
        self.assertIn("src/a.py:1", message)
        self.assertIn("experiment", message)

    def test_returns_the_report_when_isolated(self):
        self.assertTrue(assert_isolated(PRODUCT, quarantined=("experiment",)).ok)


if __name__ == "__main__":
    unittest.main()
