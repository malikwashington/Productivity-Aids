"""Seam: every privacy tool that writes a redaction manifest writes one segregation-check accepts.

redact columns, mask-clone run --apply and safe-extract each write a manifest through column-actions'
one writer. Each is fed to segregation-check as the evidence for a prod->dev flow; a manifest that
loses `kind`, `flow` or `outputs[].sha256` would fail closed there, unnoticed until an audit.
sanitize, data-profile, tenant-isolation and dq-assert write no redaction manifest, so they are not
covered here (test_other_privacy_tools_write_no_manifest pins that)."""
import csv
import json
import os
import re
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
MASK = resolve("mask-clone", start=HERE) / "mask_clone.py"
SAFE = resolve("safe-extract", start=HERE) / "safe_extract.py"
SEG = resolve("segregation-check", start=HERE) / "segregation_check.py"
MODEL = resolve("segregation-check", start=HERE) / "segregation.example.json"
INVENTORY = resolve("segregation-check", start=HERE) / "example" / "inventory.clean.json"
NO_MANIFEST = ("sanitize", "data-profile", "tenant-isolation", "dq-assert")

KEY = "0123456789abcdef0123456789abcdef"  # test-only key, obviously fake
DECISION = {"by": "privacy-officer", "justification": "seam fixture: tokenise ids, drop contacts", "covers": ["seam"]}
POLICY = {"version": "seam.1", "classes": {
    "person_identifier": {"severity": "high", "decision": DECISION,
                          "rules": {"dev_copy": {"action": "hmac", "label": "CUSTOMER"}, "release": "drop"}}}}
CSV_FIELDS = ["object", "column", "data_classes", "extends", "overrides", "severity", "matched_on",
              "gated", "gate", "finding", "definition", "policy_version", "policy_sha256"]
HEADER = ["customer_id", "email", "region", "tenant_id"]
ROWS = [["1", "a.person@example.com", "north", "T1"], ["2", "b.person@example.org", "south", "T1"]]


def write_classes(path):
    """column_classes.csv as column-classify writes it, under POLICY."""
    policy = parse_policy(POLICY)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n")
        w.writeheader()
        for column in ("customer_id", "email"):
            w.writerow({"object": "crm.customer", "column": column, "data_classes": "person_identifier",
                        "extends": "", "overrides": "", "severity": "high", "matched_on": f"name:{column}",
                        "gated": "false", "gate": "", "finding": "unmasked", "definition": "",
                        "policy_version": policy.version, "policy_sha256": policy.sha256})


