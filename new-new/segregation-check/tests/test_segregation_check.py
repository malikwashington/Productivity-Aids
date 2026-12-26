import contextlib
import copy
import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
for sub in ("aws", "azure", "gcp"):
    sys.path.insert(0, str(ROOT / sub))
import segregation_check as sc  # noqa: E402
import segregation_probe as probe  # noqa: E402
import normalize_aws  # noqa: E402
import normalize_azure  # noqa: E402
import normalize_gcp  # noqa: E402
from _kitpath import resolve  # noqa: E402

MODEL = json.loads((ROOT / "segregation.example.json").read_text())
CLEAN = json.loads((ROOT / "example" / "inventory.clean.json").read_text())
P = "arn:aws:iam::"


def load_deploy_evidence():
    """deploy_evidence from the registered deploy-evidence module, or None when it cannot be found."""
    folder = resolve("deploy-evidence", start=ROOT, optional=True, fallback="skipping the ledger tests")
    if folder is None:
        return None
    sys.path.insert(0, str(folder))
    import deploy_evidence
    return deploy_evidence


def quiet(fn, *a, **k):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = fn(*a, **k)
    return code, out.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_check(self, inv=None, model=None, **kw):
        mp, ip = self.tmp / "model.json", self.tmp / "inv.json"
        mp.write_text(json.dumps(model or MODEL))
        ip.write_text(json.dumps(inv or CLEAN))
        return sc.run_checks(mp, [ip], **kw)

    def checks(self, r):
        return [v["check"] for v in r["violations"]]

    def inv(self, **adds):
        inv = copy.deepcopy(CLEAN)
        for k, v in adds.items():
            inv[k] = inv.get(k, []) + v
        return inv


class ModelAndCoverage(Base):
    def test_clean_passes_with_evidence(self):
        r = self.run_check()
        self.assertEqual(r["violations"], [])
        cell = [x for x in r["matrix"] if x["tenant"] == "t1" and x["env"] == "prod"][0]
        self.assertEqual(cell["status"], "PASS")
        self.assertEqual(cell["evidence"][0]["file"], "inv.json")
        self.assertEqual(len(cell["evidence"][0]["sha256"]), 64)

    def test_tier_rules(self):
        m = copy.deepcopy(MODEL)
        m["cells"][0]["account"] = "222222222222"           # T1 t1/prod shares with t2/prod
        m["cells"][2]["networks"] = []                       # T2 without dedicated network
        m["cells"][3]["account"] = "222222222222"            # t2/dev (non-prod) in a prod account
        m["data_classes"]["dev"].append("restricted")
        m["flows"].append({"id": "BAD", "kind": "data", "from": {"tenant": "t2", "env": "prod"},
                           "to": {"tenant": "t2", "env": "dev"}})
        msgs = " | ".join(v["message"] for v in self.run_check(model=m)["violations"] if v["check"] == "tier")
        self.assertIn("T1 (dedicated account)", msgs)
        self.assertIn("names no dedicated networks", msgs)
        self.assertIn("both prod and non-prod", msgs)
        self.assertIn("prod-only data classes", msgs)
        self.assertIn("without redaction", msgs)

    def test_t3_needs_justification_and_proof(self):
        m = copy.deepcopy(MODEL)
        m["tenants"].append("t3")
        m["cells"].append({"tenant": "t3", "env": "dev", "account": "333333333333", "tier": "T3"})
        msgs = [v["message"] for v in self.run_check(model=m)["violations"]]
        self.assertTrue(any("no justification" in x for x in msgs))
        self.assertTrue(any("no db_policy_evidence" in x for x in msgs))
        m["cells"][-1].update(justification="small tenant", db_policy_evidence="rls.sql")
        (self.tmp / "rls.sql").write_text("CREATE POLICY ...")
        r = self.run_check(model=m)
        self.assertFalse(any("t3/dev" in v["cells"] and v["check"] == "tier" for v in r["violations"]))
        cell = [x for x in r["matrix"] if x["tenant"] == "t3" and x["env"] == "dev"][0]
        self.assertIn("db_policy", [e["role"] for e in cell["evidence"]])

    def test_coverage(self):
        inv = copy.deepcopy(CLEAN)
        inv["accounts"] = [a for a in inv["accounts"] if a["id"] != "222222222222"] + [{"id": "555555555555"}]
        r = self.run_check(inv)
        msgs = " | ".join(v["message"] for v in r["violations"])
        self.assertIn("222222222222 is declared but absent", msgs)
        self.assertIn("555555555555 is not declared", msgs)

    def test_bad_input(self):
        m = copy.deepcopy(MODEL)
        m["cells"][0]["tier"] = "T9"
        with self.assertRaises(sc.BadInput):
            self.run_check(model=m)
        with self.assertRaises(sc.BadInput):
            self.run_check(inv={"bogus": []})


