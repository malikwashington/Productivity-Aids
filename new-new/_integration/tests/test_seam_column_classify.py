"""Seam: column-classify's real column_classes.csv -> redact columns, mask-clone plan/run/verify,
sanitize --classes and data-profile --sensitive.

column-classify lives outside new-new (`new stuff/column-classify/`) and is used read-only: it is
run on a fixture and writes only into a temp dir. Every consumer must act on the classified
columns and none may write a classified raw value to its output."""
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
MASK = resolve("mask-clone", start=HERE) / "mask_clone.py"
SANITIZE = resolve("sanitize", start=HERE) / "sanitize.py"
PROFILE = resolve("data-profile", start=HERE) / "data_profile.py"
SAFE = resolve("safe-extract", start=HERE) / "safe_extract.py"

CATALOG = """table,column,definition
sales.customer,customer_id,surrogate key
sales.customer,email,customer email address
sales.customer,phone_number,contact phone
sales.customer,first_name,given name
sales.customer,birth_date,date of birth
sales.customer,status,account status
sales.customer,contact_email,published team mailbox
"""
DDL = "CREATE VIEW sales.customer AS SELECT customer_id, email, phone_number, first_name, birth_date, status, contact_email FROM raw.customer"
DATA = """customer_id,email,phone_number,first_name,birth_date,status,contact_email
1,a.person@example.com,555-0100,Testy,1990-01-02,open,team.one@example.org
2,b.person@example.com,555-0101,Sample,1985-05-06,closed,team.two@example.org
3,not-an-email,555-0102,Demo,1979-11-30,open,team.three@example.org
"""
SENSITIVE = {"email", "phone_number", "first_name", "birth_date"}
# contact_email is classified too, but its config supersedes the release rule with keep (dev_copy stays hmac)
SUPERSEDED = "contact_email"
CONTACT_VALUES = {"team.one@example.org", "team.two@example.org", "team.three@example.org"}
KEY = "0123456789abcdef0123456789abcdef"  # test-only key, obviously fake


def run(*argv, cwd, env=None):
    e = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **(env or {}))
    p = subprocess.run([sys.executable, "-B", *map(str, argv)], cwd=str(cwd), capture_output=True, text=True, env=e)
    return p.returncode, p.stdout + p.stderr


def raw_values():
    rows = list(csv.DictReader(DATA.splitlines()))
    return {r[c] for r in rows for c in SENSITIVE}


def override(destination="release"):
    return {"destination": destination, "action": {"action": "keep"},
            "reason": "published team mailbox, safe to release",
            "decision": {"by": "privacy-officer", "justification": "the mailbox is published on the website",
                         "covers": ["release"]}}


