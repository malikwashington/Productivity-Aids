import contextlib
import io
import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

import check_all  # noqa: E402


def run_cli(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = check_all.main(list(args))
    return code, out.getvalue()


class CheckAllTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def module(self, rel, name, test_body=None):
        folder = self.root / rel
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "module.json").write_text(json.dumps({"name": name}), encoding="utf-8")
        if test_body:
            (folder / "tests").mkdir()
            (folder / "tests" / "test_it.py").write_text(test_body, encoding="utf-8")
        return folder

    def write_registry(self, modules):
        (self.root / "registry.json").write_text(json.dumps({"version": 1, "modules": modules}), encoding="utf-8")

    def test_stale_registry_fails_check_all(self):
        self.module("alpha", "alpha")
        self.write_registry({})
        code, out = run_cli("--root", str(self.root), "--only", "registry")
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)

    def test_skip_counts_as_failure_with_flag(self):
        self.module("alpha", "alpha", (
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_passes(self):\n        pass\n"
            "    def test_skips(self):\n        self.skipTest('not here')\n"))
        self.write_registry({"alpha": {"path": "alpha", "exports": {}, "depends_on": [],
                                       "optional_depends_on": []}})
        code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out)
        code, out = run_cli("--root", str(self.root), "--only", "tests", "--fail-on-skip")
        self.assertEqual(code, 1, out)
        self.assertIn("tests 1", out)

    LEAKY = ("import unittest\n"
             "class T(unittest.TestCase):\n"
             "    def test_leaks(self):\n        f = open(__file__)\n        self.assertTrue(f)\n")
    CLEAN = "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n"

    def entry(self, rel):
        return {"path": rel, "exports": {}, "depends_on": [], "optional_depends_on": []}

    def listed(self, body, line="alpha  # reason"):
        self.module("alpha", "alpha", body)
        self.write_registry({"alpha": self.entry("alpha")})
        f = self.root / "guardrails" / "registry"
        f.mkdir(parents=True)
        (f / "known-resource-leaks.txt").write_text(line + "\n", encoding="utf-8")

    def test_unlisted_leak_fails(self):
        self.module("alpha", "alpha", self.LEAKY)
        self.write_registry({"alpha": self.entry("alpha")})
        code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 1, out)

    def test_listed_leak_warns_not_fails(self):
        self.listed(self.LEAKY)
        code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out)
        self.assertIn("known leak: alpha", out)

    def test_listed_module_that_no_longer_leaks_is_a_finding(self):
        self.listed(self.CLEAN)
        with mock.patch.object(check_all, "STRICT_LEAKS", True):
            code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 1, out)
        self.assertIn("remove alpha from known-resource-leaks.txt", out)

    def test_no_longer_leaking_is_not_enforced_before_3_10(self):
        # I7: 3.9 raises fewer ResourceWarnings, so a listed module can run clean there and still leak
        self.listed(self.CLEAN)
        with mock.patch.object(check_all, "STRICT_LEAKS", False):
            code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out)
        self.assertIn("known leak: alpha", out)
        self.assertEqual(check_all.STRICT_LEAKS, sys.version_info >= (3, 10))

    def test_unknown_name_in_leak_list_is_exit_2(self):
        self.listed(self.CLEAN, "nosuch  # reason")
        with contextlib.redirect_stderr(io.StringIO()):
            code, _ = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 2)

    def test_all_skipped_suite_counts_as_skips(self):
        self.module("alpha", "alpha", (
            "import unittest\nclass T(unittest.TestCase):\n"
            "    def test_skips(self):\n        self.skipTest('x')\n"))
        self.write_registry({"alpha": self.entry("alpha")})
        code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out)
        self.assertIn("tests 1", out)
        code, _ = run_cli("--root", str(self.root), "--only", "tests", "--fail-on-skip")
        self.assertEqual(code, 1)

    def test_tools_are_found_by_registry_name(self):
        modules = json.loads((REPO_ROOT / "registry.json").read_text(encoding="utf-8"))["modules"]
        for name, rel in (("integration", "run_all.py"), ("devtools", "run_tests.py"),
                          ("markdown-checks", "check-body-links.py"), ("registry", "path_lint.py")):
            self.assertEqual(check_all.tool(name, rel), REPO_ROOT / modules[name]["path"] / rel)
            self.assertTrue(check_all.tool(name, rel).is_file())
        with self.assertRaises(SystemExit):
            check_all.tool("no-such-module", "x.py")

    def test_integration_suite_is_not_run_twice(self):
        self.module("integration", "integration", self.CLEAN)
        self.module("alpha", "alpha", self.CLEAN)
        self.write_registry({"integration": self.entry("integration"), "alpha": self.entry("alpha")})
        code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out)
        self.assertIn("tests: alpha", out)
        self.assertNotIn("tests: integration", out)


if __name__ == "__main__":
    unittest.main()
