"""Seam f: deploy-promote apply --apply runs its change-window and deploy-evidence hooks; the
hash-chained evidence ledger it leaves verifies with deploy-evidence, and segregation-check --ledger
applies the separation-of-duties rules to it (self-approval, one deploy identity across prod and
non-prod)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
PROMOTE = KIT / "deploy-promote" / "deploy_promote.py"
EVIDENCE = KIT / "deploy-evidence" / "deploy_evidence.py"
SEG = KIT / "segregation-check"
DIGEST = "ab" * 32


def run(*argv, cwd=None):
    env = dict(os.environ, PROMOTE_TRIGGER="pipeline-schedule", PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-B", *map(str, argv)], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180, env=env)


@unittest.skipUnless(PROMOTE.is_file() and EVIDENCE.is_file() and (SEG / "segregation_check.py").is_file()
                     and (KIT / "change-window" / "change_window.py").is_file(),
                     "deploy-promote, deploy-evidence, change-window or segregation-check missing")
class PromoteEvidenceSod(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        cw = self.tmp / "change-window.json"
        cw.write_text(json.dumps({"default_timezone": "UTC", "environments": {"dev": {}, "prod": {}},
                                  "freezes": []}), encoding="utf-8")
        noop = [sys.executable, "-c", "pass"]
        cfg = {"artifact_name": "app", "tenant": "t1", "ledger": "ledger.jsonl", "lock": ".promote.lock",
               "evidence_ledger": "evidence.jsonl", "timeout_seconds": 60,
               "envs": [{"name": "dev", "predecessor": None, "approvals_required": 0, "checks": []},
                        {"name": "prod", "predecessor": "dev", "approvals_required": 1, "checks": []}],
               "deploy": noop, "smoke": noop,
               "hooks": {"change_window_args": ["--config", str(cw)]}}
        self.cfg = self.tmp / "promote.json"
        self.cfg.write_text(json.dumps(cfg), encoding="utf-8")
        self.ledger = self.tmp / "evidence.jsonl"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def promote(self, env, who, *extra):
        r = run(PROMOTE, "apply", "--config", self.cfg, "--artifact", DIGEST, "--to", env, "--who", who,
                "--commit", "c0ffee1", *extra, "--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("change-window: open", r.stdout)
        self.assertIn("evidence: recorded", r.stdout)

    def seg(self):
        return run(SEG / "segregation_check.py", "check", "--model", SEG / "segregation.example.json",
                   "--inventory", SEG / "example" / "inventory.clean.json", "--ledger", self.ledger)

    def test_clean_promotion_passes_every_layer(self):
        self.promote("dev", "t1-dev-deployer", "--committer", "dev-1")
        self.promote("prod", "t1-prod-deployer", "--committer", "dev-1", "--approved-by", "release-approver",
                     "--change-ref", "CHG-1")
        rows = [json.loads(x) for x in self.ledger.read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertEqual([r["env"] for r in rows], ["dev", "prod"])
        self.assertEqual(rows[1]["artifacts"][0]["sha256"], DIGEST)
        self.assertEqual(run(EVIDENCE, "verify", "--ledger", self.ledger).returncode, 0)
        r = run(EVIDENCE, "sod", "--ledger", self.ledger, "--change-ref", "CHG-1")   # the prod change
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.seg()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_self_approval_and_cross_env_identity_fail(self):
        self.promote("dev", "shared-deployer", "--committer", "dev-1")
        self.promote("prod", "shared-deployer", "--committer", "dev-1", "--approved-by", "dev-1",
                     "--change-ref", "CHG-2")
        r = run(EVIDENCE, "sod", "--ledger", self.ledger, "--change-ref", "CHG-2")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        r = self.seg()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("approved their own deploy", r.stdout)
        self.assertIn("across a boundary", r.stdout)

    def test_tampered_ledger_is_unreliable(self):
        self.promote("dev", "t1-dev-deployer", "--committer", "dev-1")
        lines = self.ledger.read_text(encoding="utf-8").splitlines()
        e = json.loads(lines[0])
        e["who"] = "someone-else"
        self.ledger.write_text(json.dumps(e) + "\n", encoding="utf-8")
        self.assertEqual(run(EVIDENCE, "verify", "--ledger", self.ledger).returncode, 1)
        r = self.seg()
        self.assertEqual(r.returncode, 1)
        self.assertIn("chain breaks", r.stdout)


if __name__ == "__main__":
    unittest.main()
