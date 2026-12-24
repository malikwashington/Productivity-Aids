"""Tests for oracle_independence.

The defining behaviour: a code loader or a dynamic eval is a fault regardless of what it loads, because
what it loads is not statically knowable — which is the premise of a static check. A suite that only
checked the import list would pass against an oracle that reaches its subject through importlib.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import oracle_independence as oi  # noqa: E402

STDLIB = frozenset({"json", "math", "decimal", "datetime"})


def kinds(found):
    return {fault.kind for fault in found}


class TestCleanOracle(unittest.TestCase):
    def test_a_stdlib_only_oracle_is_clean(self):
        source = "import json\nimport math\n\ndef expected():\n    return math.pi\n"
        self.assertEqual(oi.faults(source, allowed_top_level=STDLIB), [])

    def test_a_from_import_of_an_allowed_module_is_clean(self):
        source = "from decimal import Decimal\n"
        self.assertEqual(oi.faults(source, allowed_top_level=STDLIB), [])

    def test_a_submodule_of_an_allowed_module_is_clean(self):
        source = "import json.decoder\n"
        self.assertEqual(oi.faults(source, allowed_top_level=STDLIB), [])


class TestReachingTheSubject(unittest.TestCase):
    def test_importing_the_subject_is_a_fault(self):
        source = "import valuation_engine\n"
        found = oi.faults(source, allowed_top_level=STDLIB)
        self.assertEqual(kinds(found), {oi.NON_STDLIB})
        self.assertIn("valuation_engine", found[0].detail)

    def test_a_relative_import_is_always_a_fault(self):
        """It means the answer key lives inside the package it judges."""
        source = "from .engine import compute\n"
        found = oi.faults(source, allowed_top_level=STDLIB)
        self.assertEqual(kinds(found), {oi.RELATIVE})

    def test_a_code_loader_is_a_fault_even_though_it_is_stdlib(self):
        """The defining behaviour: what it loads cannot be determined statically."""
        found = oi.faults("import importlib\n", allowed_top_level=STDLIB | {"importlib"})
        self.assertEqual(kinds(found), {oi.CODE_LOADER})

    def test_every_loader_is_covered(self):
        for module in ("importlib", "runpy", "pkgutil", "zipimport", "builtins"):
            found = oi.faults(f"import {module}\n", allowed_top_level=frozenset({module}))
            self.assertEqual(kinds(found), {oi.CODE_LOADER}, module)

    def test_dynamic_evaluation_is_a_fault(self):
        for builtin in ("exec", "eval", "compile", "__import__"):
            found = oi.faults(f"x = {builtin}\n", allowed_top_level=STDLIB)
            self.assertEqual(kinds(found), {oi.DYNAMIC_EVAL}, builtin)

    def test_sys_path_manipulation_is_a_fault(self):
        """It changes what every later import resolves to."""
        found = oi.faults("import sys\nsys.path.insert(0, '..')\n",
                          allowed_top_level=STDLIB | {"sys"})
        self.assertIn(oi.SYS_MANIPULATION, kinds(found))

    def test_sys_modules_manipulation_is_a_fault(self):
        found = oi.faults("import sys\nsys.modules['x'] = None\n",
                          allowed_top_level=STDLIB | {"sys"})
        self.assertIn(oi.SYS_MANIPULATION, kinds(found))

    def test_plain_sys_use_is_not_a_fault(self):
        found = oi.faults("import sys\nprint(sys.argv)\n", allowed_top_level=STDLIB | {"sys"})
        self.assertEqual(found, [])


class TestReporting(unittest.TestCase):
    def test_faults_carry_line_numbers(self):
        source = "import json\nimport engine\n"
        found = oi.faults(source, allowed_top_level=STDLIB)
        self.assertEqual(found[0].line, 2)

    def test_several_faults_are_all_reported(self):
        source = "import engine\nimport importlib\nx = eval\n"
        found = oi.faults(source, allowed_top_level=STDLIB | {"importlib"})
        self.assertEqual(len(found), 3)

    def test_faults_are_sorted_by_line(self):
        source = "import a\nimport b\nimport c\n"
        found = oi.faults(source, allowed_top_level=STDLIB)
        self.assertEqual([fault.line for fault in found], [1, 2, 3])

    def test_describe_is_readable(self):
        found = oi.faults("import engine\n", allowed_top_level=STDLIB)
        self.assertEqual(found[0].describe(), "line 1: non-stdlib-import (engine)")

    def test_several_names_on_one_import_each_report(self):
        found = oi.faults("import engine, other\n", allowed_top_level=STDLIB)
        self.assertEqual(len(found), 2)


class TestUnparseableSource(unittest.TestCase):
    def test_it_raises_rather_than_reporting_clean(self):
        """An oracle that does not parse has not been shown to be independent."""
        with self.assertRaises(SyntaxError):
            oi.faults("def broken(:\n", allowed_top_level=STDLIB)


class TestAllowlist(unittest.TestCase):
    def test_an_empty_allowlist_makes_every_import_a_fault(self):
        """The conservative direction, visible immediately rather than silently permissive."""
        found = oi.faults("import json\n", allowed_top_level=frozenset())
        self.assertEqual(kinds(found), {oi.NON_STDLIB})

    def test_stdlib_names_is_available_where_the_interpreter_publishes_it(self):
        names = oi.stdlib_names()
        self.assertIsInstance(names, frozenset)
        if names:
            self.assertIn("json", names)

    def test_a_project_may_permit_an_extra_package(self):
        found = oi.faults("import decimal\nimport numeric_lib\n",
                          allowed_top_level=STDLIB | {"numeric_lib"})
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
