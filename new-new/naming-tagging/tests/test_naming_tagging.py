"""Offline tests for naming_tagging.py, the vendor limits files and the Terraform module's shape."""
import datetime as dt
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

MOD = Path(__file__).resolve().parents[1]
FIX = MOD / "tests" / "fixtures"
sys.path.insert(0, str(MOD))
import naming_tagging as nt  # noqa: E402

TODAY = dt.date(2026, 12, 18)
GOOD_TAGS = {"owner": "team-data", "env": "dev", "tenant": "tenant-a", "cost_center": "cc-1001",
             "data_class": "internal", "managed_by": "terraform", "expires": "2027-03-01"}


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = nt.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.cfg = nt.load_config(FIX / "naming.json")


class TestName(Base):
    def test_render_default_and_region_code(self):
        self.assertEqual(nt.render(self.cfg, {"env": "dev", "region": "us-east-1", "component": "api", "nn": "1"}),
                         "ex-billing-dev-use1-api-01")

    def test_render_separator_per_kind(self):
        rc, out, _ = run("name", "--config", str(FIX / "naming.json"), "--vendor", "azure", "--kind", "storage_account",
                         "--env", "dev", "--region", "eastus", "--component", "data", "--nn", "1")
        self.assertEqual((rc, out.strip()), (0, "exbillingdeveusdata01"))
        rc, out, _ = run("name", "--config", str(FIX / "naming.json"), "--vendor", "gcp", "--kind", "bigquery_dataset",
                         "--env", "dev", "--region", "us-central1", "--component", "raw", "--nn", "2")
        self.assertEqual((rc, out.strip()), (0, "ex_billing_dev_usc1_raw_02"))

    def test_render_over_limit_exits_1(self):
        rc, out, err = run("name", "--config", str(FIX / "naming.json"), "--vendor", "azure", "--kind", "storage_account",
                           "--env", "stage", "--region", "westeurope", "--component", "analytics", "--nn", "1",
                           "--var", "app=warehouse")
        self.assertEqual(rc, 1)
        self.assertIn("length", err)

    def test_missing_segment_exits_2(self):
        rc, _, err = run("name", "--config", str(FIX / "naming.json"), "--vendor", "aws", "--kind", "s3_bucket", "--env", "dev")
        self.assertEqual(rc, 2)
        self.assertIn("no value for", err)

    def test_unknown_kind_exits_2(self):
        rc, _, _ = run("check", "--config", str(FIX / "naming.json"), "--vendor", "aws", "--kind", "nope", "--name", "x")
        self.assertEqual(rc, 2)


class TestVendorLimits(Base):
    def probs(self, vendor, kind, name):
        return nt.check_name(self.cfg, vendor, kind, name)[0]

    def test_s3_rules(self):
        self.assertEqual(self.probs("aws", "s3_bucket", "ex-billing-dev-use1-raw-01"), [])
        for bad in ("ab", "x" * 64, "ex_billing_dev_use1_raw_01", "Ex-billing-dev-use1-raw-01", "a..b", "192.168.1.10", "-abc"):
            self.assertTrue(any(p.startswith("aws s3_bucket") for p in self.probs("aws", "s3_bucket", bad)), bad)

    def test_azure_storage_and_key_vault(self):
        self.assertEqual(self.probs("azure", "storage_account", "exbillingdeveusdata01"), [])
        self.assertTrue(any("length" in p for p in self.probs("azure", "storage_account", "exbillingdeveusdata01xxxx")))
        self.assertTrue(any("characters" in p for p in self.probs("azure", "storage_account", "ex-billing-dev")))
        self.assertEqual(self.probs("azure", "key_vault", "ex-billing-dev-eus-kv-01"), [])
        self.assertTrue(any("length" in p for p in self.probs("azure", "key_vault", "ex-billing-stage-eus-kv-01")))
        self.assertTrue(any("forbidden" in p for p in self.probs("azure", "key_vault", "ex--billing")))

    def test_convention_segments(self):
        p = self.probs("aws", "s3_bucket", "ex-billing-qa-use1-raw-01")
        self.assertEqual(p, ["does not follow the convention {org}-{app}-{env}-{region}-{component}-{nn}"])
        self.assertEqual(nt.check_name(self.cfg, "aws", "s3_bucket", "ex-billing-prod-use1-raw-07")[1]["env"], "prod")

    def test_gcp_labels(self):
        self.assertEqual(nt.check_tags(self.cfg, "gcp", GOOD_TAGS, today=TODAY), [])
        bad = dict(GOOD_TAGS, owner="Team.Data", Cost="x", long="a" * 64)
        p = nt.check_tags(self.cfg, "gcp", bad, today=TODAY)
        self.assertTrue(any("'owner' value breaks gcp" in x for x in p))
        self.assertTrue(any("key 'Cost' breaks gcp" in x for x in p))
        self.assertTrue(any("'long' value breaks gcp" in x for x in p))

    def test_limits_files_well_formed(self):
        for v in nt.VENDORS:
            lim = nt.load_limits(v)
            self.assertEqual(lim["vendor"], v)
            for kind, r in lim["kinds"].items():
                self.assertLessEqual(r["min"], r["max"], kind)
                re.compile(r["pattern"])
                [re.compile(f) for f in r.get("forbid", [])]
            for tf, m in lim["terraform"].items():
                self.assertIn(m["kind"], lim["kinds"], tf)
                self.assertEqual(nt.vendor_of(tf), v, tf)