class Checks(Base):
    def test_iam(self):
        r = self.run_check(self.inv(principals=[
            {"id": "ops-admin", "type": "human", "account": "111111111111",
             "grants": [{"account": "111111111111", "level": "write"}]},
            {"id": "ci", "type": "service", "account": "999999999999",
             "grants": [{"account": "111111111111", "level": "write"}, {"account": "222222222222", "level": "read"}]},
            {"id": f"{P}333333333333:role/shared-dev", "type": "service", "account": "333333333333",
             "grants": [{"account": "333333333333", "level": "read"}]},
            {"id": f"{P}777777777777:role/outsider", "type": "service", "account": "777777777777",
             "grants": [{"account": "111111111111", "level": "read"}]}]))
        msgs = " | ".join(v["message"] for v in r["violations"] if v["check"] == "iam")
        self.assertIn("human ops-admin has standing write", msgs)
        self.assertIn("ci spans tenants t1, t2", msgs)
        self.assertIn("shared-dev spans tenants", msgs)  # account-wide grant in a shared T2 account
        self.assertIn("foreign principal", msgs)
        self.assertNotIn("role/break-glass", msgs)

    def test_resource_policy(self):
        r = self.run_check(self.inv(resource_policies=[{"resource": "b", "owner_account": "111111111111", "grants": [
            {"principal": "*", "principal_account": ""},
            {"principal": "*", "principal_account": "", "conditions": {"StringEquals": {"aws:SourceAccount": "1"}}},
            {"principal": "allUsers", "principal_account": ""},
            {"principal": "svc.amazonaws.com", "principal_account": "", "service": True},
            {"principal": f"{P}666666666666:root", "principal_account": "666666666666"},
            {"principal": f"{P}222222222222:role/x", "principal_account": "222222222222"},
            {"principal": "ou-1", "principal_account": "", "org_wide": True}]}]))
        msgs = [v["message"] for v in r["violations"] if v["check"] == "resource"]
        self.assertEqual(len(msgs), 5, msgs)
        self.assertTrue(any("wildcard principal" in x for x in msgs))
        self.assertTrue(any("(public)" in x for x in msgs))
        self.assertTrue(any("foreign account 666666666666" in x for x in msgs))
        self.assertTrue(any("across a boundary" in x for x in msgs))
        self.assertTrue(any("OU or the whole org" in x for x in msgs))

    def test_declared_access_flow_allows_grant(self):
        m = copy.deepcopy(MODEL)
        m["flows"].append({"id": "A1", "kind": "access", "from": {"tenant": "t2", "env": "prod"},
                           "to": {"tenant": "t1", "env": "prod"}})
        r = self.run_check(self.inv(resource_policies=[{"resource": "b", "owner_account": "111111111111", "grants": [
            {"principal": f"{P}222222222222:role/x", "principal_account": "222222222222"}]}]), model=m)
        self.assertEqual(r["violations"], [])

    def test_network_paths(self):
        edge = {"id": "tgw-attach-3", "type": "transit", "a": {"network": "vpc-t1dev", "account": "333333333333"},
                "b": {"network": "tgw-hub", "account": "999999999999"}}
        r = self.run_check(self.inv(network_edges=[edge]))
        v = [x for x in r["violations"] if x["check"] == "network"]
        self.assertEqual(len(v), 1)
        self.assertEqual(v[0]["cells"], ["t1/dev", "t1/prod"])
        self.assertIn("tgw-hub", v[0]["message"])
        # declaring it clears it
        m = copy.deepcopy(MODEL)
        m["flows"].append({"id": "N1", "kind": "network", "from": {"tenant": "t1", "env": "dev"},
                           "to": {"tenant": "t1", "env": "prod"}})
        self.assertEqual(self.run_check(self.inv(network_edges=[edge]), model=m)["violations"], [])

    def test_network_foreign_and_shared_node(self):
        r = self.run_check(self.inv(network_edges=[
            {"id": "vpn-1", "type": "vpn", "a": {"network": "vpc-t2dev", "account": "333333333333"},
             "b": {"network": "onprem-dc", "account": ""}},
            {"id": "x", "type": "peering", "a": {"network": "vpc-untagged", "account": "333333333333"},
             "b": {"network": "vpc-other", "account": "333333333333"}}]))
        msgs = " | ".join(v["message"] for v in r["violations"] if v["check"] == "network")
        self.assertIn("external network (onprem-dc)", msgs)
        self.assertIn("shared by both", msgs)

    def test_non_transitive_default(self):
        m = copy.deepcopy(MODEL)
        m["flows"].append({"id": "N", "kind": "network", "from": {"tenant": "t1", "env": "dev"},
                           "to": {"tenant": "t2", "env": "dev"}})
        inv = self.inv(network_edges=[
            {"id": "p1", "type": "peering", "a": {"network": "vpc-t1prod", "account": "111111111111"},
             "b": {"network": "vpc-t1dev", "account": "333333333333"}},
            {"id": "p2", "type": "peering", "a": {"network": "vpc-t1dev", "account": "333333333333"},
             "b": {"network": "vpc-t2dev", "account": "333333333333"}}])
        default = [v["cells"] for v in self.run_check(inv, model=m)["violations"]]
        self.assertIn(["t1/dev", "t1/prod"], default)
        self.assertNotIn(["t1/prod", "t2/dev"], default)
        strict = [v["cells"] for v in self.run_check(inv, model=m, transitive=True)["violations"]]
        self.assertIn(["t1/prod", "t2/dev"], strict)

    def test_data_movements(self):
        r = self.run_check(self.inv(data_movements=[
            {"id": "m1", "kind": "clone", "source": {"account": "111111111111"},
             "target": {"account": "333333333333", "tenant": "t1", "env": "dev"}},
            {"id": "m2", "kind": "etl", "source": {"account": "222222222222"},
             "target": {"account": "333333333333", "tenant": "t2", "env": "dev"}},
            {"id": "m3", "kind": "replication", "source": {"account": "111111111111"},
             "target": {"account": "222222222222"}},
            {"id": "m4", "kind": "backup_copy", "source": {"account": "111111111111"},
             "target": {"account": "888888888888"}},
            {"id": "m5", "kind": "snapshot_share", "source": {"account": "111111111111"}, "target": {"account": "all"}},
            {"id": "m6", "kind": "etl", "source": {"account": "111111111111"},
             "target": {"account": "333333333333", "tenant": "t1", "env": "dev"}, "data_class": "restricted"}]))
        msgs = " | ".join(v["message"] for v in r["violations"] if v["check"] == "data")
        self.assertIn("m1: raw clone", msgs)
        self.assertIn("m2: t2/prod -> t2/dev matches no declared redaction flow", msgs)
        self.assertIn("m3: t1/prod -> t2/prod is not a declared data flow", msgs)
        self.assertIn("foreign account 888888888888", msgs)
        self.assertIn("m5: shared publicly", msgs)
        self.assertIn("data class restricted is not allowed in dev", msgs)
        self.assertNotIn("etl-mask-t1", msgs)     # the clean, declared redaction flow

    def test_redaction_manifest_evidence(self):
        model = copy.deepcopy(MODEL)
        model["require_redaction_manifest"] = True
        r = self.run_check(model=model)
        self.assertIn("tier", self.checks(r))          # required but absent
        self.assertIn("data", self.checks(r))          # so the etl flow no longer counts
        man = {"kind": "redaction-manifest", "flow": {"source_env": "prod", "target_env": "dev"},
               "outputs": [{"path": "dev.csv", "sha256": "0" * 64}]}
        (self.tmp / "m.json").write_text(json.dumps(man))
        model["flows"][0]["redaction_manifest"] = "m.json"
        r = self.run_check(model=model)
        self.assertEqual(r["violations"], [])
        cell = [x for x in r["matrix"] if x["tenant"] == "t1" and x["env"] == "dev"][0]
        self.assertIn("redaction_manifest", {e["role"] for e in cell["evidence"]})
        man["flow"]["target_env"] = "qa"
        (self.tmp / "m.json").write_text(json.dumps(man))
        r = self.run_check(model=model)
        self.assertTrue(any("target_env" in v["message"] for v in r["violations"]))

    def test_keys(self):
        r = self.run_check(self.inv(kms_keys=[{"id": "key-t2dev", "account": "333333333333", "users": [
            {"principal": f"{P}333333333333:role/t1-dev-deployer", "account": "333333333333"},
            {"principal": f"{P}999999999999:role/x", "account": "999999999999"},
            {"principal": f"{P}444444444444:root", "account": "444444444444"},
            {"principal": f"{P}111111111111:role/break-glass", "account": "111111111111"}]}]))
        msgs = [v["message"] for v in r["violations"] if v["check"] == "keys"]
        self.assertEqual(len(msgs), 2, msgs)
        self.assertTrue(any("t1-dev-deployer in t1/dev" in x for x in msgs))
        self.assertTrue(any("foreign account 444444444444" in x for x in msgs))

    def test_tags(self):
        r = self.run_check(self.inv(resources=[
            {"id": "r1", "account": "111111111111", "tags": {"tenant": "t2", "env": "prod"}},
            {"id": "r2", "account": "333333333333", "tags": {"tenant": "t1"}},
            {"id": "r3", "account": "333333333333", "tags": {"tenant": "t2", "env": "dev", "data_class": "restricted"}},
            {"id": "r4", "account": "666666666666", "tags": {}},
            {"id": "r5", "account": "999999999999", "tags": {}}]))
        msgs = " | ".join(v["message"] for v in r["violations"] if v["check"] == "tags")
        for frag in ("r1 is tagged t2/prod", "r2 is missing", "r3 holds restricted", "r4 lives in undeclared"):
            self.assertIn(frag, msgs)
        self.assertNotIn("r5", msgs)

    def test_sod_inputs(self):
        csvp = self.tmp / "ent.csv"
        csvp.write_text("principal,principal_type,role,scope,tenant,env,granted_at,last_used\n"
                        "dev-a,human,deployer,s,t1,dev,,\n"
                        "dev-a,human,approver,s,t1,dev,,\n"
                        "ops-b,human,operator,s,t1,prod,,\n"
                        "svc-c,service,reader,s,t1,dev,,\n"
                        "svc-c,service,reader,s,t2,dev,,\n")
        ledger = self.tmp / "ledger.jsonl"
        de = load_deploy_evidence()
        if de is None:
            self.skipTest("deploy-evidence not found through the registry")
        base = {"who": "ci-t1", "commit": "c" * 40, "deployed_at": "2026-01-15T10:00:00Z",
                "approvers": [{"name": "lead", "approved_at": "2026-01-15T09:00:00Z"}]}
        de.append_record(ledger, dict(base, env="prod", tenant="t1", committer="lead"))
        de.append_record(ledger, dict(base, env="prod", tenant="t2"))
        mp, ip = self.tmp / "model.json", self.tmp / "inv.json"
        mp.write_text(json.dumps(MODEL))
        ip.write_text(json.dumps(CLEAN))
        r = sc.run_checks(mp, [ip], csv_path=csvp, ledger_path=ledger)
        msgs = " | ".join(v["message"] for v in r["violations"] if v["check"] == "sod")
        self.assertIn("dev-a holds conflicting roles", msgs)
        self.assertIn("human ops-b has standing role operator", msgs)
        self.assertIn("svc-c holds roles in tenants t1, t2", msgs)
        self.assertIn("committer lead approved their own deploy", msgs)
        self.assertIn("deploy identity ci-t1 deployed across a boundary", msgs)
        lines = ledger.read_text().splitlines()
        ledger.write_text(lines[0].replace("t1", "t9") + "\n" + lines[1] + "\n")
        r = sc.run_checks(mp, [ip], ledger_path=ledger)
        self.assertTrue(any("chain breaks" in v["message"] for v in r["violations"]))

    def test_late_checked_at_without_approved_at_is_flagged(self):
        ledger = self.tmp / "ledger.jsonl"
        de = load_deploy_evidence()
        if de is None:
            self.skipTest("deploy-evidence not found through the registry")
        base = {"who": "ci-t1", "commit": "c" * 40, "env": "prod", "tenant": "t1",
                "deployed_at": "2026-01-15T10:00:00Z"}
        de.append_record(ledger, dict(base, approvers=[{"name": "lead", "checked_at": "2026-01-15T11:00:00Z"}]))
        de.append_record(ledger, dict(base, approvers=[{"name": "lead", "checked_at": "2026-01-15T09:00:00Z"}]))
        mp, ip = self.tmp / "model.json", self.tmp / "inv.json"
        mp.write_text(json.dumps(MODEL))
        ip.write_text(json.dumps(CLEAN))
        r = sc.run_checks(mp, [ip], ledger_path=ledger)
        late = [v["message"] for v in r["violations"] if "approved after the deploy" in v["message"]]
        self.assertEqual(len(late), 1, late)
        self.assertIn("seq 1", late[0])


    def _ledger_late(self, approvers_list, deployed_at="2026-01-15T10:00:00Z"):
        """Write a hash-chained ledger by hand (deploy-evidence would refuse the bad times)."""
        ledger, prev, lines = self.tmp / "ledger.jsonl", "0" * 64, []
        for seq, approvers in enumerate(approvers_list, 1):
            e = {"seq": seq, "prev_sha256": prev, "who": "ci-t1", "commit": "c" * 40, "env": "prod",
                 "tenant": "t1", "deployed_at": deployed_at, "approvers": approvers}
            e["sha256"] = hashlib.sha256(json.dumps(e, sort_keys=True, separators=(",", ":"),
                                                    ensure_ascii=False).encode("utf-8")).hexdigest()
            prev = e["sha256"]
            lines.append(json.dumps(e))
        ledger.write_text("\n".join(lines) + "\n")
        mp, ip = self.tmp / "model.json", self.tmp / "inv.json"
        mp.write_text(json.dumps(MODEL))
        ip.write_text(json.dumps(CLEAN))
        r = sc.run_checks(mp, [ip], ledger_path=ledger)
        self.assertFalse(any("chain breaks" in v["message"] for v in r["violations"]))
        return [v["message"] for v in r["violations"] if "approved after the deploy" in v["message"]]

    def test_late_approval_with_offset_is_flagged(self):
        late = self._ledger_late([
            [{"name": "lead", "approved_at": "2026-01-15T08:00:00-05:00"}],   # 13:00Z, after 10:00Z
            [{"name": "lead", "approved_at": "2026-01-15T14:00:00+05:00"}],   # 09:00Z, before
            [{"name": "lead", "approved_at": "2026-01-15T09:30:00+00:00"}]])
        self.assertEqual(len(late), 1, late)
        self.assertIn("seq 1", late[0])

    def test_late_approval_against_offset_deployed_at_is_flagged(self):
        # deployed 10:00+05:00 = 05:00Z; approved 06:00Z is late although it sorts earlier as text
        late = self._ledger_late([[{"name": "lead", "approved_at": "2026-01-15T06:00:00Z"}]],
                                 deployed_at="2026-01-15T10:00:00+05:00")
        self.assertEqual(len(late), 1, late)

    def test_null_times_are_skipped_not_compared_as_text(self):
        self.assertEqual(self._ledger_late([[{"name": "lead", "approved_at": None,
                                              "checked_at": "2026-01-15T09:00:00Z"}]]), [])
        self.assertEqual(self._ledger_late([[{"name": "lead", "checked_at": "2026-01-15T11:00:00Z"}]],
                                           deployed_at=None), [])

    def test_unparseable_approval_time_is_bad_input(self):
        with self.assertRaises(sc.BadInput):
            self._ledger_late([[{"name": "lead", "approved_at": "yesterday"}]])
        with self.assertRaises(sc.BadInput):
            self._ledger_late([[{"name": "lead", "approved_at": "2026-01-15T09:00:00"}]])   # no zone
        with self.assertRaises(sc.BadInput):
            self._ledger_late([[{"name": "lead", "checked_at": "2026-01-15T09:00:00Z"}]], deployed_at="soon")

