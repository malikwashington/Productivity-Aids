"""Seam d: a prod->dev copy made by `redact columns` writes a redaction manifest; segregation-check
accepts that manifest as the evidence for the declared prod->lower data flow, and rejects a
manifest whose envs do not match the flow."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _kitpath import resolve  # noqa: E402

REDACT = resolve("redact", start=HERE) / "redact.py"
SEG = resolve("segregation-check", start=HERE) / "segregation_check.py"
MODEL = resolve("segregation-check", start=HERE) / "segregation.example.json"
INVENTORY = resolve("segregation-check", start=HERE) / "example" / "inventory.clean.json"

CSV = ("customer_id,contact_email,full_name,region\n"
       "1,a.person@example.com,Ann Example,north\n"
       "2,b.person@example.org,Bob Example,south\n")
CONFIG = {"default_profile": "copy", "profiles": {"copy": {
    "detectors": "all", "mode": "mask", "default_action": "keep",
    "columns": {"contact_email": {"action": "mask"}, "full_name": {"action": "drop"}}}}}


def run(*argv, cwd=None):
    return subprocess.run([sys.executable, "-B", *map(str, argv)], cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)


class RedactToSegregation(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "prod_extract.csv").write_text(CSV, encoding="utf-8")
        (self.tmp / "redact.json").write_text(json.dumps(CONFIG), encoding="utf-8")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def redact(self, target_env):
        r = run(REDACT, "columns", "--input", self.tmp / "prod_extract.csv", "--out", self.tmp / "dev_load.csv",
                "--config", self.tmp / "redact.json", "--manifest", self.tmp / "redaction_manifest.json",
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
