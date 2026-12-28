"""A CLI whose required module is not in the registry exits 2 (bad input), not 1 with a traceback.

Each tool is copied alone into a temporary kit whose registry.json lists only it (and, for dq-assert,
column-classify without column-classify's own dependencies), so the import-time resolve() fails the
way it does in a kit that was copied without a dependency."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _kitpath import resolve  # noqa: E402

# (module, script, argv after the script): each script resolves a required module on import
CASES = [
    ("redact", "redact.py", ["--help"]),
    ("mask-clone", "mask_clone.py", ["--help"]),
    ("recon", "recon.py", ["--help"]),
    ("report-pin", "report_pin.py", ["--help"]),
    ("rag-lite", "rag_lite.py", ["--help"]),
]


def run(script, *argv, cwd):
    p = subprocess.run([sys.executable, "-B", str(script), *map(str, argv)], cwd=str(cwd), capture_output=True,
                       text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    return p.returncode, p.stdout, p.stderr


class MissingDependencyExit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kit = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def kit_with(self, *names):
        """A kit holding copies of `names` only; registry.json lists just those."""
        real = json.loads((resolve("redact", start=HERE).parent.parent / "registry.json").read_text(
            encoding="utf-8"))["modules"]
        modules = {}
        for name in names:
            src = resolve(name, start=HERE)
            shutil.copytree(src, self.kit / name, ignore=shutil.ignore_patterns("tests", "__pycache__"))
            modules[name] = dict(real[name], path=name)
        (self.kit / "registry.json").write_text(json.dumps({"modules": modules}), encoding="utf-8")

    def test_a_missing_required_module_is_exit_2(self):
        for name, script, argv in CASES:
            with self.subTest(module=name):
                self.kit_with(name)
                code, out, err = run(self.kit / name / script, *argv, cwd=self.kit)
                self.assertEqual(code, 2, out + err)
                self.assertIn(f"required module missing", err)
                self.assertNotIn("Traceback", err)
                shutil.rmtree(self.kit / name)

    def test_dq_assert_lazy_loader_catches_column_classify_own_dependencies(self):
        # column-classify is present, but the column-actions it imports is not
        self.kit_with("dq-assert", "column-classify", "sql-text")
        (self.kit / "columns.csv").write_text("table_schema,table_name,column_name\ns,t,email\n", encoding="utf-8")
        (self.kit / "classes.csv").write_text("object\n", encoding="utf-8")
        code, out, err = run(self.kit / "dq-assert" / "dq_assert.py", "bootstrap", "--columns", "columns.csv",
                             "--classified", "classes.csv", "--out", "suite.json", cwd=self.kit)
        self.assertEqual(code, 2, out + err)
        self.assertIn("required module missing", err)
        self.assertNotIn("Traceback", err)


if __name__ == "__main__":
    unittest.main()
