import contextlib
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import _tfjson  # noqa: E402
import policy_check as pc  # noqa: E402

FX = HERE / "fixtures"
TODAY = dt.date(2026, 12, 18)


def run_cli(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = pc.main(list(args))
    return code, out.getvalue()


def report_for(plan, env="dev", waivers=None):
    doc = _tfjson.load(FX / plan)
    rules = pc.load_rules(pc.default_rule_files(doc))
    w = pc.load_waivers(FX / waivers) if waivers else []
    return pc.run(doc, rules, w, env, pc.load_custom(ROOT / "rules" / "custom.py"), TODAY)


def ids(report, address=None, status=None):
    return sorted({f["rule"] for f in report["findings"]
                   if (address is None or f["address"] == address) and (status is None or f["status"] == status)})


class TestTfJson(unittest.TestCase):
    def test_state_walks_nested_child_modules(self):
        items = _tfjson.flatten(_tfjson.load(FX / "state_nested.json"))
        addrs = [i["address"] for i in items]
        self.assertIn("module.net.module.inner.aws_ebs_volume.v", addrs)
        self.assertIn("data.aws_caller_identity.me", addrs)
        self.assertEqual(len(_tfjson.managed(items)), 3)
        self.assertEqual(items[0]["provider"], "aws")

    def test_plan_changes(self):
        items = _tfjson.flatten(_tfjson.load(FX / "plan_aws.json"))
        sg = [i for i in items if i["address"] == "aws_security_group.web"][0]
        self.assertEqual(sg["actions"], ["update"])
        self.assertEqual(sg["before"]["ingress"], [])


class TestPath(unittest.TestCase):
    def test_wildcards_and_json(self):
        obj = {"a": [{"b": 1}, {"b": 2}], "p": json.dumps({"S": [{"x": "*"}]})}
        self.assertEqual([v for _, v in pc.resolve(obj, "a[*].b")], [1, 2])
        self.assertEqual(pc.resolve(obj, "a[1].b"), [("a[1].b", 2)])
        self.assertEqual([v for _, v in pc.resolve(obj, "p|json.S[*].x")], ["*"])
        self.assertEqual(pc.resolve(obj, "missing.x"), [])
        self.assertEqual(pc.resolve(obj, "@")[0][1], obj)

    def test_bad_path(self):
        with self.assertRaises(pc.InputError):
            pc.parse_path("a[x]")


class TestOps(unittest.TestCase):
    def test_ops(self):
        e = pc.evaluate
        self.assertIsNone(e("equals", True, True))
        self.assertIsNotNone(e("equals", False, True))
        self.assertIsNone(e("in", ["a", "b"], ["a", "b", "c"]))
        self.assertIsNotNone(e("not_in", ["x", "allUsers"], ["allUsers"]))
        self.assertIsNotNone(e("regex", "abc", r"^x"))
        self.assertIsNotNone(e("not_contains", "s3:*", "*"))
        self.assertIsNone(e("not_contains", ["a"], ["b"]))
        self.assertIsNotNone(e("absent", "x", None))
        self.assertIsNone(e("required_tags", {"owner": "o"}, ["owner"]))
        self.assertIn("auto-shutdown", e("required_tags", {"owner": " "}, ["owner", "auto-shutdown"]))

    def test_cidr(self):
        spec = {"ports": [22], "cidr_fields": ["cidr_blocks"]}
        self.assertIsNotNone(pc.check_cidr({"from_port": 0, "to_port": 65535, "cidr_blocks": ["0.0.0.0/0"]}, spec))
        self.assertIsNone(pc.check_cidr({"from_port": 443, "to_port": 443, "cidr_blocks": ["0.0.0.0/0"]}, spec))
        self.assertIsNotNone(pc.check_cidr({"protocol": "-1", "from_port": 0, "to_port": 0, "cidr_blocks": ["::/0"]}, spec))
        self.assertIsNone(pc.check_cidr({"from_port": 22, "to_port": 22, "cidr_blocks": ["10.0.0.0/8"]}, spec))
        self.assertIsNotNone(pc.check_cidr(["0.0.0.0/0"], None))


class TestAws(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = report_for("plan_aws.json", waivers="waivers.json")

    def test_expected_failures(self):
        r = self.r
        self.assertEqual(ids(r, "aws_iam_policy.admin"), ["AWS-IAM-001"])
        self.assertEqual(ids(r, "aws_s3_bucket_public_access_block.weak"), ["AWS-S3-002"])
        self.assertEqual(ids(r, "aws_instance.app"), ["AWS-EC2-001", "COST-001", "COST-010"])
        self.assertEqual(ids(r, "aws_db_instance.main"), ["AWS-RDS-001", "COM-SEC-001"])
        self.assertIn("AWS-S3-005", ids(r, "module.data.aws_s3_bucket.raw"))

    def test_good_bucket_is_clean_via_config_references(self):
        self.assertEqual(ids(self.r, "aws_s3_bucket.good"), [])
        self.assertEqual(ids(self.r, "aws_s3_bucket_server_side_encryption_configuration.good"), [])

    def test_deleted_resource_skipped(self):
        self.assertEqual(ids(self.r, "aws_s3_bucket.retired"), [])

    def test_secret_value_never_printed(self):
        self.assertNotIn("not-a-real-secret-value", json.dumps(self.r))

    def test_waivers(self):
        sg = [f for f in self.r["findings"] if f["address"] == "aws_security_group.web"]
        self.assertEqual([f["status"] for f in sg], ["waived"])  # 443 open is fine, 22 open is waived
        self.assertEqual(ids(self.r, "module.data.aws_s3_bucket.raw", "waiver_expired"), ["COM-TAG-001"])
        self.assertIn("WAIVER-EXPIRED", ids(self.r))

    def test_prod_only_rule(self):
        self.assertNotIn("AWS-RDS-002", ids(self.r))
        prod = report_for("plan_aws.json", env="prod")
        self.assertIn("AWS-RDS-002", ids(prod, "aws_db_instance.main"))
        self.assertNotIn("COST-010", ids(prod))           # auto-shutdown is non-prod only
        self.assertIn("COST-002", ids(prod, "aws_db_instance.main"))  # db.t3.micro not a prod class


class TestAzureGcp(unittest.TestCase):
    def test_azure(self):
        r = report_for("plan_azure.json")
        self.assertEqual(ids(r, "azurerm_storage_account.lake"), ["AZ-ST-001", "AZ-ST-002", "AZ-ST-005"])
        self.assertEqual(ids(r, "azurerm_network_security_rule.rdp"), ["AZ-NSG-001"])
        self.assertEqual(ids(r, "azurerm_network_security_rule.https"), [])
        self.assertEqual(ids(r, "azurerm_key_vault.kv"), [])

    def test_gcp(self):
        r = report_for("plan_gcp.json")
        self.assertEqual(ids(r, "google_storage_bucket.lake"), ["GCP-GCS-001", "GCP-GCS-002"])
        self.assertEqual(ids(r, "google_storage_bucket_iam_member.public"), ["GCP-IAM-001"])
        self.assertEqual(ids(r, "google_compute_firewall.ssh"), ["GCP-FW-001", "GCP-FW-002"])
        self.assertEqual(ids(r, "google_compute_firewall.egress"), [])
        self.assertEqual(ids(r, "google_sql_database_instance.db"), ["GCP-SQL-001"])


class TestCli(unittest.TestCase):
    def test_exit_codes_and_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            sarif, js = Path(d) / "out.sarif", Path(d) / "out.json"
            code, out = run_cli("--plan", str(FX / "plan_aws.json"), "--today", "2026-12-18",
                                "--waivers", str(FX / "waivers.json"), "--sarif", str(sarif), "--out-json", str(js))
            self.assertEqual(code, 1)
            self.assertIn("| fail | critical | AWS-IAM-001 |", out)
            s = json.loads(sarif.read_text())
            self.assertEqual(s["version"], "2.1.0")
            res = s["runs"][0]["results"]
            self.assertTrue(any("suppressions" in x for x in res))
            rules = s["runs"][0]["tool"]["driver"]["rules"]
            for x in res:
                self.assertEqual(rules[x["ruleIndex"]]["id"], x["ruleId"])
            self.assertEqual(json.loads(js.read_text())["env"], "dev")

    def test_fail_on_threshold(self):
        code, _ = run_cli("--plan", str(FX / "plan_aws.json"), "--fail-on", "none")
        self.assertEqual(code, 0)
        code, _ = run_cli("--plan", str(FX / "plan_azure.json"), "--fail-on", "critical", "--env", "dev")
        self.assertEqual(code, 1)

    def test_bad_inputs_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            bad_rule = Path(d) / "r.json"
            bad_rule.write_text(json.dumps([{"id": "X", "severity": "high", "type": "*", "op": "nope"}]))
            self.assertEqual(run_cli("--plan", str(FX / "plan_aws.json"), "--rules", str(bad_rule))[0], 2)
            bad_w = Path(d) / "w.json"
            bad_w.write_text(json.dumps([{"rule": "X", "address": "*", "owner": "o", "reason": "", "expires": "2027-01-01"}]))
            self.assertEqual(run_cli("--plan", str(FX / "plan_aws.json"), "--waivers", str(bad_w))[0], 2)
            self.assertEqual(run_cli("--plan", str(Path(d) / "missing.json"))[0], 2)

    def test_list_rules(self):
        code, out = run_cli("--list-rules")
        self.assertEqual(code, 0)
        for rid in ("COM-TAG-001", "COST-010", "AWS-IAM-001", "AZ-KV-001", "GCP-SQL-001"):
            self.assertIn(rid, out)


if __name__ == "__main__":
    unittest.main()