class ColumnClassifySeam(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)
        (cls.d / "catalog.csv").write_text(CATALOG, encoding="utf-8")
        with open((cls.d / "customer.csv"), "w", encoding="utf-8", newline="\n") as fh:  # write_text(newline=) is 3.10+
            fh.write(DATA)
        # column-classify refuses to run without DDL, so the fixture carries one (ungated) view.
        (cls.d / "ddl").mkdir()
        (cls.d / "ddl" / "sales.customer.sql").write_text(DDL, encoding="utf-8")
        # column-classify requires a client policy that defines every class its patterns produce.
        decision = {"by": "privacy-officer", "justification": "fixture policy for the seam test", "covers": ["seam"]}
        # dev_copy rules every copying tool can apply (mask-clone refuses drop). No `llm` rule:
        # redact columns --destination llm then has a class without a rule (a gap).
        rules = {"dev_copy": "null", "release": "drop", "message": "drop"}
        classes = {n: {"severity": "high", "decision": decision, "rules": rules}
                   for n in ("credential", "person_identifier", "person_attribute", "financial", "special_category")}
        policy = {"version": "seam.1", "classes": classes}
        policy["classes"]["person_identifier"] = dict(classes["person_identifier"],
                                                      rules=dict(rules, dev_copy="hmac"))
        cls.classify(policy, "policy.json", "column_classes.csv")
        # the same catalog classified under a policy where person_identifier has no dev_copy rule
        gap = json.loads(json.dumps(policy))
        del gap["classes"]["person_identifier"]["rules"]["dev_copy"]
        cls.classify(gap, "policy-gap.json", "column_classes_gap.csv")
        with open(cls.d / "column_classes.csv", encoding="utf-8", newline="") as fh:
            cls.classes = {r["column"]: r for r in csv.DictReader(fh)}

    @classmethod
    def classify(cls, policy, policy_name, out):
        (cls.d / policy_name).write_text(json.dumps(policy), encoding="utf-8")
        columns = {"sales.customer.contact_email": {"overrides": [override()]}}
        (cls.d / f"classify-{policy_name}").write_text(
            json.dumps({"policy": policy_name, "columns": columns}), encoding="utf-8")
        rc, text = run(CLASSIFY, "--columns", "catalog.csv", "--ddl-dir", "ddl", "--out", out,
                       "--config", f"classify-{policy_name}", "--fail-on", "never", cwd=cls.d)
        if rc != 0:
            raise AssertionError(f"column-classify failed: {text}")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_fixture_is_classified_as_expected(self):
        got = {c for c, r in self.classes.items() if r["data_classes"]}
        self.assertEqual(got, SENSITIVE | {SUPERSEDED})
        # an override for release alone leaves the DDL finding for the other destinations
        self.assertEqual(self.classes[SUPERSEDED]["finding"], "unmasked")
        self.assertEqual([o["destination"] for o in json.loads(self.classes[SUPERSEDED]["overrides"])], ["release"])

    def test_redact_columns(self):
        cfg = {"default_profile": "pipeline", "profiles": {"pipeline": {
            "detectors": "all", "mode": "token", "key_env": "REDACT_TOKEN_KEY"}}}
        (self.d / "redact.json").write_text(json.dumps(cfg), encoding="utf-8")
        rc, out = run(REDACT, "columns", "--input", "customer.csv", "--out", "redacted.csv",
                      "--classes", "column_classes.csv", "--policy", "policy.json", "--destination", "dev_copy",
                      "--config", "redact.json", "--profile", "pipeline",
                      "--manifest", "redact-manifest.json", "--source-env", "prod", "--target-env", "dev",
                      cwd=self.d, env={"REDACT_TOKEN_KEY": KEY})
        self.assertEqual(rc, 0, out)
        text = (self.d / "redacted.csv").read_text(encoding="utf-8")
        for v in raw_values():
            self.assertNotIn(v, text)
        self.assertIn("open", text)  # unclassified columns are kept

    def test_redact_reports_a_gap_for_an_unmapped_class(self):
        cfg = {"profiles": {"p": {"detectors": "all", "mode": "token", "key_env": "REDACT_TOKEN_KEY"}},
               "default_profile": "p"}
        (self.d / "redact-gap.json").write_text(json.dumps(cfg), encoding="utf-8")
        rc, out = run(REDACT, "columns", "--input", "customer.csv", "--out", "gap.csv",
                      "--classes", "column_classes.csv", "--policy", "policy.json", "--destination", "llm",
                      "--config", "redact-gap.json", cwd=self.d, env={"REDACT_TOKEN_KEY": KEY})
        self.assertEqual(rc, 1, out)
        self.assertIn("fail_closed:person_identifier", out)
        self.assertFalse((self.d / "gap.csv").exists())

    def test_mask_clone_plan_run_verify(self):
        cfg = {"key_env": "MASK_CLONE_KEY", "tenant_column": "tenant_id", "require_tenant_filter": False,
               "reference_tables": [], "tables": ["customer"], "primary_keys": {"customer": "customer_id"},
               "joins": []}
        (self.d / "mask-clone.json").write_text(json.dumps(cfg), encoding="utf-8")
        rc, out = run(MASK, "plan", "--classes", "column_classes.csv", "--policy", "policy.json",
                      "--config", "mask-clone.json", "--out", "plan.json", cwd=self.d)
        self.assertEqual(rc, 0, out)
        plan = json.loads((self.d / "plan.json").read_text(encoding="utf-8"))
        self.assertEqual({e["column"] for e in plan["entries"]}, SENSITIVE | {SUPERSEDED})
        self.assertEqual({e["strategy"] for e in plan["entries"]}, {"hmac"})   # the dev_copy rule
        src, tgt = self.d / "src", self.d / "tgt"
        src.mkdir(exist_ok=True)
        with open((src / "customer.csv"), "w", encoding="utf-8", newline="\n") as fh:  # write_text(newline=) is 3.10+
            fh.write(DATA)
        env = {"MASK_CLONE_KEY": KEY}
        rc, out = run(MASK, "run", "--classes", "column_classes.csv", "--policy", "policy.json",
                      "--config", "mask-clone.json",
                      "--source-dir", src, "--target-dir", tgt, "--apply", "--source-env", "prod", "--target-env", "dev", "--manifest", "mask-manifest.json",
                      cwd=self.d, env=env)
        self.assertEqual(rc, 0, out)
        text = (tgt / "customer.csv").read_text(encoding="utf-8")
        for v in raw_values():
            self.assertNotIn(v, text)
        rc, out = run(MASK, "verify", "--classes", "column_classes.csv", "--policy", "policy.json",
                      "--config", "mask-clone.json",
                      "--source-dir", src, "--target-dir", tgt, cwd=self.d, env=env)
        self.assertEqual(rc, 0, out)

    def test_mask_clone_plan_gap_for_unmapped_class(self):
        cfg = {"key_env": "MASK_CLONE_KEY", "tables": ["customer"]}
        (self.d / "mask-gap.json").write_text(json.dumps(cfg), encoding="utf-8")
        rc, out = run(MASK, "plan", "--classes", "column_classes_gap.csv", "--policy", "policy-gap.json",
                      "--config", "mask-gap.json", cwd=self.d)
        self.assertEqual(rc, 1, out)
        self.assertIn("no dev_copy rule for class person_identifier", out)

    def test_mask_clone_refuses_classes_made_under_another_policy(self):
        cfg = {"key_env": "MASK_CLONE_KEY", "tables": ["customer"]}
        (self.d / "mask-stale.json").write_text(json.dumps(cfg), encoding="utf-8")
        rc, out = run(MASK, "plan", "--classes", "column_classes_gap.csv", "--policy", "policy.json",
                      "--config", "mask-stale.json", cwd=self.d)
        self.assertEqual(rc, 2, out)
        self.assertIn("re-run column-classify with this policy", out)

    def redact_release(self, out, manifest):
        cfg = {"default_profile": "p", "profiles": {"p": {"detectors": "all", "mode": "token",
                                                          "key_env": "REDACT_TOKEN_KEY"}}}
        (self.d / "redact-release.json").write_text(json.dumps(cfg), encoding="utf-8")
        return run(REDACT, "columns", "--input", "customer.csv", "--out", out,
                   "--classes", "column_classes.csv", "--policy", "policy.json", "--destination", "release",
                   "--config", "redact-release.json", "--manifest", manifest,
                   "--source-env", "prod", "--target-env", "release", cwd=self.d, env={"REDACT_TOKEN_KEY": KEY})

    def safe_extract(self, out, manifest):
        cfg = {"allowed_columns": ["customer_id", "email", "phone_number", "first_name", "birth_date",
                                   "status", "contact_email"], "classes_object": "sales.customer"}
        (self.d / "safe-extract.json").write_text(json.dumps(cfg), encoding="utf-8")
        return run(SAFE, "--config", "safe-extract.json", "--policy", "policy.json", "--input", "customer.csv",
                   "--classes", "column_classes.csv", "--out", out, "--manifest", manifest,
                   "--source-env", "prod", "--target-env", "release", cwd=self.d)

    def test_superseded_row_same_in_every_tool(self):
        # release: redact columns, safe-extract and data-profile all keep contact_email, drop the rest
        rc, out = self.redact_release("redact-release.csv", "redact-release-manifest.json")
        self.assertEqual(rc, 0, out)
        rc2, out2 = self.safe_extract("extract-same.csv", "extract-same-manifest.json")
        self.assertEqual(rc2, 0, out2)
        for name in ("redact-release.csv", "extract-same.csv"):
            with open(self.d / name, encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual({r[SUPERSEDED] for r in rows}, CONTACT_VALUES, name)
            self.assertEqual(set(rows[0]), {"customer_id", "status", SUPERSEDED}, name)
        rc, out = run(PROFILE, "profile", "--csv", "customer.csv", "--sensitive", "column_classes.csv",
                      "--policy", "policy.json", "--out-json", "profile-same.json", "--out-md", "profile-same.md",
                      cwd=self.d)
        self.assertEqual(rc, 0, out)
        prof = json.loads((self.d / "profile-same.json").read_text(encoding="utf-8"))
        cols = {c["name"]: c for c in prof["tables"][0]["columns"]}
        self.assertFalse(cols[SUPERSEDED]["sensitive"])
        self.assertEqual({n for n, c in cols.items() if c["sensitive"]}, SENSITIVE)
        # dev_copy has no override: mask-clone hmacs contact_email like any person_identifier
        cfg = {"key_env": "MASK_CLONE_KEY", "tenant_column": "tenant_id", "require_tenant_filter": False,
               "reference_tables": [], "tables": ["customer"], "primary_keys": {"customer": "customer_id"},
               "joins": []}
        (self.d / "mask-same.json").write_text(json.dumps(cfg), encoding="utf-8")
        src, tgt = self.d / "src-same", self.d / "tgt-same"
        src.mkdir(exist_ok=True)
        with open((src / "customer.csv"), "w", encoding="utf-8", newline="\n") as fh:  # write_text(newline=) is 3.10+
            fh.write(DATA)
        rc, out = run(MASK, "run", "--classes", "column_classes.csv", "--policy", "policy.json",
                      "--config", "mask-same.json", "--source-dir", src, "--target-dir", tgt, "--apply",
                      "--source-env", "prod", "--target-env", "dev", "--manifest", "mask-same-manifest.json",
                      cwd=self.d, env={"MASK_CLONE_KEY": KEY})
        self.assertEqual(rc, 0, out)
        text = (tgt / "customer.csv").read_text(encoding="utf-8")
        for v in CONTACT_VALUES:
            self.assertNotIn(v, text)
        with open(tgt / "customer.csv", encoding="utf-8", newline="") as fh:
            tokens = [r[SUPERSEDED] for r in csv.DictReader(fh)]
        self.assertEqual(len(set(tokens)), len(CONTACT_VALUES))
        for t in tokens:   # an hmac token: the class label, then hex
            self.assertRegex(t, r"^PERSON_IDENTIFIER_[0-9a-f]{12}$")

    def test_safe_extract_run(self):
        rc, out = self.safe_extract("extract.csv", "extract-manifest.json")
        self.assertEqual(rc, 0, out)
        text = (self.d / "extract.csv").read_text(encoding="utf-8")
        for v in raw_values():
            self.assertNotIn(v, text)
        self.assertIn("open", text)
        manifest = json.loads((self.d / "extract-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["destination"], "release")

    def test_sanitize_never_quarantines_a_classified_raw_value(self):
        rules = {"global": [{"rule": "trim"}],
                 "columns": {"email": [{"rule": "regex", "pattern": "[^@\\s]+@[^@\\s]+\\.[A-Za-z]{2,}",
                                        "on_fail": "reject"}]}}
        (self.d / "sanitize.json").write_text(json.dumps(rules), encoding="utf-8")
        rc, out = run(SANITIZE, "run", "--input", "customer.csv", "--rules", "sanitize.json", "--out", "clean.csv",
                      "--quarantine", "quarantine.csv", "--flags", "flags.csv", "--audit", "audit.json",
                      "--classes", "column_classes.csv", "--policy", "policy.json", "--max-reject-rate", "0.9",
                      cwd=self.d)
        self.assertEqual(rc, 0, out)
        with open(self.d / "quarantine.csv", encoding="utf-8", newline="") as fh:
            q = list(csv.DictReader(fh))
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]["column"], "email")
        self.assertEqual(q[0]["value"], "")          # classified: hash only
        self.assertTrue(q[0]["value_hash"])
        audit = json.loads((self.d / "audit.json").read_text(encoding="utf-8"))
        self.assertEqual(set(audit["classified_columns"]), SENSITIVE | {SUPERSEDED})

    def test_sanitize_and_data_profile_refuse_classes_made_under_another_policy(self):
        (self.d / "sanitize-stale.json").write_text(json.dumps({"global": [{"rule": "trim"}]}), encoding="utf-8")
        rc, out = run(SANITIZE, "run", "--input", "customer.csv", "--rules", "sanitize-stale.json", "--out", "stale.csv",
                      "--classes", "column_classes_gap.csv", "--policy", "policy.json", cwd=self.d)
        self.assertEqual(rc, 2, out)
        self.assertIn("re-run column-classify with this policy", out)
        rc, out = run(PROFILE, "profile", "--csv", "customer.csv", "--sensitive", "column_classes_gap.csv",
                      "--policy", "policy.json", "--out-json", "stale.json", "--out-md", "stale.md", cwd=self.d)
        self.assertEqual(rc, 2, out)
        self.assertIn("re-run column-classify with this policy", out)

    def test_data_profile_suppresses_classified_columns(self):
        rc, out = run(PROFILE, "profile", "--csv", "customer.csv", "--sensitive", "column_classes.csv",
                      "--policy", "policy.json", "--out-json", "profile.json", "--out-md", "profile.md", cwd=self.d)
        self.assertEqual(rc, 0, out)
        prof = json.loads((self.d / "profile.json").read_text(encoding="utf-8"))
        cols = {c["name"]: c for c in prof["tables"][0]["columns"]}
        self.assertEqual({n for n, c in cols.items() if c["sensitive"]}, SENSITIVE)
        for n in SENSITIVE:
            self.assertEqual(cols[n]["top_values"], "suppressed")
            self.assertEqual(cols[n]["min"], "suppressed")
        both = (self.d / "profile.json").read_text(encoding="utf-8") + (self.d / "profile.md").read_text(encoding="utf-8")
        for v in raw_values():
            self.assertNotIn(v, both)


if __name__ == "__main__":
    unittest.main()
