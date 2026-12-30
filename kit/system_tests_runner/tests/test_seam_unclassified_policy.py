"""Seam: the client policy's optional `unclassified` rule, through column-classify into redact
columns, safe-extract, data-profile and mask-clone.

A column the classifier matched nothing in (`status`, `customer_id`) and a column with no row in
column_classes.csv at all (`region`) take the policy's rule for the destination; without the field
they are kept. A tool that cannot apply the rule refuses with exit 2 and names the action."""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _kitpath import resolve  # noqa: E402

CLASSIFY = resolve("column-classify", start=HERE) / "column_classify.py"
REDACT = resolve("redact", start=HERE) / "redact.py"
SAFE = resolve("safe-extract", start=HERE) / "safe_extract.py"
PROFILE = resolve("data-profile", start=HERE) / "data_profile.py"
MASK = resolve("mask-clone", start=HERE) / "mask_clone.py"

CATALOG = """table,column,definition
sales.customer,customer_id,surrogate key
sales.customer,email,customer email address
sales.customer,status,account status
"""
DDL = "CREATE VIEW sales.customer AS SELECT customer_id, email, status FROM raw.customer"
# region is in the extract but not in the catalog, so column_classes.csv has no row for it
DATA = """customer_id,email,status,region
1,a.person@example.com,open,north
2,b.person@example.com,closed,south
"""
UNCLASSIFIED = {"customer_id", "status", "region"}
KEY = "0123456789abcdef0123456789abcdef"  # test-only key, obviously fake
DECISION = {"by": "privacy-officer", "justification": "fixture policy for the seam test", "covers": ["seam"]}


def run(*argv, cwd, env=None):
    e = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **(env or {}))
    p = subprocess.run([sys.executable, "-B", *map(str, argv)], cwd=str(cwd), capture_output=True, text=True, env=e)
    return p.returncode, p.stdout + p.stderr


def policy(unclassified=None):
    rules = {"dev_copy": "null", "release": "drop", "message": "drop", "llm": "drop"}
    doc = {"version": "seam.unclassified.1",
           "classes": {n: {"severity": "high", "decision": DECISION, "rules": rules}
                       for n in ("credential", "person_identifier", "person_attribute", "financial",
                                 "special_category")}}
    if unclassified is not None:
        doc["unclassified"] = unclassified
    return doc


class UnclassifiedPolicySeam(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "catalog.csv").write_text(CATALOG, encoding="utf-8")
        with open((self.d / "customer.csv"), "w", encoding="utf-8", newline="\n") as fh:  # write_text(newline=) is 3.10+
            fh.write(DATA)
        (self.d / "ddl").mkdir()
        (self.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        (self.d / "redact.json").write_text(json.dumps({"default_profile": "p", "profiles": {"p": {
            "detectors": "all", "mode": "token", "key_env": "REDACT_TOKEN_KEY"}}}), encoding="utf-8")
        (self.d / "safe-extract.json").write_text(json.dumps({
            "allowed_columns": ["customer_id", "email", "status", "region"],
            "classes_object": "sales.customer"}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def classify(self, doc):
        (self.d / "policy.json").write_text(json.dumps(doc), encoding="utf-8")
        (self.d / "classify.json").write_text(json.dumps({"policy": "policy.json"}), encoding="utf-8")
        rc, text = run(CLASSIFY, "--columns", "catalog.csv", "--ddl-dir", "ddl", "--out", "column_classes.csv",
                       "--config", "classify.json", "--fail-on", "never", cwd=self.d)
        self.assertEqual(rc, 0, text)
        with open(self.d / "column_classes.csv", encoding="utf-8", newline="") as fh:
            got = {r["column"]: r["data_classes"] for r in csv.DictReader(fh)}
        self.assertEqual(got, {"customer_id": "", "email": "person_identifier", "status": ""})

    def release_headers(self):
        """The header redact columns and safe-extract each write for the release destination."""
        rc, out = run(REDACT, "columns", "--input", "customer.csv", "--out", "redacted.csv",
                      "--classes", "column_classes.csv", "--policy", "policy.json", "--destination", "release",
                      "--config", "redact.json", cwd=self.d, env={"REDACT_TOKEN_KEY": KEY})
        self.assertEqual(rc, 0, out)
        rc, out = run(SAFE, "--config", "safe-extract.json", "--policy", "policy.json", "--input", "customer.csv",
                      "--classes", "column_classes.csv", "--out", "extract.csv", "--manifest", "extract.json",
                      "--source-env", "prod", "--target-env", "release", cwd=self.d)
        self.assertEqual(rc, 0, out)
        heads = {}
        for name in ("redacted.csv", "extract.csv"):
            with open(self.d / name, encoding="utf-8", newline="") as fh:
                heads[name] = set(next(csv.reader(fh)))
        return heads

    def test_unclassified_release_drop_drops_in_both_tools(self):
        self.classify(policy({"release": "drop"}))
        for name, head in self.release_headers().items():
            self.assertEqual(head & UNCLASSIFIED, set(), name)
            self.assertNotIn("email", head, name)

    def test_without_the_field_unclassified_columns_are_kept(self):
        self.classify(policy())
        for name, head in self.release_headers().items():
            self.assertEqual(head & UNCLASSIFIED, UNCLASSIFIED, name)
            self.assertNotIn("email", head, name)

    def test_data_profile_counts_unclassified_columns_as_sensitive(self):
        self.classify(policy({"release": "redact"}))
        rc, out = run(PROFILE, "profile", "--csv", "customer.csv", "--sensitive", "column_classes.csv",
                      "--policy", "policy.json", "--out-json", "profile.json", "--out-md", "profile.md", cwd=self.d)
        self.assertEqual(rc, 0, out)
        cols = {c["name"]: c for c in json.loads((self.d / "profile.json").read_text(encoding="utf-8"))
                ["tables"][0]["columns"]}
        self.assertTrue(cols["status"]["sensitive"])
        self.assertTrue(cols["email"]["sensitive"])

    def test_mask_clone_applies_a_supported_rule_and_refuses_drop(self):
        (self.d / "mask-clone.json").write_text(json.dumps({"key_env": "MASK_CLONE_KEY", "tables": ["customer"]}),
                                                encoding="utf-8")
        self.classify(policy({"dev_copy": "null"}))
        rc, out = run(MASK, "plan", "--classes", "column_classes.csv", "--policy", "policy.json",
                      "--config", "mask-clone.json", "--out", "plan.json", cwd=self.d)
        self.assertEqual(rc, 0, out)
        plan = {e["column"]: e for e in json.loads((self.d / "plan.json").read_text(encoding="utf-8"))["entries"]}
        self.assertEqual((plan["status"]["strategy"], plan["status"]["source"]), ("null", "unclassified"))
        self.classify(policy({"dev_copy": "drop"}))
        rc, out = run(MASK, "plan", "--classes", "column_classes.csv", "--policy", "policy.json",
                      "--config", "mask-clone.json", cwd=self.d)
        self.assertEqual(rc, 2, out)
        self.assertIn("does not support action drop", out)


if __name__ == "__main__":
    unittest.main()
