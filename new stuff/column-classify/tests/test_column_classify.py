"""Offline tests for column_classify.py."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "column_classify.py"
EXAMPLE = ROOT / "column-classify.example.json"

CATALOG = "table,column,definition\nsales.customer,email,customer email\nsales.customer,status,state\n"
DDL = "CREATE VIEW sales.customer AS SELECT mask_email(email) AS email, status FROM t"


def run(*argv, cwd):
    p = subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, argv)],
                       capture_output=True, text=True, cwd=str(cwd))
    return p.returncode, p.stdout + p.stderr


class ColumnClassifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "cols.csv").write_text(CATALOG, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_ddl_is_config_error(self):
        code, out = run("--columns", "cols.csv", cwd=self.d)
        self.assertEqual(code, 2)
        self.assertIn("no DDL read; cannot check gates", out)

    def test_empty_ddl_dir_is_config_error(self):
        (self.d / "ddl").mkdir()
        code, out = run("--columns", "cols.csv", "--ddl-dir", "ddl", cwd=self.d)
        self.assertEqual(code, 2)
        self.assertIn("no DDL read; cannot check gates", out)

    def test_missing_ddl_dir_is_config_error(self):
        code, out = run("--columns", "cols.csv", "--ddl-dir", "nope", cwd=self.d)
        self.assertEqual(code, 2, out)
        self.assertIn("--ddl-dir nope is not a folder", out)

    def test_dir_of_empty_sql_files_is_config_error(self):
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text("  \n", encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--ddl-dir", "ddl", cwd=self.d)
        self.assertEqual(code, 2)
        self.assertIn("no DDL read; cannot check gates", out)

    def test_classified_object_without_ddl_fails_default_gate(self):
        (self.d / "cols.csv").write_text(CATALOG + "sales.orders,phone,contact phone\n", encoding="utf-8")
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--ddl-dir", "ddl", cwd=self.d)
        self.assertEqual(code, 1, out)
        self.assertIn("sales.orders.phone", out)
        code, out = run("--columns", "cols.csv", "--ddl-dir", "ddl", "--fail-on", "never", cwd=self.d)
        self.assertEqual(code, 0, out)

    def test_ddl_present_gated_column_passes(self):
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--ddl-dir", "ddl", cwd=self.d)
        self.assertEqual(code, 0, out)

    def test_help_and_example_run(self):
        code, _ = run("--help", cwd=self.d)
        self.assertEqual(code, 0)
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--ddl-dir", "ddl", "--config", EXAMPLE, cwd=self.d)
        self.assertNotEqual(code, 2, out)


if __name__ == "__main__":
    unittest.main()
