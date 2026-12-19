"""Offline tests for report_pin.py."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "report_pin.py"
EXAMPLE = ROOT / "report-pin.example.json"


def run(*argv, cwd):
    p = subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, argv)],
                       capture_output=True, text=True, cwd=str(cwd))
    return p.returncode, p.stdout + p.stderr


class ReportPinTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "sql").mkdir()
        (self.d / "sql" / "cat.sch.v1.sql").write_text("SELECT 1", encoding="utf-8")
        (self.d / "rpt.sql").write_text("SELECT * FROM cat.sch.v1", encoding="utf-8")
        self.write_defs("certified")

    def tearDown(self):
        self.tmp.cleanup()

    def write_defs(self, status):
        defs = {"reports": [{"id": "RPT-001", "sql": "rpt.sql", "objects": ["cat.sch.v1"], "status": status}]}
        (self.d / "defs.json").write_text(json.dumps(defs), encoding="utf-8")

    def base(self, cmd):
        return (cmd, "--sql-dir", "sql", "--reports", "defs.json", "--pins", "pins.json")

    def test_definitions_status_alone_is_not_certified(self):
        code, out = run(*self.base("pin"), cwd=self.d)
        self.assertEqual(code, 0, out)
        pins = json.loads((self.d / "pins.json").read_text(encoding="utf-8"))
        self.assertNotEqual(pins["reports"]["RPT-001"]["status"], "certified")
        code, out = run(*self.base("verify"), cwd=self.d)
        self.assertEqual(code, 1, out)
        self.assertIn("uncertified (status claimed in definitions, no certification)", out)

    def test_real_certification_verifies_clean(self):
        run(*self.base("pin"), cwd=self.d)
        code, out = run("certify", "--report", "RPT-001", "--pins", "pins.json", "--by", "tester", cwd=self.d)
        self.assertEqual(code, 0, out)
        code, out = run(*self.base("verify"), cwd=self.d)
        self.assertEqual(code, 0, out)
        self.assertNotIn("uncertified", out)

    def test_show_marks_stale_certification_and_unbound_status(self):
        run(*self.base("pin"), cwd=self.d)
        run("certify", "--report", "RPT-001", "--pins", "pins.json", "--by", "t", cwd=self.d)
        code, out = run("show", "--pins", "pins.json", cwd=self.d)
        self.assertIn("[certified]", out)
        pins = json.loads((self.d / "pins.json").read_text(encoding="utf-8"))
        pins["reports"]["RPT-001"]["sql_sha256"] = "0" * 64      # drifted after certify
        (self.d / "pins.json").write_text(json.dumps(pins), encoding="utf-8")
        code, out = run("show", "--pins", "pins.json", cwd=self.d)
        self.assertNotIn("[certified]", out)
        self.assertIn("LOST CERTIFIED", out)
        pins["reports"]["RPT-001"].update(certified_sha256=None, status="certified")   # legacy pin
        (self.d / "pins.json").write_text(json.dumps(pins), encoding="utf-8")
        code, out = run("show", "--pins", "pins.json", cwd=self.d)
        self.assertNotIn("[certified]", out)
        self.assertIn("uncertified", out)

    def test_help_and_example_run(self):
        code, _ = run("--help", cwd=self.d)
        self.assertEqual(code, 0)
        # the example names templates/ and placeholder objects, so it is read with that folder present
        (self.d / "templates").mkdir()
        (self.d / "templates" / "rpt-001.sql").write_text("SELECT 1", encoding="utf-8")
        code, out = run("pin", "--sql-dir", "sql", "--reports", EXAMPLE, "--pins", self.d / "p.json", cwd=self.d)
        self.assertNotEqual(code, 2, out)


if __name__ == "__main__":
    unittest.main()
