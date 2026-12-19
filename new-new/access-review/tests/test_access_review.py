import contextlib
import csv
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
for v in ("aws", "azure", "gcp"):
    sys.path.insert(0, str(ROOT / v))

import access_review as ar  # noqa: E402
import normalize_aws  # noqa: E402
import normalize_azure  # noqa: E402
import normalize_gcp  # noqa: E402

HEADER = ",".join(ar.COLUMNS)
BASE = [
    "reader@example.com,human,reader,111,tenant-a,prod,2025-01-01,2026-12-10",
    "ops@example.com,human,operator,111,tenant-a,prod,2025-01-01,2026-05-01",
    "deploy-bot,service,deployer,111,tenant-a,prod,2025-01-01,2026-12-17",
    "dev@example.com,human,admin,222,tenant-a,dev,2025-06-01,",
]


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ar.main(argv)
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.ent = self.d / "e.csv"
        self.write(BASE)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def write(self, lines):
        self.ent.write_text(HEADER + "\n" + "\n".join(lines) + "\n", encoding="utf-8")


class TestLoad(Base):
    def test_missing_column_is_exit_2(self):
        self.ent.write_text("principal,role\nx,y\n", encoding="utf-8")
        self.assertEqual(run(["unused", "--entitlements", str(self.ent)])[0], 2)

    def test_bad_type_and_duplicate(self):
        self.write(["x,robot,r,s,t,e,,"])
        self.assertEqual(run(["unused", "--entitlements", str(self.ent)])[0], 2)
        self.write([BASE[0], BASE[0]])
        self.assertEqual(run(["unused", "--entitlements", str(self.ent)])[0], 2)

    def test_hash_ignores_last_used_and_order(self):
        a = ar.load_entitlements(self.ent)
        b = [dict(r, last_used="2030-01-01") for r in reversed(a)]
        self.assertEqual(ar.set_sha256(a), ar.set_sha256(b))
        b[0]["granted_at"] = "2026-01-01"
        self.assertNotEqual(ar.set_sha256(a), ar.set_sha256(b))


class TestAttestAndDiff(Base):
    def test_no_baseline_is_finding(self):
        code, out, _ = run(["diff", "--entitlements", str(self.ent)])
        self.assertEqual(code, 1)
        self.assertIn("NO BASELINE", out)

    def test_attest_then_clean_then_drift(self):
        code, out, _ = run(["attest", "--entitlements", str(self.ent), "--by", "reviewer", "--date", "2026-12-01"])
        self.assertEqual(code, 0)
        att = json.loads((self.d / "attestations.json").read_text())
        self.assertEqual(att["attestations"][0]["sha256"], ar.set_sha256(ar.load_entitlements(self.ent)))
        self.assertEqual(att["attestations"][0]["count"], 4)
        self.assertIsNone(att["attestations"][0]["prev_sha256"])

        self.assertEqual(run(["diff", "--entitlements", str(self.ent)])[0], 0)

        lines = list(BASE)
        lines[2] = "deploy-bot,service,deployer,111,tenant-a,prod,2026-12-05,2026-12-17"  # changed
        del lines[1]                                                                     # removed
        lines.append("new@example.com,human,admin,111,tenant-a,prod,2026-12-10,")         # added
        self.write(lines)
        j = self.d / "diff.json"
        code, out, _ = run(["diff", "--entitlements", str(self.ent), "--json", str(j)])
        self.assertEqual(code, 1)
        self.assertIn("ADDED    new@example.com", out)
        self.assertIn("REMOVED  ops@example.com", out)
        self.assertIn("CHANGED  deploy-bot", out)
        d = json.loads(j.read_text())
        self.assertEqual((len(d["added"]), len(d["removed"]), len(d["changed"])), (1, 1, 1))

        run(["attest", "--entitlements", str(self.ent), "--by", "reviewer", "--date", "2026-12-12"])
        att = json.loads((self.d / "attestations.json").read_text())
        self.assertEqual(len(att["attestations"]), 2)
        self.assertEqual(att["attestations"][1]["prev_sha256"], att["attestations"][0]["sha256"])
        self.assertEqual(run(["diff", "--entitlements", str(self.ent)])[0], 0)

    def test_last_used_change_is_not_drift(self):
        run(["attest", "--entitlements", str(self.ent), "--by", "r", "--date", "2026-12-01"])
        self.write([l.rsplit(",", 1)[0] + ",2026-12-18" for l in BASE])
        self.assertEqual(run(["diff", "--entitlements", str(self.ent)])[0], 0)

    def test_attest_requires_by_and_valid_date(self):
        self.assertEqual(run(["attest", "--entitlements", str(self.ent), "--date", "2026-12-01"])[0], 2)
        self.assertEqual(run(["attest", "--entitlements", str(self.ent), "--by", "r", "--date", "soon"])[0], 2)

    def test_reattest_identical_is_noop(self):
        args = ["attest", "--entitlements", str(self.ent), "--by", "r", "--date", "2026-12-01"]
        run(args)
        code, out, _ = run(args)
        self.assertIn("already attested", out)
        self.assertEqual(len(json.loads((self.d / "attestations.json").read_text())["attestations"]), 1)


