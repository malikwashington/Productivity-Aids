"""Offline tests for column_classify.py."""
import csv
import json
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


def decision():
    return {"by": "privacy-officer", "justification": "release of this field was reviewed", "covers": ["release"]}


def policy_doc(version="v1"):
    rules = {"dev_copy": "drop", "release": "drop", "message": "drop", "llm": "drop"}
    return {"version": version, "classes": {
        name: {"severity": "high", "decision": decision(), "rules": rules}
        for name in ("credential", "person_identifier", "person_attribute", "financial", "special_category")}}


def write_config(d, name="cc.json", policy="policy.json", **extra):
    (d / "policy.json").write_text(json.dumps(policy_doc()), encoding="utf-8")
    cfg = {"policy": policy, **extra}
    (d / name).write_text(json.dumps(cfg), encoding="utf-8")
    return d / name


def run(*argv, cwd):
    p = subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, argv)],
                       capture_output=True, text=True, cwd=str(cwd))
    return p.returncode, p.stdout + p.stderr


class ColumnClassifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "cols.csv").write_text(CATALOG, encoding="utf-8")
        write_config(self.d)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_ddl_is_config_error(self):
        code, out = run("--columns", "cols.csv", "--config", "cc.json", cwd=self.d)
        self.assertEqual(code, 2)
        self.assertIn("no DDL read; cannot check gates", out)

    def test_empty_ddl_dir_is_config_error(self):
        (self.d / "ddl").mkdir()
        code, out = run("--columns", "cols.csv", "--config", "cc.json", "--ddl-dir", "ddl", cwd=self.d)
        self.assertEqual(code, 2)
        self.assertIn("no DDL read; cannot check gates", out)

    def test_missing_ddl_dir_is_config_error(self):
        code, out = run("--columns", "cols.csv", "--config", "cc.json", "--ddl-dir", "nope", cwd=self.d)
        self.assertEqual(code, 2, out)
        self.assertIn("--ddl-dir nope is not a folder", out)

    def test_dir_of_empty_sql_files_is_config_error(self):
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text("  \n", encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--config", "cc.json", "--ddl-dir", "ddl", cwd=self.d)
        self.assertEqual(code, 2)
        self.assertIn("no DDL read; cannot check gates", out)

    def test_classified_object_without_ddl_fails_default_gate(self):
        (self.d / "cols.csv").write_text(CATALOG + "sales.orders,phone,contact phone\n", encoding="utf-8")
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--config", "cc.json", "--ddl-dir", "ddl", cwd=self.d)
        self.assertEqual(code, 1, out)
        self.assertIn("sales.orders.phone", out)
        code, out = run("--columns", "cols.csv", "--config", "cc.json", "--ddl-dir", "ddl", "--fail-on", "never", cwd=self.d)
        self.assertEqual(code, 0, out)

    def test_ddl_present_gated_column_passes(self):
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--config", "cc.json", "--ddl-dir", "ddl", cwd=self.d)
        self.assertEqual(code, 0, out)

    def test_help_and_example_run(self):
        code, _ = run("--help", cwd=self.d)
        self.assertEqual(code, 0)
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        (self.d / "example.json").write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
        (self.d / "client-policy.json").write_text(json.dumps(policy_doc()), encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--ddl-dir", "ddl", "--config", "example.json", cwd=self.d)
        self.assertNotEqual(code, 2, out)

    def test_allowlist_key_is_exit_2(self):
        write_config(self.d, "old.json", allowlist=["sales.customer.email"])
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--ddl-dir", "ddl", "--config", "old.json", cwd=self.d)
        self.assertEqual(code, 2, out)
        self.assertIn("allowlist is now a supersede override with a reason: columns.<name>.overrides", out)

    def test_no_config_is_exit_2_naming_policy(self):
        code, out = run("--columns", "cols.csv", cwd=self.d)
        self.assertEqual(code, 2, out)
        self.assertIn("policy", out)

    def test_config_without_policy_is_exit_2(self):
        (self.d / "nopol.json").write_text("{}", encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--config", "nopol.json", cwd=self.d)
        self.assertEqual(code, 2, out)
        self.assertIn('"policy"', out)

    def test_unknown_class_in_patterns_is_exit_2(self):
        # the policy defines no person_identifier, which the pattern for `email` produces
        doc = policy_doc()
        del doc["classes"]["person_identifier"]
        (self.d / "policy.json").write_text(json.dumps(doc), encoding="utf-8")
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--ddl-dir", "ddl", "--config", "cc.json", cwd=self.d)
        self.assertEqual(code, 2, out)
        self.assertIn("person_identifier", out)
        self.assertIn("not in the policy", out)

    def test_override_marks_superseded_and_written_row_carries_policy(self):
        (self.d / "cols.csv").write_text(CATALOG + "sales.customer,contact_email,mail\n", encoding="utf-8")
        override = {"destination": "release", "action": {"action": "keep"},
                    "reason": "published business address", "decision": decision()}
        write_config(self.d, "cc2.json", columns={"sales.customer.contact_email": {"overrides": [override]}})
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--ddl-dir", "ddl", "--config", "cc2.json",
                        "--out", "classes.csv", cwd=self.d)
        self.assertEqual(code, 0, out)
        with open(self.d / "classes.csv", encoding="utf-8", newline="") as fh:
            rows = {r["column"]: r for r in csv.DictReader(fh)}
        self.assertEqual(rows["contact_email"]["finding"], "superseded")
        self.assertEqual(json.loads(rows["contact_email"]["overrides"])[0]["destination"], "release")
        self.assertTrue(rows["email"]["policy_sha256"].startswith("sha256:"))
        self.assertEqual(rows["email"]["policy_version"], "v1")

    def test_override_without_reason_is_exit_2(self):
        override = {"destination": "release", "action": {"action": "keep"}, "decision": decision()}
        write_config(self.d, "cc3.json", columns={"sales.customer.email": {"overrides": [override]}})
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        code, out = run("--columns", "cols.csv", "--ddl-dir", "ddl", "--config", "cc3.json", cwd=self.d)
        self.assertEqual(code, 2, out)
        self.assertIn("reason", out)

    def test_module_json_exports_reader(self):
        mod = json.loads((ROOT / "module.json").read_text(encoding="utf-8"))
        self.assertEqual(mod["exports"], {"column_classify": "column_classify.py"})
        self.assertEqual(mod["depends_on"], ["data-classes", "column-actions"])


if __name__ == "__main__":
    unittest.main()
