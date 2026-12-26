"""Seam: a prod->dev copy made by `mask-clone run --apply` writes a manifest; segregation-check
accepts it as the evidence for the declared prod->lower data flow, and rejects a manifest whose
envs do not match the flow."""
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

MASK = resolve("mask-clone", start=HERE) / "mask_clone.py"
SEG = resolve("segregation-check", start=HERE) / "segregation_check.py"
MODEL = resolve("segregation-check", start=HERE) / "segregation.example.json"
INVENTORY = resolve("segregation-check", start=HERE) / "example" / "inventory.clean.json"

KEY = "0123456789abcdef0123456789abcdef"  # test-only key, obviously fake
CONFIG = {"key_env": "MASK_CLONE_KEY", "tenant_column": "tenant_id", "reference_tables": [],
          "tables": ["customer"], "primary_keys": {"customer": "customer_id"},
          "strategies_by_class": {"person_identifier": "hmac"},
          "strategies_by_column": {"customer.customer_id": {"strategy": "hmac", "label": "CUSTOMER"},
                                   "customer.email": {"strategy": "synth", "kind": "email"}}}


def run(*argv, env=None):
    return subprocess.run([sys.executable, "-B", *map(str, argv)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120, env=env)


class MaskCloneToSegregation(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "src").mkdir()
        with open(self.tmp / "src" / "customer.csv", "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["customer_id", "email", "tenant_id"])
            w.writerow(["1", "a.person@example.com", "T1"])
            w.writerow(["2", "b.person@example.org", "T1"])
        with open(self.tmp / "classes.csv", "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["table", "column", "data_class"])
            w.writerow(["customer", "customer_id", "person_identifier"])
            w.writerow(["customer", "email", "person_identifier"])
        (self.tmp / "mask.json").write_text(json.dumps(CONFIG), encoding="utf-8")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def clone(self, target_env):
        env = dict(os.environ, MASK_CLONE_KEY=KEY)
        r = run(MASK, "run", "--classes", self.tmp / "classes.csv", "--config", self.tmp / "mask.json",
                "--source-dir", self.tmp / "src", "--target-dir", self.tmp / "tgt", "--apply",
                "--manifest", self.tmp / "redaction_manifest.json",
                "--source-env", "prod", "--target-env", target_env, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = (self.tmp / "tgt" / "customer.csv").read_text(encoding="utf-8")
        self.assertNotIn("a.person@example.com", out)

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

    def test_segregation_check_accepts_mask_clone_manifest(self):
        self.clone("dev")
        r = self.check(self.model(redaction_manifest="redaction_manifest.json"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rep = json.loads((self.tmp / "report" / "segregation-report.json").read_text(encoding="utf-8"))
        roles = {e["role"] for x in rep["matrix"] if x.get("tenant") == "t1" for e in x.get("evidence", [])}
        self.assertIn("redaction_manifest", roles)

    def test_mismatched_env_is_rejected(self):
        self.clone("test")
        r = self.check(self.model(redaction_manifest="redaction_manifest.json"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("target_env", r.stdout)


if __name__ == "__main__":
    unittest.main()