class TestUnused(Base):
    def test_unused_and_never_used(self):
        code, out, _ = run(["unused", "--entitlements", str(self.ent), "--days", "90", "--as-of", "2026-12-18"])
        self.assertEqual(code, 1)
        self.assertIn("PROPOSE-REMOVE  ops@example.com", out)
        self.assertIn("dev@example.com (human) admin @ 222 [tenant-a/dev]  never used", out)
        self.assertNotIn("reader@example.com", out)

    def test_recent_never_used_grant_not_flagged(self):
        self.write(["fresh@example.com,human,reader,111,tenant-a,prod,2026-12-01,"])
        self.assertEqual(run(["unused", "--entitlements", str(self.ent), "--as-of", "2026-12-18"])[0], 0)

    def test_config_days_and_relative_paths(self):
        cfg = self.d / "cfg.json"
        cfg.write_text(json.dumps({"entitlements": "e.csv", "unused_days": 1000}), encoding="utf-8")
        self.assertEqual(run(["unused", "--config", str(cfg), "--as-of", "2026-12-18"])[0], 0)


class TestPacket(Base):
    def cfg(self):
        p = self.d / "cfg.json"
        p.write_text(json.dumps({"entitlements": "e.csv", "owners": [
            {"owner": "prod-owner", "match": {"tenant": "tenant-a", "env": "prod"}},
            {"owner": "nonprod owner", "match": {"tenant": "tenant-*"}},
        ]}), encoding="utf-8")
        return str(p)

    def test_packets_per_owner(self):
        out_dir = self.d / "review"
        code, out, _ = run(["packet", "--config", self.cfg(), "--out", str(out_dir), "--as-of", "2026-12-18"])
        self.assertEqual(code, 0)
        prod = (out_dir / "prod-owner.md").read_text()
        nonprod = (out_dir / "nonprod_owner.md").read_text()
        self.assertIn("Grants in scope: 3", prod)
        self.assertIn("human prod write", prod)
        self.assertIn("UNUSED", prod)
        self.assertIn("dev@example.com", nonprod)
        self.assertNotIn("dev@example.com", prod)

    def test_single_owner_and_unknown_owner(self):
        code, out, _ = run(["packet", "--config", self.cfg(), "--owner", "prod-owner"])
        self.assertEqual(code, 0)
        self.assertIn("# Access review packet: prod-owner", out)
        self.assertEqual(run(["packet", "--config", self.cfg(), "--owner", "nobody"])[0], 2)

    def test_new_since_attestation_flag(self):
        run(["attest", "--entitlements", str(self.ent), "--by", "r", "--date", "2026-12-01"])
        self.write(BASE + ["new@example.com,human,reader,111,tenant-a,prod,2026-12-10,2026-12-11"])
        code, out, _ = run(["packet", "--config", self.cfg(), "--owner", "prod-owner"])
        line = [l for l in out.splitlines() if "new@example.com" in l][0]
        self.assertIn("NEW since last attestation", line)

    def test_pipe_in_value_is_escaped(self):
        self.assertEqual(ar.md_cell("a|b"), "a\\|b")


class TestBreakGlass(Base):
    def files(self, events, records):
        e, r = self.d / "ev.jsonl", self.d / "rec.json"
        e.write_text("\n".join(json.dumps(x) for x in events), encoding="utf-8")
        r.write_text(json.dumps(records), encoding="utf-8")
        return ["break-glass", "--events", str(e), "--records", str(r)]

    REC = {"principal": "bg-1", "start": "2026-12-01T03:00:00Z", "end": "2026-12-01T05:00:00Z",
           "ticket": "INC-1", "approver": "ic"}

    def test_covered(self):
        code, out, _ = run(self.files([{"principal": "bg-1", "at": "2026-12-01T04:00:00Z"}], [self.REC]))
        self.assertEqual(code, 0, out)
        self.assertIn("covered", out)

    def test_uncovered_outside_window_or_other_principal(self):
        code, out, _ = run(self.files([{"principal": "bg-1", "at": "2026-12-01T05:00:01Z"},
                                       {"principal": "bg-2", "at": "2026-12-01T04:00:00Z"}], [self.REC]))
        self.assertEqual(code, 1)
        self.assertEqual(out.count("UNCOVERED"), 2)

    def test_record_hygiene(self):
        bad = [dict(self.REC, end="2026-12-01T12:00:00Z"),
               {"principal": "bg-2", "start": "2026-12-02T00:00:00Z", "end": "2026-12-02T01:00:00Z", "approver": "bg-2"}]
        code, out, _ = run(self.files([], bad))
        self.assertEqual(code, 1)
        for tag in ("OVERLONG", "NO-TICKET", "SELF-APPROVED"):
            self.assertIn(tag, out)

    def test_bad_input(self):
        self.assertEqual(run(self.files([{"principal": "bg-1"}], [self.REC]))[0], 2)
        self.assertEqual(run(["break-glass"])[0], 2)


