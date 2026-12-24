"""Tests for lazy_dependency.

The defining behaviours: nothing is imported until `load()` is called, and when the dependency is
absent the error names it, names what wanted it, and says how to install it — instead of arriving as
a bare ModuleNotFoundError from three frames down, in a caller that has never heard of the library.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lazy_dependency as ld  # noqa: E402

HINT = "pip install examplelib"


def requirement(module="json", **kwargs):
    kwargs.setdefault("install_hint", HINT)
    return ld.Requirement(module, **kwargs)


class TestNothingImportsUntilUsed(unittest.TestCase):
    def test_constructing_a_requirement_imports_nothing(self):
        """The defining behaviour: a consumer needing one constant pays nothing."""
        name = "a_module_that_does_not_exist_anywhere_12345"
        self.assertNotIn(name, sys.modules)
        requirement(name)  # must not raise, must not import
        self.assertNotIn(name, sys.modules)

    def test_load_performs_the_import(self):
        import json as real_json

        self.assertIs(requirement("json").load(), real_json)

    def test_an_attribute_can_be_loaded_instead_of_the_module(self):
        import json as real_json

        got = requirement("json", attribute="dumps").load()
        self.assertIs(got, real_json.dumps)


class TestMissingDependencyError(unittest.TestCase):
    def test_a_missing_module_raises_a_named_error(self):
        """The symptom and the cause must share a vocabulary."""
        need = requirement("definitely_not_installed_xyz", needed_for="the graph export")
        with self.assertRaises(ld.MissingDependency) as caught:
            need.load()
        message = str(caught.exception)
        self.assertIn("definitely_not_installed_xyz", message)
        self.assertIn("the graph export", message)
        self.assertIn(HINT, message)

    def test_it_is_an_import_error_so_existing_handling_catches_it(self):
        with self.assertRaises(ImportError):
            requirement("definitely_not_installed_xyz").load()

    def test_the_original_cause_is_preserved(self):
        need = requirement("definitely_not_installed_xyz")
        try:
            need.load()
        except ld.MissingDependency as exc:
            self.assertIsNotNone(exc.__cause__)
        else:  # pragma: no cover
            self.fail("no error raised")

    def test_the_module_and_hint_are_available_on_the_error(self):
        need = requirement("definitely_not_installed_xyz")
        try:
            need.load()
        except ld.MissingDependency as exc:
            self.assertEqual(exc.module, "definitely_not_installed_xyz")
            self.assertEqual(exc.install_hint, HINT)
        else:  # pragma: no cover
            self.fail("no error raised")

    def test_an_install_hint_is_mandatory(self):
        """The person hitting this is usually not the person who chose the dependency."""
        with self.assertRaises(ValueError):
            ld.Requirement("x", install_hint="")

    def test_a_module_name_is_mandatory(self):
        with self.assertRaises(ValueError):
            ld.Requirement("", install_hint=HINT)

    def test_a_missing_attribute_also_reports_as_a_missing_dependency(self):
        need = requirement("json", attribute="not_a_real_attribute")
        with self.assertRaises(ld.MissingDependency):
            need.load()


class TestCaching(unittest.TestCase):
    def test_the_module_is_imported_once(self):
        need = requirement("json")
        self.assertIs(need.load(), need.load())

    def test_a_failure_is_cached_too(self):
        """A process missing the library must not re-attempt on every call and bury the real error."""
        need = requirement("definitely_not_installed_xyz")
        with self.assertRaises(ld.MissingDependency):
            need.load()
        with self.assertRaises(ld.MissingDependency):
            need.load()

    def test_reset_clears_both_caches(self):
        need = requirement("json")
        need.load()
        need.reset()
        self.assertIsNone(need._loaded)
        self.assertIs(need.load(), __import__("json"))


class TestAvailability(unittest.TestCase):
    def test_available_is_true_for_an_installed_module(self):
        self.assertTrue(requirement("json").available())

    def test_available_is_false_rather_than_raising(self):
        """So a startup probe can report honestly without taking the process down."""
        self.assertFalse(requirement("definitely_not_installed_xyz").available())

    def test_available_does_not_mask_a_later_load(self):
        need = requirement("definitely_not_installed_xyz")
        self.assertFalse(need.available())
        with self.assertRaises(ld.MissingDependency):
            need.load()


class TestNeededFor(unittest.TestCase):
    def test_it_defaults_to_something_usable(self):
        with self.assertRaises(ld.MissingDependency) as caught:
            requirement("definitely_not_installed_xyz").load()
        self.assertIn("this operation", str(caught.exception))

    def test_naming_the_feature_distinguishes_several_optional_dependencies(self):
        """Otherwise a process with three optional libraries gives no clue which feature was used."""
        first = requirement("missing_one_abc", needed_for="the exporter")
        second = requirement("missing_two_abc", needed_for="the importer")
        for need, feature in ((first, "the exporter"), (second, "the importer")):
            with self.assertRaises(ld.MissingDependency) as caught:
                need.load()
            self.assertIn(feature, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
