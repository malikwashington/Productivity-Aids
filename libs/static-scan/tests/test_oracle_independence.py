"""Tests for oracle_independence.

The defining behaviour: a code loader or a dynamic eval is a fault regardless of what it loads, because
what it loads is not statically knowable — which is the premise of a static check. A suite that only
checked the import list would pass against an oracle that reaches its subject through importlib.

    python3 -B -m unittest discover -s libs/static-scan/tests -t libs/static-scan
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from ground_rules.errors import EmptyInput, InputError
from static_scan import oracle_independence as oi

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
        with self.assertRaises(InputError):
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


class TestSysThroughAnotherDoor(unittest.TestCase):
    """b2 D14: only the literal `sys.path` was seen."""

    def found(self, source, allowed=STDLIB | {"sys", "os", "subprocess"}):
        return {(fault.kind, fault.line) for fault in oi.faults(source, allowed_top_level=allowed)}

    def test_b2_D14_from_sys_import_a_path_name_is_a_fault(self):
        for name in ("path", "modules", "meta_path", "path_hooks"):
            with self.subTest(name=name):
                self.assertEqual(self.found("from sys import %s\n" % name), {(oi.SYS_MANIPULATION, 1)})

    def test_b2_D14_from_sys_import_other_names_is_clean(self):
        self.assertEqual(self.found("from sys import version_info, argv\n"), set())

    def test_b2_D14_a_star_import_of_sys_is_a_fault(self):
        self.assertEqual(self.found("from sys import *\n"), {(oi.SYS_MANIPULATION, 1)})

    def test_b2_D14_an_aliased_sys_is_followed(self):
        self.assertEqual(self.found("import sys as s\ns.path.insert(0, 'x')\n"), {(oi.SYS_MANIPULATION, 2)})
        self.assertEqual(self.found("import sys as s\nt = s\nt.modules['m'] = 1\n"),
                         {(oi.SYS_MANIPULATION, 2), (oi.SYS_MANIPULATION, 3)})

    def test_b2_D14_sys_used_as_a_value_is_a_fault(self):
        self.assertEqual(self.found("import sys\nprint(getattr(sys, 'path'))\n"), {(oi.SYS_MANIPULATION, 2)})
        self.assertEqual(self.found("import sys\nvars(sys)\n"), {(oi.SYS_MANIPULATION, 2)})

    def test_b2_D14_reading_a_harmless_sys_attribute_is_clean(self):
        self.assertEqual(self.found("import sys\nx = sys.version_info\ny = sys.argv\n"), set())

    def test_b2_D14_a_name_that_is_not_sys_is_not_followed(self):
        self.assertEqual(self.found("class sysish:\n    path = 1\nprint(sysish.path)\n"), set())


class TestProcessSpawn(unittest.TestCase):
    """b2 D14: subprocess, ctypes and os spawn functions run code this check cannot read."""

    def found(self, source, allowed=STDLIB | {"subprocess", "ctypes", "os"}):
        return {(fault.kind, fault.line) for fault in oi.faults(source, allowed_top_level=allowed)}

    def test_b2_D14_importing_subprocess_or_ctypes_is_a_fault_even_when_allowed(self):
        self.assertEqual(self.found("import subprocess\n"), {(oi.PROCESS_SPAWN, 1)})
        self.assertEqual(self.found("import ctypes.util\n"), {(oi.PROCESS_SPAWN, 1)})
        self.assertEqual(self.found("from subprocess import run\n"), {(oi.PROCESS_SPAWN, 1)})

    def test_b2_D14_an_os_spawn_function_is_a_fault_through_import_and_through_the_module(self):
        for source in ("from os import system\n", "import os\nos.system('x')\n", "import os as o\no.popen('x')\n",
                       "import os\nos.execvp('a', [])\n", "import os\nos.spawnl(0, 'a')\n",
                       "from os import posix_spawn\n", "import os\nos.fork()\n"):
            with self.subTest(source=source):
                self.assertEqual({kind for kind, _ in self.found(source)}, {oi.PROCESS_SPAWN})

    def test_b2_D14_ordinary_os_use_is_clean(self):
        self.assertEqual(self.found("import os\nx = os.path.join('a', 'b')\ny = os.sep\n"), set())
        self.assertEqual(self.found("from os import path, sep\n"), set())

    def test_b2_D14_a_faulted_spawner_is_a_fault_when_it_is_not_allowed_too(self):
        kinds = {kind for kind, _ in self.found("import subprocess\n", allowed=STDLIB)}
        self.assertEqual(kinds, {oi.PROCESS_SPAWN})


class TestNothingToJudge(unittest.TestCase):
    def test_an_empty_oracle_is_refused_rather_than_clean(self):
        for source in ("", "   \n", "# only a comment\n"):
            with self.subTest(source=source):
                with self.assertRaises(EmptyInput):
                    oi.faults(source, allowed_top_level=STDLIB)

    def test_a_source_that_is_not_text_is_refused(self):
        with self.assertRaises(InputError):
            oi.faults(None, allowed_top_level=STDLIB)

    def test_an_allowlist_that_is_a_lone_string_is_refused(self):
        with self.assertRaises(InputError):
            oi.faults("import json\n", allowed_top_level="json")

    def test_an_empty_allowlist_makes_every_import_a_fault(self):
        self.assertEqual([f.kind for f in oi.faults("import json\n", allowed_top_level=())], [oi.NON_STDLIB])


class TestDottedImportsBindTheirTopLevel(unittest.TestCase):
    def kinds(self, source, allowed):
        return {fault.kind for fault in oi.faults(source, allowed_top_level=allowed)}

    def test_b2_D14_import_os_path_still_binds_os(self):
        self.assertEqual(self.kinds("import os.path\nos.system('x')\n", {"os"}), {oi.PROCESS_SPAWN})

    def test_b2_D14_import_sys_dotted_still_binds_sys(self):
        self.assertEqual(self.kinds("import sys.monitoring\nsys.path.insert(0, 'x')\n", {"sys"}),
                         {oi.SYS_MANIPULATION})

    def test_b2_D14_a_dotted_import_with_an_alias_binds_the_alias_to_the_submodule(self):
        self.assertEqual(self.kinds("import os.path as p\np.join('a')\n", {"os"}), set())


class TestStdlibNamesBeforeThreeTen(unittest.TestCase):
    def test_b2_D14_a_frozen_list_stands_in_where_the_interpreter_has_none(self):
        import sys
        from unittest import mock
        with mock.patch.object(sys, "stdlib_module_names", None, create=True):
            names = oi.stdlib_names()
        for name in ("math", "json", "__future__", "os", "subprocess"):
            self.assertIn(name, names)
        self.assertNotIn("numpy", names)

    def test_b2_D14_the_interpreters_own_list_is_used_when_it_has_one(self):
        import sys
        if hasattr(sys, "stdlib_module_names"):
            self.assertEqual(oi.stdlib_names(), frozenset(sys.stdlib_module_names))
        else:
            self.assertIn("json", oi.stdlib_names())


if __name__ == "__main__":
    unittest.main()
