"""Seam d: a prod->dev copy made by `redact columns` writes a redaction manifest; segregation-check
accepts that manifest as the evidence for the declared prod->lower data flow, and rejects a
manifest whose envs do not match the flow."""
import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _kitpath import resolve  # noqa: E402

sys.path.insert(0, str(resolve("data-classes", start=HERE)))
from data_classes.policy import parse_policy  # noqa: E402

REDACT = resolve("redact", start=HERE) / "redact.py"
SEG = resolve("segregation-check", start=HERE) / "segregation_check.py"
MODEL = resolve("segregation-check", start=HERE) / "segregation.example.json"
INVENTORY = resolve("segregation-check", start=HERE) / "example" / "inventory.clean.json"

CSV = ("customer_id,contact_email,full_name,region\n"
       "1,a.person@example.com,Ann Example,north\n"
       "2,b.person@example.org,Bob Example,south\n")
CONFIG = {"default_profile": "copy", "profiles": {"copy": {"detectors": "all", "mode": "mask"}}}
DECISION = {"by": "privacy-officer", "justification": "seam fixture: mask contacts, drop names", "covers": ["seam"]}
POLICY = {"version": "seam.1", "classes": {
    "contact": {"severity": "high", "decision": DECISION, "rules": {"dev_copy": "mask"}},
    "person_name": {"severity": "high", "decision": DECISION, "rules": {"dev_copy": "drop"}}}}
CLASSES = {"contact_email": "contact", "full_name": "person_name"}
CSV_FIELDS = ["object", "column", "data_classes", "extends", "overrides", "severity", "matched_on",
              "gated", "gate", "finding", "definition", "policy_version", "policy_sha256"]


def write_classes(path):
    """column_classes.csv as column-classify writes it, under POLICY."""
    policy = parse_policy(POLICY)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n")
        w.writeheader()
        for column, cls in CLASSES.items():
            w.writerow({"object": "crm.customer", "column": column, "data_classes": cls, "extends": "",
                        "overrides": "", "severity": "high", "matched_on": f"name:{column}", "gated": "false",
                        "gate": "", "finding": "unmasked", "definition": "",
                        "policy_version": policy.version, "policy_sha256": policy.sha256})


def run(*argv, cwd=None):
    return subprocess.run([sys.executable, "-B", *map(str, argv)], cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)


class RedactToSegregation(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "prod_extract.csv").write_text(CSV, encoding="utf-8")
        (self.tmp / "redact.json").write_text(json.dumps(CONFIG), encoding="utf-8")
        (self.tmp / "policy.json").write_text(json.dumps(POLICY), encoding="utf-8")
        write_classes(self.tmp / "column_classes.csv")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def redact(self, target_env):
        r = run(REDACT, "columns", "--input", self.tmp / "prod_extract.csv", "--out", self.tmp / "dev_load.csv",
                "--config", self.tmp / "redact.json", "--manifest", self.tmp / "redaction_manifest.json",
                "--classes", self.tmp / "column_classes.csv", "--policy", self.tmp / "policy.json",
                "--destination", "dev_copy",
                "--source-env", "prod", "--target-env", target_env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = (self.tmp / "dev_load.csv").read_text(encoding="utf-8")
        self.assertNotIn("a.person@example.com", out)
        self.assertNotIn("Ann Example", out)

    def model(self, **flow_extra):
        m = json.loads(MODEL.read_text(encoding="utf-8"))
        m["require_redaction_manifest"] = True
        for f in m["flows"]:
            if f["id"] == "F-REDACT-T1":
                f.update(flow_extra)
        p = self.tmp / "segregation.json"
        p.write_text(json.dumps(m), encoding="utf-8")
        return p

    def check(self, model):
        return run(SEG, "check", "--model", model, "--inventory", INVENTORY, "--out", self.tmp / "report")

    def test_manifest_proves_the_flow(self):
        self.redact("dev")
        r = self.check(self.model(redaction_manifest="redaction_manifest.json"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rep = json.loads((self.tmp / "report" / "segregation-report.json").read_text(encoding="utf-8"))
        roles = {e["role"] for x in rep["matrix"] if x.get("tenant") == "t1" for e in x.get("evidence", [])}
        self.assertIn("redaction_manifest", roles)

    def test_mismatched_env_is_rejected(self):
        self.redact("test")
        r = self.check(self.model(redaction_manifest="redaction_manifest.json"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("target_env", r.stdout)

    def test_required_manifest_missing_fails(self):
        r = self.check(self.model())
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("redaction_manifest", r.stdout)


if __name__ == "__main__":
    unittest.main()
