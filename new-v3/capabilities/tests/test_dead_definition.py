import unittest

from dead_definition import (
    DECLARED_NOT_DEFINED,
    TEST_ONLY_EXPORT,
    UNUSED_EXPORT,
    Module,
    assert_no_dead_exports,
    audit,
)

MODULES = [Module("pkg/core.py", defines=("compute", "helper", "_private"))]


class ShippingUseIsTheTest(unittest.TestCase):
    def test_an_export_nothing_imports_is_unused(self):
        report = audit(MODULES, imports_from={})
        self.assertEqual(
            sorted(f.symbol for f in report.of_kind(UNUSED_EXPORT)), ["compute", "helper"]
        )
        self.assertIn("the next person will extend it", report.findings[0].detail)

    def test_an_export_a_shipping_module_imports_is_alive(self):
        report = audit(
            MODULES, imports_from={"pkg/app.py": {"pkg/core.py": ("compute", "helper")}}
        )
        self.assertTrue(report.ok)

    def test_an_export_only_its_test_imports_is_its_own_finding(self):
        # The normal end state of a removed feature, which a plain unused-symbol
        # scan calls live.
        report = audit(
            MODULES,
            imports_from={
                "tests/test_core.py": {"pkg/core.py": ("compute", "helper")},
            },
        )
        self.assertEqual(len(report.of_kind(TEST_ONLY_EXPORT)), 2)
        self.assertIn("calls it live", report.of_kind(TEST_ONLY_EXPORT)[0].detail)

    def test_a_shipping_importer_alongside_a_test_importer_is_alive(self):
        report = audit(
            MODULES,
            imports_from={
                "tests/test_core.py": {"pkg/core.py": ("compute",)},
                "pkg/app.py": {"pkg/core.py": ("compute", "helper")},
            },
        )
        self.assertTrue(report.ok)

    def test_the_test_markers_are_configurable(self):
        imports = {"spec/core_spec.py": {"pkg/core.py": ("compute", "helper")}}
        self.assertTrue(audit(MODULES, imports_from=imports).ok)
        self.assertFalse(
            audit(MODULES, imports_from=imports, test_path_markers=("spec",)).ok
        )


class PrivateNames(unittest.TestCase):
    def test_underscore_names_are_skipped_by_default(self):
        report = audit(MODULES, imports_from={})
        self.assertNotIn("_private", [f.symbol for f in report.findings])
        self.assertEqual(report.symbols_examined, 2)

    def test_private_names_can_be_included(self):
        report = audit(MODULES, imports_from={}, public_only=False)
        self.assertIn("_private", [f.symbol for f in report.findings])


class ExplicitInterface(unittest.TestCase):
    def test_all_narrows_the_candidate_set(self):
        # A name outside __all__ was never offered, so its being unused is not a
        # finding.
        modules = [
            Module("pkg/core.py", defines=("compute", "helper"), declares_all=("compute",))
        ]
        report = audit(modules, imports_from={})
        self.assertEqual([f.symbol for f in report.findings], ["compute"])

    def test_a_name_declared_and_not_defined_is_its_own_finding(self):
        modules = [
            Module("pkg/core.py", defines=("compute",), declares_all=("compute", "missing"))
        ]
        report = audit(
            modules, imports_from={"pkg/app.py": {"pkg/core.py": ("compute",)}}
        )
        finding = report.of_kind(DECLARED_NOT_DEFINED)[0]
        self.assertEqual(finding.symbol, "missing")
        self.assertIn("fails at import time", finding.detail)

    def test_an_all_declaration_includes_private_names_it_names(self):
        modules = [
            Module("pkg/core.py", defines=("_hidden",), declares_all=("_hidden",))
        ]
        self.assertEqual(audit(modules, imports_from={}).symbols_examined, 1)


class ImportBookkeeping(unittest.TestCase):
    def test_an_import_of_another_module_does_not_count(self):
        report = audit(
            MODULES, imports_from={"pkg/app.py": {"pkg/other.py": ("compute",)}}
        )
        self.assertEqual(len(report.of_kind(UNUSED_EXPORT)), 2)

    def test_the_importing_paths_travel_with_a_test_only_finding(self):
        report = audit(
            MODULES,
            imports_from={"tests/test_core.py": {"pkg/core.py": ("compute", "helper")}},
        )
        self.assertEqual(report.of_kind(TEST_ONLY_EXPORT)[0].importers, ("tests/test_core.py",))

    def test_no_modules_examines_nothing(self):
        report = audit([], imports_from={})
        self.assertTrue(report.ok)
        self.assertEqual(report.symbols_examined, 0)


class AssertNoDeadExports(unittest.TestCase):
    def test_raises_naming_the_module_and_symbol(self):
        with self.assertRaises(ValueError) as caught:
            assert_no_dead_exports(MODULES, imports_from={})
        message = str(caught.exception)
        self.assertIn("pkg/core.py.compute", message)
        self.assertIn("2 of 2 export(s)", message)

    def test_a_fully_used_interface_does_not_raise(self):
        assert_no_dead_exports(
            MODULES, imports_from={"pkg/app.py": {"pkg/core.py": ("compute", "helper")}}
        )


if __name__ == "__main__":
    unittest.main()