class CliAndOutput(Base):
    def test_cli_outputs_and_exit_codes(self):
        out = self.tmp / "out"
        code, msg = quiet(sc.main, ["check", "--model", str(ROOT / "segregation.example.json"),
                                    "--inventory", str(ROOT / "example" / "inventory.leaky.json"), "--out", str(out)])
        self.assertEqual(code, 1, msg)
        rep = json.loads((out / "segregation-report.json").read_text())
        self.assertGreaterEqual(rep["summary"]["violations"], 8)
        self.assertIn("| t1 |", (out / "segregation-report.md").read_text())
        h = (out / "segregation-report.html").read_text()
        self.assertIn("class='fail'", h)
        self.assertNotIn("<script", h)
        code, _ = quiet(sc.main, ["check", "--model", str(ROOT / "segregation.example.json"),
                                  "--inventory", str(ROOT / "example" / "inventory.clean.json")])
        self.assertEqual(code, 0)
        code, _ = quiet(sc.main, ["check", "--model", str(self.tmp / "missing.json"), "--inventory", "x"])
        self.assertEqual(code, 2)

    def test_merge(self):
        a, b = self.tmp / "a.json", self.tmp / "b.json"
        a.write_text(json.dumps({"accounts": [{"id": "1"}], "principals": [
            {"id": "p", "type": "service", "account": "1", "grants": [{"account": "1", "level": "read"}]}]}))
        b.write_text(json.dumps({"accounts": [{"id": "1"}, {"id": "2"}], "principals": [
            {"id": "p", "type": "human", "grants": [{"account": "2", "level": "write"}]}]}))
        code, _ = quiet(sc.main, ["merge", "--inventory", str(a), "--inventory", str(b), "--out", str(self.tmp / "m.json")])
        self.assertEqual(code, 0)
        m = json.loads((self.tmp / "m.json").read_text())
        self.assertEqual(len(m["accounts"]), 2)
        self.assertEqual(m["principals"][0]["type"], "human")
        self.assertEqual(len(m["principals"][0]["grants"]), 2)