class TestTags(Base):
    def test_good(self):
        self.assertEqual(nt.check_tags(self.cfg, "aws", GOOD_TAGS, today=TODAY), [])

    def test_expires_required_only_outside_prod(self):
        t = dict(GOOD_TAGS); del t["expires"]
        self.assertTrue(any("'expires'" in p for p in nt.check_tags(self.cfg, "aws", t, today=TODAY)))
        self.assertEqual(nt.check_tags(self.cfg, "aws", dict(t, env="prod"), today=TODAY), [])

    def test_expiry_dates(self):
        p = nt.check_tags(self.cfg, "aws", dict(GOOD_TAGS, expires="2026-12-17"), today=TODAY)
        self.assertTrue(any("expired" in x for x in p))
        p = nt.check_tags(self.cfg, "aws", dict(GOOD_TAGS, expires="2028-01-01"), today=TODAY)
        self.assertTrue(any("180 days" in x for x in p))
        p = nt.check_tags(self.cfg, "aws", dict(GOOD_TAGS, expires="2027-02-30"), today=TODAY)
        self.assertTrue(any("not a YYYY-MM-DD" in x for x in p))

    def test_rule_values_and_reserved(self):
        p = nt.check_tags(self.cfg, "aws", dict(GOOD_TAGS, data_class="secretish", **{"aws:createdBy": "x"}), today=TODAY)
        self.assertTrue(any("data_class" in x for x in p))
        self.assertTrue(any("reserved prefix" in x for x in p))

    def test_env_mismatch(self):
        p = nt.check_tags(self.cfg, "aws", GOOD_TAGS, env_hint="test", today=TODAY)
        self.assertTrue(any("does not match the name's env" in x for x in p))


class TestPlan(Base):
    def test_fixture_plan(self):
        plan = json.loads((FIX / "plan.json").read_text(encoding="utf-8"))
        findings, checked, skipped = nt.check_plan(self.cfg, plan, TODAY)
        self.assertEqual(checked, 5)  # delete, data source and random_id are not checked
        self.assertEqual(skipped, ["random_id.suffix"])
        by = {}
        for addr, level, p in findings:
            by.setdefault(addr, []).append((level, p))
        self.assertNotIn("aws_s3_bucket.raw", by)               # good name, tags via tags_all
        self.assertNotIn("azurerm_storage_account.data", by)    # compact name, prod: no expires
        bad = [p for _, p in by["aws_s3_bucket.bad"]]
        self.assertTrue(any("characters" in p for p in bad))
        self.assertTrue(any("'cost_center'" in p for p in bad))
        self.assertTrue(any("'expires'" in p for p in bad))
        gcs = [p for _, p in by["google_storage_bucket.landing"]]
        self.assertTrue(any("'owner' value" in p for p in gcs))
        self.assertTrue(any("expired" in p for p in gcs))
        self.assertTrue(any("does not match the name's env segment 'test'" in p for p in gcs))
        self.assertEqual([lvl for lvl, _ in by["aws_sqs_queue.jobs"]], ["warn"])

    def test_cli_plan_exit_codes(self):
        rc, out, _ = run("check", "--config", str(FIX / "naming.json"), "--plan", str(FIX / "plan.json"), "--today", "2026-12-18", "--json")
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out)["errors"], 7)
        with tempfile.TemporaryDirectory() as d:
            good = json.loads((FIX / "plan.json").read_text(encoding="utf-8"))
            good["resource_changes"] = [r for r in good["resource_changes"] if r["address"] in ("aws_s3_bucket.raw", "azurerm_storage_account.data")]
            p = Path(d) / "plan.json"
            p.write_text(json.dumps(good), encoding="utf-8")
            self.assertEqual(run("check", "--config", str(FIX / "naming.json"), "--plan", str(p), "--today", "2026-12-18")[0], 0)
            p.write_text("{}", encoding="utf-8")
            self.assertEqual(run("check", "--config", str(FIX / "naming.json"), "--plan", str(p))[0], 2)

    def test_names_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "names.txt"
            p.write_text("# vendor kind name\naws s3_bucket ex-billing-dev-use1-raw-01\nazure key_vault ex-billing-stage-eus-kv-01\n", encoding="utf-8")
            rc, out, _ = run("check", "--config", str(FIX / "naming.json"), "--names", str(p))
            self.assertEqual(rc, 1)
            self.assertIn("ex-billing-stage-eus-kv-01", out)


class TestTerraformModule(unittest.TestCase):
    """Terraform is not installed here; check the module's contract textually."""

    def test_outputs_and_no_resources(self):
        tf = {p.name: p.read_text(encoding="utf-8") for p in (MOD / "terraform").glob("*.tf")}
        text = "\n".join(tf.values())
        for out in ("name", "name_compact", "default_tags", "labels"):
            self.assertRegex(text, r'output\s+"%s"' % out)
        self.assertNotRegex(text, r'^\s*(resource|provider|data)\s+"', "locals-only module")
        for var in ("org", "app", "env", "region", "component", "nn", "owner", "tenant", "cost_center", "data_class", "managed_by", "expires"):
            self.assertRegex(text, r'variable\s+"%s"' % var)
        for name, body in tf.items():
            self.assertEqual(body.count("{"), body.count("}"), name)

    def test_region_codes_match_example_config(self):
        cfg = json.loads((MOD / "naming-tagging.example.json").read_text(encoding="utf-8"))
        tf = (MOD / "terraform" / "variables.tf").read_text(encoding="utf-8")
        pairs = dict(re.findall(r'"([a-z0-9-]+)"\s*=\s*"([a-z0-9]+)"', tf))
        self.assertEqual(pairs, cfg["region_codes"])


if __name__ == "__main__":
    unittest.main()