def run(*argv, env=None):
    return subprocess.run([sys.executable, "-B", *map(str, argv)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120,
                          env=dict(os.environ, **(env or {})))


class PrivacyManifestsPassSegregationCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmpdir.name)
        d = cls.d
        write_classes(d / "classes.csv")
        (d / "policy.json").write_text(json.dumps(POLICY), encoding="utf-8")
        with open(d / "customer.csv", "w", encoding="utf-8", newline="") as fh:
            csv.writer(fh, lineterminator="\n").writerows([HEADER, *ROWS])
        (d / "src").mkdir()
        (d / "src" / "customer.csv").write_bytes((d / "customer.csv").read_bytes())
        (d / "redact.json").write_text(json.dumps(
            {"default_profile": "p", "profiles": {"p": {"detectors": "all", "mode": "token",
                                                        "key_env": "REDACT_TOKEN_KEY"}}}), encoding="utf-8")
        (d / "mask.json").write_text(json.dumps(
            {"key_env": "MASK_CLONE_KEY", "tenant_column": "tenant_id", "reference_tables": [],
             "tables": ["customer"], "primary_keys": {"customer": "customer_id"}}), encoding="utf-8")
        (d / "safe.json").write_text(json.dumps(
            {"allowed_columns": ["customer_id", "email", "region", "tenant_id"], "classes_object": "crm.customer"}),
            encoding="utf-8")
        flow = ("--source-env", "prod", "--target-env", "dev")
        cls.runs = {
            "redact": run(REDACT, "columns", "--input", d / "customer.csv", "--out", d / "redacted.csv",
                          "--config", d / "redact.json", "--manifest", d / "redact-manifest.json",
                          "--classes", d / "classes.csv", "--policy", d / "policy.json",
                          "--destination", "dev_copy", *flow, env={"REDACT_TOKEN_KEY": KEY}),
            "mask-clone": run(MASK, "run", "--classes", d / "classes.csv", "--policy", d / "policy.json",
                              "--config", d / "mask.json", "--source-dir", d / "src", "--target-dir", d / "tgt",
                              "--apply", "--manifest", d / "mask-manifest.json", *flow,
                              env={"MASK_CLONE_KEY": KEY}),
            "safe-extract": run(SAFE, "--config", d / "safe.json", "--policy", d / "policy.json",
                                "--input", d / "customer.csv", "--classes", d / "classes.csv",
                                "--out", d / "extract.csv", "--manifest", d / "extract-manifest.json", *flow),
        }
        cls.manifests = {"redact": "redact-manifest.json", "mask-clone": "mask-manifest.json",
                         "safe-extract": "extract-manifest.json"}

    @classmethod
    def tearDownClass(cls):
        cls.tmpdir.cleanup()

    def segregation(self, manifest):
        m = json.loads(MODEL.read_text(encoding="utf-8"))
        m["require_redaction_manifest"] = True
        for f in m["flows"]:
            if f["id"] == "F-REDACT-T1":
                f["redaction_manifest"] = manifest
        (self.d / "segregation.json").write_text(json.dumps(m), encoding="utf-8")
        return run(SEG, "check", "--model", self.d / "segregation.json", "--inventory", INVENTORY,
                   "--out", self.d / "report")

    def test_every_privacy_manifest_passes_segregation_check(self):
        for tool, manifest in self.manifests.items():
            with self.subTest(tool=tool):
                r = self.runs[tool]
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                man = json.loads((self.d / manifest).read_text(encoding="utf-8"))
                self.assertEqual(man["kind"], "redaction-manifest")
                seg = self.segregation(manifest)
                self.assertEqual(seg.returncode, 0, seg.stdout + seg.stderr)
                rep = json.loads((self.d / "report" / "segregation-report.json").read_text(encoding="utf-8"))
                roles = {e["role"] for x in rep["matrix"] if x.get("tenant") == "t1" for e in x.get("evidence", [])}
                self.assertIn("redaction_manifest", roles)

    def test_other_privacy_tools_write_no_manifest(self):
        for tool in NO_MANIFEST:
            files = [p for p in resolve(tool, start=HERE).glob("*.py")]
            self.assertTrue(files, tool)
            for p in files:
                text = p.read_text(encoding="utf-8")
                self.assertIsNone(re.search(r"write_manifest|redaction-manifest|add_argument\(\"--manifest\"", text),
                                  f"{tool}: {p.name} writes a redaction manifest; add it to the seam")

    def test_manifest_with_wrong_target_env_is_rejected(self):
        env_run = run(SAFE, "--config", self.d / "safe.json", "--policy", self.d / "policy.json",
                      "--input", self.d / "customer.csv", "--classes", self.d / "classes.csv",
                      "--out", self.d / "extract-test.csv", "--manifest", self.d / "extract-test-manifest.json",
                      "--source-env", "prod", "--target-env", "test")
        self.assertEqual(env_run.returncode, 0, env_run.stdout + env_run.stderr)
        seg = self.segregation("extract-test-manifest.json")
        self.assertEqual(seg.returncode, 1, seg.stdout + seg.stderr)


class PrivacyPack(unittest.TestCase):
    def test_privacy_pack_lists_the_fold_modules(self):
        packs = HERE.parents[2] / "packs"  # path-lint: allow packs/ is a data folder, not a module
        pack = json.loads((packs / "privacy.json").read_text(encoding="utf-8"))
        self.assertEqual(pack["name"], "privacy")
        self.assertEqual(pack["modules"], sorted(pack["modules"]))
        want = {"column-actions", "column-classify", "data-classes", "mask-clone", "redact", "safe-extract"}
        self.assertLessEqual(want, set(pack["modules"]))
        for name in pack["modules"]:
            resolve(name, start=HERE)   # every listed module is in the registry


if __name__ == "__main__":
    unittest.main()
