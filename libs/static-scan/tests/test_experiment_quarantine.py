import unittest

import _libpath  # noqa: F401
from ground_rules.errors import EmptyInput, InputError
from ground_rules.verdict import FAIL, INCONCLUSIVE, UNREADABLE
from static_scan.experiment_quarantine import Breached, assert_isolated, check, imports_of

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

    def test_unparseable_source_raises_rather_than_being_skipped(self):
        # Inverted (b1 D25 and the never-skip rule): a set built over fewer files than were supplied
        # would read as complete.
        with self.assertRaises(InputError) as caught:
            imports_of({"a.py": "import (\n"})
        self.assertIn("a.py", str(caught.exception))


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

    def test_a_quarantined_submodule_is_not_its_whole_package(self):
        # Inverted (b1 D20): the old check reduced "experiment.helpers" to "experiment" and
        # flagged every import of the package. Only the named module and what lies under it breach.
        files = {"a.py": "import experiment\n"}
        self.assertEqual(len(check(files, quarantined=("experiment.helpers",)).breaches), 0)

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
        with self.assertRaises(Breached) as caught:
            assert_isolated({"a.py": "import (\n"}, quarantined=("experiment",))
        self.assertIn("did not parse", str(caught.exception))


class DeclaredSetIsRequired(unittest.TestCase):
    def test_an_empty_quarantine_set_is_refused(self):
        with self.assertRaises(EmptyInput) as caught:
            check(PRODUCT, quarantined=())
        self.assertIn("at least one name", str(caught.exception))


class NoResolution(unittest.TestCase):
    def test_a_module_that_does_not_exist_is_still_a_declared_dependency(self):
        # Resolution is not attempted: the import statement is the claim.
        files = {"a.py": "import experiment_that_was_deleted\n"}
        report = check(files, quarantined=("experiment_that_was_deleted",))
        self.assertEqual(len(report.breaches), 1)


class AssertIsolated(unittest.TestCase):
    def test_raises_naming_the_path_line_and_module(self):
        with self.assertRaises(Breached) as caught:
            assert_isolated({"src/a.py": "import experiment\n"}, quarantined=("experiment",))
        message = str(caught.exception)
        self.assertIn("src/a.py:1", message)
        self.assertIn("experiment", message)

    def test_returns_the_report_when_isolated(self):
        self.assertTrue(assert_isolated(PRODUCT, quarantined=("experiment",)).ok)


class FullDottedPrefixes(unittest.TestCase):
    """b1 D20: the check reduced every quarantined name to its top-level package."""

    def breaches(self, source, quarantined):
        return check({"a.py": source}, quarantined=quarantined).breaches

    def test_b1_D20_a_sibling_module_is_not_a_breach(self):
        self.assertEqual(self.breaches("import pkg.stable\nfrom pkg import stable\n", ("pkg.experiments",)), ())

    def test_b1_D20_the_package_alone_is_not_a_breach(self):
        self.assertEqual(self.breaches("import pkg\n", ("pkg.experiments",)), ())

    def test_b1_D20_a_name_that_only_shares_the_text_is_not_a_breach(self):
        self.assertEqual(self.breaches("import pkg.experiments_v2\nfrom pkg import experiments_v2\n",
                                       ("pkg.experiments",)), ())

    def test_b1_D20_the_module_itself_and_what_lies_under_it_breach(self):
        for source in ("import pkg.experiments", "import pkg.experiments.helper",
                       "from pkg.experiments import f", "from pkg.experiments.helper import f",
                       "import pkg.experiments as e"):
            with self.subTest(source=source):
                found = self.breaches(source + "\n", ("pkg.experiments",))
                self.assertEqual([b.module for b in found], ["pkg.experiments"])

    def test_b1_D20_a_from_import_of_the_quarantined_submodule_breaches(self):
        found = self.breaches("from pkg import stable, experiments\n", ("pkg.experiments",))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].line_number, 1)

    def test_b1_D20_a_star_import_names_nothing_below_it(self):
        self.assertEqual(self.breaches("from pkg import *\n", ("pkg.experiments",)), ())

    def test_b1_D20_two_quarantined_names_are_both_reported(self):
        found = self.breaches("from pkg import a, b\n", ("pkg.a", "pkg.b"))
        self.assertEqual(sorted(b.module for b in found), ["pkg.a", "pkg.b"])

    def test_b1_D20_a_quarantined_name_must_be_a_dotted_module(self):
        for bad in (".experiments", "pkg..x", "pkg.", "a b", "pkg/x"):
            with self.subTest(name=bad):
                with self.assertRaises(InputError):
                    check(PRODUCT, quarantined=(bad,))

    def test_b1_D20_a_lone_string_of_names_is_refused(self):
        with self.assertRaises(InputError):
            check(PRODUCT, quarantined="experiment")


class NothingScannedIsNotIsolated(unittest.TestCase):
    def test_no_files_is_inconclusive_not_a_pass(self):
        report = check({}, quarantined=("experiment",))
        self.assertEqual(report.verdict, INCONCLUSIVE)
        self.assertFalse(report.ok)
        with self.assertRaises(Breached):
            assert_isolated({}, quarantined=("experiment",))

    def test_an_unreadable_file_is_unreadable_and_a_breach_outranks_it(self):
        self.assertEqual(check({"a.py": "import ("}, quarantined=("e",)).verdict, UNREADABLE)
        both = check({"a.py": "import (", "b.py": "import e"}, quarantined=("e",))
        self.assertEqual(both.verdict, FAIL)

    def test_a_source_that_is_not_text_is_refused(self):
        with self.assertRaises(InputError):
            check({"a.py": None}, quarantined=("e",))
        with self.assertRaises(InputError):
            check([("a.py", "import e")], quarantined=("e",))

    def test_the_tree_is_walked_in_full(self):
        source = "def f():\n    if True:\n        import experiment\n"
        self.assertEqual(len(check({"a.py": source}, quarantined=("experiment",)).breaches), 1)


if __name__ == "__main__":
    unittest.main()
