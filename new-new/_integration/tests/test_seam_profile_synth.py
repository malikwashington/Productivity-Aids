"""Seam: data-profile's real output JSON -> synth-data derive -> generate.

A CSV extract is profiled, the profile is the only input to `synth_data.py derive`, and the spec it
writes must generate rows. Also proves a profile taken with --sensitive (top values and min/max
"suppressed") does not leak into the spec or break it."""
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

PROFILE = resolve("data-profile", start=HERE) / "data_profile.py"
SYNTH = resolve("synth-data", start=HERE) / "synth_data.py"

ORDERS = """id,status,amount,created,tenant_key,email
1,open,10.5,2024-01-01,1,a.person@example.com
2,closed,20,2024-02-01,1,b.person@example.com
3,open,,2024-03-01,2,c.person@example.com
4,open,7.25,2024-03-05,2,d.person@example.com
5,pending,12,2024-03-09,1,e.person@example.com
"""


def run(*argv, cwd):
    p = subprocess.run([sys.executable, "-B", *map(str, argv)], cwd=str(cwd), capture_output=True,
                       text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    return p.returncode, p.stdout + p.stderr


class ProfileToSynth(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        with open((self.d / "orders.csv"), "w", encoding="utf-8", newline="\n") as fh:  # write_text(newline=) is 3.10+
            fh.write(ORDERS)

    def tearDown(self):
        self.tmp.cleanup()

    def columns(self, spec):
        return {c["name"]: c for c in spec["tables"][0]["columns"]}

    def test_profile_only_derive_and_generate(self):
        rc, out = run(PROFILE, "profile", "--csv", "orders.csv", "--out-json", "profile.json",
                      "--out-md", "profile.md", cwd=self.d)
        self.assertEqual(rc, 0, out)
        rc, out = run(SYNTH, "derive", "--profile", "profile.json", "--rows", "8", "--out", "spec.json", cwd=self.d)
        self.assertEqual(rc, 0, out)
        spec = json.loads((self.d / "spec.json").read_text(encoding="utf-8"))
        cols = self.columns(spec)
        self.assertEqual(list(cols), ["id", "status", "amount", "created", "tenant_key", "email"])
        self.assertEqual(cols["id"]["generator"], "sequence")
        # a code list becomes a weighted choice of the real codes
        self.assertEqual(cols["status"]["generator"], "choice")
        self.assertEqual(sorted(cols["status"]["values"]), ["closed", "open", "pending"])
        # null_pct 20.0 is a percentage -> null_rate 0.2
        self.assertAlmostEqual(cols["amount"]["null_rate"], 0.2)
        # continuous columns keep a range bounded by the profile, not replayed values
        self.assertEqual(cols["amount"]["generator"], "float_range")
        self.assertEqual((cols["amount"]["min"], cols["amount"]["max"]), (7.25, 20.0))
        self.assertEqual(cols["created"]["generator"], "date_range")
        self.assertEqual((cols["created"]["start"], cols["created"]["end"]), ("2024-01-01", "2024-03-09"))
        self.assertEqual(cols["email"]["generator"], "email")
        rc, out = run(SYNTH, "generate", "--spec", "spec.json", "--format", "csv", "--out", "gen", cwd=self.d)
        self.assertEqual(rc, 0, out)
        with open(self.d / "gen" / "orders.csv", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(r["status"] in {"open", "closed", "pending"} for r in rows))
        self.assertFalse({r["email"] for r in rows} & {"a.person@example.com", "b.person@example.com"})

    def test_sensitive_profile_is_not_replayed(self):
        (self.d / "sensitive.txt").write_text("orders.email\nstatus\n", encoding="utf-8")
        rc, out = run(PROFILE, "profile", "--csv", "orders.csv", "--sensitive", "sensitive.txt",
                      "--out-json", "profile.json", "--out-md", "profile.md", cwd=self.d)
        self.assertEqual(rc, 0, out)
        prof = json.loads((self.d / "profile.json").read_text(encoding="utf-8"))
        self.assertEqual({c["name"]: c["top_values"] for c in prof["tables"][0]["columns"]}["status"], "suppressed")
        rc, out = run(SYNTH, "derive", "--profile", "profile.json", "--out", "spec.json", cwd=self.d)
        self.assertEqual(rc, 0, out)
        text = (self.d / "spec.json").read_text(encoding="utf-8")
        self.assertNotIn("suppressed", text)
        self.assertNotIn("closed", text)
        rc, out = run(SYNTH, "generate", "--spec", "spec.json", "--format", "csv", "--out", "gen", cwd=self.d)
        self.assertEqual(rc, 0, out)

    def test_columns_csv_plus_profile(self):
        rc, out = run(PROFILE, "profile", "--csv", "orders.csv", "--out-json", "profile.json",
                      "--out-md", "profile.md", cwd=self.d)
        self.assertEqual(rc, 0, out)
        (self.d / "columns.csv").write_text(
            "table_schema,table_name,column_name,data_type,is_nullable,ordinal_position\n"
            ",orders,id,bigint,NO,1\n,orders,amount,numeric(12,2),YES,2\n,orders,status,varchar(10),NO,3\n",
            encoding="utf-8")
        rc, out = run(SYNTH, "derive", "--columns", "columns.csv", "--profile", "profile.json",
                      "--out", "spec.json", cwd=self.d)
        self.assertEqual(rc, 0, out)
        cols = self.columns(json.loads((self.d / "spec.json").read_text(encoding="utf-8")))
        self.assertAlmostEqual(cols["amount"]["null_rate"], 0.2)
        self.assertEqual(cols["status"]["generator"], "choice")


if __name__ == "__main__":
    unittest.main()
