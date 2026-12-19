"""Seam h: access-review's entitlements CSV (built by its AWS normaliser from fixture IAM JSON) is
read by access_review.py itself and by segregation-check --access-review, which applies the SoD
rules: no standing human write in prod, no principal spanning prod and non-prod."""
import csv
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
AR = KIT / "access-review"
SEG = KIT / "segregation-check"


def run(*argv):
    return subprocess.run([sys.executable, "-B", *map(str, argv)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


@unittest.skipUnless((AR / "aws" / "normalize_aws.py").is_file() and (SEG / "segregation_check.py").is_file(),
                     "access-review or segregation-check missing")
class AccessReviewToSegregation(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "map.json").write_text(json.dumps([{"match": "123456789012", "tenant": "t1", "env": "prod"}]))
        r = run(AR / "aws" / "normalize_aws.py", "--auth-details", AR / "aws" / "fixtures" / "auth_details.json",
                "--credential-report", AR / "aws" / "fixtures" / "credential_report.csv",
                "--scope-map", self.tmp / "map.json", "--out", self.tmp / "entitlements.csv")
        self.assertEqual(r.returncode, 0, r.stderr)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def seg(self, csv_path):
        return run(SEG / "segregation_check.py", "check", "--model", SEG / "segregation.example.json",
                   "--inventory", SEG / "example" / "inventory.clean.json", "--access-review", csv_path)

    def rows(self):
        with open(self.tmp / "entitlements.csv", encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def write(self, rows, name):
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
        p = self.tmp / name
        p.write_text(buf.getvalue(), encoding="utf-8")
        return p

    def test_access_review_reads_its_own_csv(self):
        r = run(AR / "access_review.py", "unused", "--entitlements", self.tmp / "entitlements.csv",
                "--as-of", "2030-01-01")
        self.assertIn(r.returncode, (0, 1), r.stderr)          # 2 would mean the CSV shape was rejected

    def test_standing_human_power_user_in_prod_is_a_sod_violation(self):
        r = self.seg(self.tmp / "entitlements.csv")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("sod", r.stdout)
        self.assertIn("standing role PowerUserAccess", r.stdout)

    def test_clean_entitlements_pass_and_cross_env_fails(self):
        rows = [r for r in self.rows() if r["role"] != "PowerUserAccess"]
        r = self.seg(self.write(rows, "clean.csv"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        span = dict(rows[0], env="dev", scope="333333333333")
        r = self.seg(self.write(rows + [span], "span.csv"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("prod and non-prod", r.stdout)


if __name__ == "__main__":
    unittest.main()
