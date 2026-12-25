import contextlib
import io
import json
import sys
import tempfile
import unittest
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
        self.assertIn("1 test(s) skipped", out)


if __name__ == "__main__":
    unittest.main()