class Normalisers(Base):
    def test_aws(self):
        inv = normalize_aws.normalise(ROOT / "aws" / "fixtures" / "export")
        self.assertEqual({a["id"] for a in inv["accounts"]}, {"111111111111", "222222222222"})
        ids = {p["id"]: p for p in inv["principals"]}
        self.assertEqual(ids[f"{P}111111111111:user/ops-user"]["grants"][0]["level"], "admin")
        sso = [p for p in inv["principals"] if "AWSReservedSSO" in p["id"]][0]
        self.assertEqual((sso["type"], sso["grants"][0]["level"]), ("human", "read"))
        self.assertFalse(any("AWSServiceRole" in p["id"] for p in inv["principals"]))
        trusted = [p for p in inv["principals"] if p["id"].endswith("role/t2-prod-deployer")][0]
        self.assertEqual(trusted["grants"][0]["account"], "111111111111")
        kinds = sorted(r["kind"] for r in inv["resource_policies"])
        self.assertEqual(kinds, ["iam-trust", "ram-share", "ram-share", "s3-bucket-policy"])
        s3 = [r for r in inv["resource_policies"] if r["kind"] == "s3-bucket-policy"][0]
        self.assertEqual(len(s3["grants"]), 3)                       # Deny statement skipped
        self.assertEqual([e["id"] for e in inv["network_edges"]], ["pcx-1", "tgw-attach-1"])
        mv = {m["id"]: m for m in inv["data_movements"]}
        self.assertEqual(mv["to-t2"]["target"]["account"], "222222222222")
        self.assertEqual(mv["snap-1->all"]["target"]["account"], "all")
        self.assertNotIn("old", mv)
        users = inv["kms_keys"][0]["users"]
        self.assertEqual(len(users), 2)                              # admin-only statement skipped
        self.assertEqual(inv["networks"][0]["tags"], {"tenant": "t1", "env": "prod"})

    def test_aws_end_to_end(self):
        out = self.tmp / "inv.json"
        self.assertEqual(quiet(normalize_aws.main, ["--in", str(ROOT / "aws" / "fixtures" / "export"),
                                                    "--out", str(out)])[0], 0)
        r = sc.run_checks(ROOT / "segregation.example.json", [out])
        got = set(self.checks(r))
        self.assertTrue({"iam", "resource", "network", "data", "keys", "coverage"} <= got, got)

    def test_azure(self):
        inv = normalize_azure.normalise(ROOT / "azure" / "fixtures" / "export")
        self.assertEqual(len(inv["accounts"]), 2)
        ids = {p["id"]: p for p in inv["principals"]}
        self.assertEqual(len(ids["platform-sp"]["grants"]), 2)       # MG scope -> every subscription
        self.assertEqual(ids["t1-prod-deployer"]["type"], "service")
        self.assertEqual(len(ids["t1-prod-deployer"]["grants"]), 2)
        self.assertEqual(ids["t1-prod-deployer"]["grants"][1]["level"], "read")
        self.assertEqual(ids["ops-user@example.com"]["grants"][0]["level"], "write")
        self.assertEqual([p for p in ids if "#EXT#" in p and ids[p]["account"] == "external"].__len__(), 1)
        self.assertEqual(sorted(e["type"] for e in inv["network_edges"]), ["peering", "private_endpoint"])
        self.assertTrue(inv["network_edges"][0]["a"]["network"].startswith("/subscriptions/"))
        m = {"tenants": ["t1", "t2"], "envs": ["prod"], "cells": [
            {"tenant": "t1", "env": "prod", "account": "11111111-1111-1111-1111-111111111111", "tier": "T1"},
            {"tenant": "t2", "env": "prod", "account": "22222222-2222-2222-2222-222222222222", "tier": "T1"}]}
        r = self.run_check(inv, model=m)
        msgs = " | ".join(v["message"] for v in r["violations"])
        self.assertIn("t1-prod-deployer spans tenants", msgs)
        self.assertIn("foreign principal", msgs)
        self.assertIn("undeclared network path t1/prod <-> t2/prod", msgs)

    def test_gcp(self):
        inv = normalize_gcp.normalise(ROOT / "gcp" / "fixtures" / "export", "example.com")
        self.assertEqual([a["id"] for a in inv["accounts"]], ["t1-prod-proj", "t2-prod-proj"])
        ids = {p["id"]: p for p in inv["principals"]}
        self.assertNotIn("serviceAccount:service-1001@gcp-sa-example.iam.gserviceaccount.com", ids)
        self.assertEqual(ids["serviceAccount:reader@t2-prod-proj.iam.gserviceaccount.com"]["account"], "t2-prod-proj")
        self.assertEqual(ids["user:someone@partner.example.net"]["account"], "external")
        self.assertEqual(len(ids["group:all-staff@example.com"]["grants"]), 2)
        self.assertEqual(ids["user:ops@example.com"]["grants"][0]["level"], "write")
        rp = inv["resource_policies"]
        self.assertEqual(rp[1]["grants"][0]["principal_account"], "t2-prod-proj")   # project number -> id
        self.assertEqual(sorted(e["type"] for e in inv["network_edges"]), ["peering", "shared_vpc"])
        m = {"tenants": ["t1", "t2"], "envs": ["prod"], "cells": [
            {"tenant": "t1", "env": "prod", "account": "t1-prod-proj", "tier": "T1"},
            {"tenant": "t2", "env": "prod", "account": "t2-prod-proj", "tier": "T1"}]}
        r = self.run_check(inv, model=m)
        got = set(self.checks(r))
        self.assertTrue({"iam", "resource", "network"} <= got, got)
        self.assertTrue(any("(public)" in v["message"] for v in r["violations"]))