class TestNormalizers(unittest.TestCase):
    def read(self, fn, *args):
        d = Path(tempfile.mkdtemp())
        try:
            out = d / "e.csv"
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(fn(list(args) + ["--out", str(out)]), 0)
            # output must load cleanly in the reviewer
            ar.load_entitlements(out)
            with open(out, encoding="utf-8") as f:
                r = csv.DictReader(f)
                self.assertEqual(r.fieldnames, ar.COLUMNS)
                return list(r)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_aws(self):
        fx = ROOT / "aws" / "fixtures"
        rows = self.read(normalize_aws.main, "--auth-details", str(fx / "auth_details.json"),
                         "--credential-report", str(fx / "credential_report.csv"),
                         "--scope-map", str(fx / "scope_map.json"))
        by = {(r["principal"].rsplit("/", 1)[-1], r["role"]): r for r in rows}
        self.assertEqual(len(rows), 5)
        self.assertEqual(by[("ci-uploader", "UploadOnly")]["principal_type"], "service")
        self.assertEqual(by[("analyst-1", "ReadOnlyAccess via group:readers")]["principal_type"], "human")
        self.assertEqual(by[("AWSReservedSSO_Operator_abc123", "PowerUserAccess")]["principal_type"], "human")
        self.assertEqual(by[("app-runtime", "app-data-rw")]["principal_type"], "service")
        self.assertEqual(by[("app-runtime", "app-data-rw")]["last_used"], "")
        self.assertTrue(all(r["tenant"] == "tenant-a" and r["env"] == "prod" for r in rows))
        self.assertFalse(any("AWSServiceRole" in r["principal"] for r in rows))

    def test_aws_include_service_linked(self):
        rows = self.read(normalize_aws.main, "--auth-details", str(ROOT / "aws" / "fixtures" / "auth_details.json"),
                         "--include-service-linked")
        self.assertTrue(any("AWSServiceRole" in r["principal"] for r in rows))
        user = [r for r in rows if r["principal"].endswith("ci-uploader")][0]
        self.assertEqual(user["principal_type"], "human")  # no report: cannot tell, assume human

    def test_azure(self):
        fx = ROOT / "azure" / "fixtures"
        rows = self.read(normalize_azure.main, "--assignments", str(fx / "assignments.json"),
                         "--last-used", str(fx / "last_used.json"), "--scope-map", str(fx / "scope_map.json"))
        by = {r["principal"]: r for r in rows}
        self.assertEqual(by["reader@example.com"]["env"], "prod")
        self.assertEqual(by["reader@example.com"]["last_used"], "2026-12-10T00:00:00Z")
        self.assertEqual(by["app-deployer"]["principal_type"], "service")
        self.assertEqual(by["app-deployer"]["env"], "dev")
        self.assertEqual(by["00000000-0000-0000-0000-000000000003"]["principal_type"], "service")

    def test_gcp(self):
        fx = ROOT / "gcp" / "fixtures"
        args = ["--policies", str(fx / "policies.json"), "--last-used", str(fx / "last_used.json"),
                "--scope-map", str(fx / "scope_map.json"), "--env", "dev"]
        rows = self.read(normalize_gcp.main, *args)
        self.assertEqual(len(rows), 3)
        sa = [r for r in rows if r["principal_type"] == "service"][0]
        self.assertTrue(sa["principal"].startswith("etl@"))
        self.assertIn("[cond:business-hours]", sa["role"])
        self.assertEqual(sa["last_used"], "2026-12-15T00:00:00Z")
        self.assertTrue(all(r["env"] == "prod" for r in rows))
        pub = self.read(normalize_gcp.main, *(args + ["--include-public"]))
        self.assertTrue(any(r["principal"] == "allUsers" and r["env"] == "dev" for r in pub))


if __name__ == "__main__":
    unittest.main()