class Probe(Base):
    def cfg(self):
        p = self.tmp / "probes.json"
        p.write_text(json.dumps({"canaries": [{"id": "c1", "cell": {"tenant": "t1", "env": "prod"}, "attempts": [
            {"as_role": "denied-role", "argv": ["cli", "read", "a"]},
            {"as_role": "allowed-role", "argv": ["cli", "read", "b"]},
            {"as_role": "broken-role", "argv": ["cli", "read", "c"]}]}]}))
        return p

    @staticmethod
    def fake(argv, timeout):
        return {"a": (1, "An error occurred (AccessDenied) when calling GetObject"),
                "b": (0, "secret canary content"), "c": (2, "network unreachable")}[argv[-1]]

    def test_preview_runs_nothing(self):
        calls = []
        code, out = quiet(probe.main, ["--config", str(self.cfg())], runner=lambda a, t: calls.append(a))
        self.assertEqual((code, calls), (0, []))
        self.assertIn("would try", out)

    def test_apply_records_evidence(self):
        ev = self.tmp / "ev.jsonl"
        code, out = quiet(probe.main, ["--config", str(self.cfg()), "--apply", "--evidence", str(ev)], runner=self.fake)
        self.assertEqual(code, 1)
        rows = [json.loads(x) for x in ev.read_text().splitlines()]
        self.assertEqual([r["outcome"] for r in rows], ["DENIED", "ALLOWED", "INCONCLUSIVE"])
        self.assertNotIn("secret canary content", ev.read_text())
        self.assertEqual(len(rows[1]["output_sha256"]), 64)
        code, _ = quiet(probe.main, ["--config", str(self.cfg()), "--apply", "--evidence", str(ev)],
                        runner=lambda a, t: (1, "403 Forbidden"))
        self.assertEqual(code, 0)
        self.assertEqual(len(ev.read_text().splitlines()), 6)      # appended, never rewritten

    def test_bad_config(self):
        p = self.tmp / "bad.json"
        p.write_text(json.dumps({"canaries": [{"id": "x", "attempts": [{"as_role": "r", "argv": "aws s3 ls"}]}]}))
        self.assertEqual(quiet(probe.main, ["--config", str(p)])[0], 2)

    def test_example_config_loads(self):
        cfg = probe.load_config(ROOT / "probes.example.json")
        self.assertEqual(len(cfg["canaries"]), 3)


if __name__ == "__main__":
    unittest.main()
