"""Offline tests for mask_clone.py and its vendor SQL generators. Fake data only."""
import contextlib
import csv
import datetime as dt
import hashlib
import hmac
import io
import json
import math
import os
import re
import shlex
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import mask_clone as mc  # noqa: E402
import _vendor_sql as vs  # noqa: E402
from _kitpath import resolve  # noqa: E402

sys.path.insert(0, str(resolve("column-actions", start=HERE)))
sys.path.insert(0, str(resolve("data-classes", start=HERE)))
from column_actions import actions, tokenizer as tk  # noqa: E402
from data_classes.policy import parse_policy  # noqa: E402

sys.path.insert(0, str(HERE / "postgres"))
sys.path.insert(0, str(HERE / "snowflake"))
sys.path.insert(0, str(HERE / "databricks"))
sys.path.insert(0, str(HERE / "redshift"))
import postgres_mask_clone as pg  # noqa: E402
import snowflake_mask_clone as sf  # noqa: E402
import databricks_mask_clone as dbx  # noqa: E402
import redshift_mask_clone as rs  # noqa: E402

KEY_ENV = "MASK_CLONE_TEST_KEY"
KEY = "0123456789abcdef0123456789abcdef"  # test-only key, the one the column-actions goldens use
CUSTOMERS = [
    {"customer_id": "C001", "tenant_id": "T-A", "full_name": "Test Person One", "email": "one@example.com",
     "birth_date": "1980-01-15", "zip_code": "02134", "notes": "call 555-0101", "segment": "retail"},
    {"customer_id": "C002", "tenant_id": "T-A", "full_name": "Test Person Two", "email": "two@example.com",
     "birth_date": "1991-07-04", "zip_code": "10001", "notes": "", "segment": "retail"},
    {"customer_id": "C003", "tenant_id": "T-B", "full_name": "Test Person Three", "email": "three@example.com",
     "birth_date": "1975-12-31", "zip_code": "94105", "notes": "vip", "segment": "wholesale"},
]
ORDERS = [
    {"order_id": "O1", "tenant_id": "T-A", "customer_id": "C001", "card_number": "4111111111111111",
     "order_date": "2026-03-01", "amount": "10.00"},
    {"order_id": "O2", "tenant_id": "T-A", "customer_id": "C001", "card_number": "4111111111111111",
     "order_date": "2026-03-09", "amount": "12.50"},
    {"order_id": "O3", "tenant_id": "T-A", "customer_id": "C002", "card_number": "5555555555554444",
     "order_date": "2026-04-02", "amount": "7.25"},
    {"order_id": "O4", "tenant_id": "T-B", "customer_id": "C003", "card_number": "4111111111111111",
     "order_date": "2026-05-05", "amount": "99.99"},
]
DECISION = {"by": "privacy-officer", "justification": "mask-clone test fixture policy", "covers": ["tests"]}
SHIFT = {"action": "date_shift", "key_column": "customer_id"}
RULES = {
    "person_identifier": {"dev_copy": "hmac", "release": "drop"},
    "person_name": {"dev_copy": {"action": "fake", "kind": "name"}},
    "contact": {"dev_copy": {"action": "fake", "kind": "email"}},
    "birth": {"dev_copy": SHIFT},
    "location": {"dev_copy": {"action": "generalize", "how": "zip3"}},
    "free_text": {"dev_copy": "redact"},
    "financial": {"dev_copy": {"action": "preserve", "keep_last": 4}},
    "event_date": {"dev_copy": SHIFT},
    "credential": {"dev_copy": "null"},
}


def override(action, destination="dev_copy"):
    return {"destination": destination, "action": action, "reason": "join key shares one label",
            "decision": DECISION}


CUSTOMER_LABEL = [override({"action": "hmac", "label": "CUSTOMER"})]
CLASSES = [
    ("c.s.customer", "customer_id", "person_identifier", CUSTOMER_LABEL),
    ("c.s.customer", "full_name", "person_name", None),
    ("c.s.customer", "email", "contact", None),
    ("c.s.customer", "birth_date", "birth", None),
    ("c.s.customer", "zip_code", "location", None),
    ("c.s.customer", "notes", "free_text", None),
    ("c.s.customer", "segment", "", None),
    ("c.s.orders", "customer_id", "person_identifier", CUSTOMER_LABEL),
    ("c.s.orders", "card_number", "financial", None),
    ("c.s.orders", "order_date", "event_date", None),
]
CSV_FIELDS = ["object", "column", "data_classes", "extends", "overrides", "severity", "matched_on",
              "gated", "gate", "finding", "definition", "policy_version", "policy_sha256"]


def policy_doc(rules, version="mc.1"):
    return {"version": version, "classes": {
        name: {"severity": "high", "decision": DECISION, "rules": r} for name, r in rules.items()}}


def write_classes(path, rows, policy):
    """column_classes.csv as column-classify writes it, under `policy` (a policy document)."""
    p = parse_policy(policy)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n")
        w.writeheader()
        for obj, col, cls, overrides in rows:
            w.writerow({"object": obj, "column": col, "data_classes": cls, "extends": "",
                        "overrides": json.dumps(overrides) if overrides else "",
                        "severity": "high" if cls else "", "matched_on": f"name:{col}" if cls else "",
                        "gated": "false", "gate": "",
                        "finding": ("superseded" if overrides else "unmasked") if cls else "",
                        "definition": "", "policy_version": p.version, "policy_sha256": p.sha256})


def write_csv(path, rows, fields=None):
    fields = fields or list(rows[0].keys())
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def read_csv(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = mc.main(argv)
    return code, out.getvalue() + err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.src = self.d / "src"
        self.src.mkdir()
        write_csv(self.src / "customer.csv", CUSTOMERS)
        write_csv(self.src / "orders.csv", ORDERS)
        self.rules = json.loads(json.dumps(RULES))
        self.rows = list(CLASSES)
        self.policy_path = self.d / "policy.json"
        self.classes = self.d / "column_classes.csv"
        self.save_policy()
        self.cfg = json.loads((HERE / "mask-clone.example.json").read_text(encoding="utf-8"))
        self.cfg["key_env"] = KEY_ENV
        self.cfg["reference_tables"] = []
        self.cfg_path = self.d / "mask-clone.json"
        self.save_cfg()
        os.environ[KEY_ENV] = KEY

    def tearDown(self):
        os.environ.pop(KEY_ENV, None)
        self.tmp.cleanup()

    def save_policy(self, classified_under=None):
        """Write the policy, and the classes as column-classify wrote them under `classified_under`
        (default: the same policy)."""
        doc = policy_doc(self.rules)
        self.policy_path.write_text(json.dumps(doc), encoding="utf-8")
        write_classes(self.classes, self.rows, classified_under or doc)

    def save_cfg(self):
        self.cfg_path.write_text(json.dumps(self.cfg), encoding="utf-8")

    def base(self, cmd):
        return [cmd, "--classes", str(self.classes), "--policy", str(self.policy_path),
                "--config", str(self.cfg_path)]

    def csv_args(self, cmd, target="tgt"):
        return self.base(cmd) + ["--source-dir", str(self.src), "--target-dir", str(self.d / target)]

    def apply_args(self, *extra):
        return self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev", *extra]

    def plan(self):
        out = self.d / "plan.json"
        code, text = run(self.base("plan") + ["--out", str(out)])
        self.assertEqual(code, 0, text)
        return json.loads(out.read_text(encoding="utf-8"))


class PlanTests(Base):
    def test_plan_uses_dev_copy_rules(self):
        plan = self.plan()
        got = {(e["table"], e["column"]): (e["strategy"], e["params"], e["source"]) for e in plan["entries"]}
        self.assertEqual(got[("customer", "email")], ("fake", {"kind": "email"}, "class:contact"))
        self.assertEqual(got[("orders", "card_number")], ("preserve", {"keep_last": 4}, "class:financial"))
        self.assertEqual(got[("customer", "birth_date")],
                         ("date_shift", {"key_column": "customer_id"}, "class:birth"))
        self.assertEqual(got[("customer", "customer_id")][0], "hmac")
        self.assertTrue(got[("customer", "customer_id")][2].startswith("override:"))
        self.assertNotIn(("customer", "segment"), got, "a column nothing classified is not planned")
        self.assertEqual(plan["destination"], "dev_copy")
        # person_identifier's release rule is never the one used, and the override still wins
        self.rules["person_identifier"] = {"dev_copy": "null", "release": "hmac"}
        self.save_policy()
        got = {(e["table"], e["column"]): e["strategy"] for e in self.plan()["entries"]}
        self.assertEqual(got[("customer", "customer_id")], "hmac")
        self.rows = [r for r in self.rows if r[1] != "customer_id"] + [
            ("c.s.customer", "customer_id", "person_identifier", None)]
        self.save_policy()
        got = {(e["table"], e["column"]): e["strategy"] for e in self.plan()["entries"]}
        self.assertEqual(got[("customer", "customer_id")], "null")

    def test_drop_rule_is_refused_by_mask_clone(self):
        self.rules["free_text"] = {"dev_copy": "drop"}
        self.save_policy()
        code, text = run(self.base("plan"))
        self.assertEqual(code, 2, text)
        self.assertIn("customer.notes", text)
        self.assertIn("free_text", text)
        self.assertIn("mask-clone does not support action drop", text)

    def test_mask_rule_is_refused_by_mask_clone(self):
        self.rules["free_text"] = {"dev_copy": {"action": "mask", "keep_last": 2}}
        self.save_policy()
        code, text = run(self.base("plan"))
        self.assertEqual(code, 2, text)
        self.assertIn("mask-clone does not support action mask", text)

    def test_class_without_dev_copy_rule_is_a_gap(self):
        self.rules["financial"] = {"release": "drop"}
        self.save_policy()
        code, text = run(self.base("plan"))
        self.assertEqual(code, 1, text)
        self.assertIn("GAP   orders.card_number", text)
        self.assertIn("no dev_copy rule for class financial", text)
        code, text = run(self.apply_args())
        self.assertEqual(code, 1, text)
        self.assertIn("REFUSED", text)
        self.assertFalse((self.d / "tgt").exists())

    def test_unknown_class_exits_2(self):
        self.rows.append(("c.s.customer", "segment", "unheard_of", None))
        self.save_policy()
        code, text = run(self.base("plan"))
        self.assertEqual(code, 2, text)
        self.assertIn("unknown class 'unheard_of'", text)

    def test_classified_under_other_policy_refuses(self):
        stale = policy_doc(self.rules, version="mc.0")
        self.save_policy(classified_under=stale)
        current = parse_policy(policy_doc(self.rules))
        for cmd in (self.base("plan"), self.apply_args(), self.csv_args("verify")):
            with self.subTest(cmd=cmd[0]):
                code, text = run(cmd)
                self.assertEqual(code, 2, text)
                self.assertIn(parse_policy(stale).sha256, text)
                self.assertIn(current.sha256, text)
        self.assertFalse((self.d / "tgt").exists())

    def test_keep_rule_is_planned_but_leaves_values(self):
        self.rules["free_text"] = {"dev_copy": "keep"}
        self.save_policy()
        got = {(e["table"], e["column"]): e["strategy"] for e in self.plan()["entries"]}
        self.assertEqual(got[("customer", "notes")], "keep")
        code, text = run(self.apply_args())
        self.assertEqual(code, 0, text)
        self.assertEqual([r["notes"] for r in read_csv(self.d / "tgt" / "customer.csv")],
                         [c["notes"] for c in CUSTOMERS])
        code, text = run(self.csv_args("verify"))
        self.assertEqual(code, 0, text)        # a recorded keep is not a leak

    def test_same_column_under_two_objects_must_agree(self):
        self.rows.append(("other.customer", "notes", "credential", None))
        self.save_policy()
        code, text = run(self.base("plan"))
        self.assertEqual(code, 2, text)
        self.assertIn("customer.notes", text)
        self.assertIn("c.s.customer", text)
        self.assertIn("other.customer", text)
        # the same resolution under both objects merges
        self.rows[-1] = ("other.customer", "notes", "free_text", None)
        self.save_policy()
        self.plan()

    def test_two_objects_with_different_token_labels_must_agree(self):
        self.rules["contact_id"] = {"dev_copy": "hmac"}
        self.rows.append(("c.s.customer", "ref", "person_identifier", None))
        self.rows.append(("other.customer", "ref", "contact_id", None))
        self.save_policy()
        code, text = run(self.base("plan"))
        self.assertEqual(code, 2, text)
        self.assertIn("customer.ref", text)

    def test_old_config_shape_exits_2_naming_the_new_key(self):
        for key, value, phrase in (
                ("strategies_by_class", {"person_identifier": "hmac"}, "classes.<class>.rules.dev_copy"),
                ("strategies_by_column", {"customer.email": "hmac"}, "columns.<object>.<column>.overrides"),
                ("date_shift", {"span_days": 30}, "key_column")):
            with self.subTest(key=key):
                cfg = dict(self.cfg, **{key: value})
                self.cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
                code, text = run(self.base("plan"))
                self.assertEqual(code, 2, text)
                self.assertIn(key, text)
                self.assertIn(phrase, text)

    def test_policy_is_required(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            mc.main(["plan", "--classes", str(self.classes), "--config", str(self.cfg_path)])
        self.assertEqual(cm.exception.code, 2)


class RunVerifyCsvTests(Base):
    def test_missing_key_fails_closed(self):
        os.environ.pop(KEY_ENV)
        code, text = run(self.apply_args())
        self.assertEqual(code, 2)
        self.assertIn(KEY_ENV, text)
        self.assertFalse((self.d / "tgt").exists())

    def test_apply_without_envs_is_config_error(self):
        code, text = run(self.csv_args("run") + ["--apply"])
        self.assertEqual(code, 2, text)
        self.assertIn("--source-env", text)
        self.assertFalse((self.d / "tgt").exists())
        code, text = run(self.csv_args("run") + ["--apply", "--source-env", "prod"])
        self.assertEqual(code, 2, text)
        self.assertIn("--target-env", text)

    def test_manifest_has_kind_flow_and_outputs(self):
        code, text = run(self.apply_args())
        self.assertEqual(code, 0, text)
        m = json.loads((self.d / "tgt" / "mask-clone-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["kind"], "redaction-manifest")
        self.assertEqual(m["flow"], {"source_env": "prod", "target_env": "dev"})
        self.assertEqual({o["table"] for o in m["outputs"]}, {"customer", "orders"})
        for o in m["outputs"]:
            self.assertEqual(o["sha256"], m["tables"][o["table"]]["sha256"])
            self.assertEqual(len(o["sha256"]), 64)

    def test_manifest_records_policy(self):
        code, text = run(self.apply_args())
        self.assertEqual(code, 0, text)
        m = json.loads((self.d / "tgt" / "mask-clone-manifest.json").read_text(encoding="utf-8"))
        p = parse_policy(policy_doc(self.rules))
        self.assertEqual(m["policy"], {"version": "mc.1", "sha256": p.sha256})
        self.assertEqual(m["destination"], "dev_copy")
        self.assertEqual(m["tool"], "mask-clone")
        self.assertEqual(m["key_fingerprint"], tk.key_fingerprint(KEY.encode()))
        self.assertEqual(m["tables"]["customer"]["columns"]["email"], "fake")
        self.assertEqual(m["counts"]["hmac"], 7)          # 3 customer ids + 4 order customer ids

    def test_no_table_means_no_manifest(self):
        empty = self.d / "empty"
        empty.mkdir()
        self.cfg.pop("tables")
        self.save_cfg()
        code, text = run(self.base("run") + ["--source-dir", str(empty), "--target-dir", str(self.d / "tgt"),
                                             "--apply", "--source-env", "prod", "--target-env", "dev"])
        self.assertEqual(code, 2, text)
        self.assertIn("no outputs", text)
        self.assertFalse((self.d / "tgt" / "mask-clone-manifest.json").exists())

    def test_hmac_tokens_unchanged_after_move(self):
        # Goldens recorded from the old _tokenizer.py (Task 13): the same key, label and value give
        # the same token, so a copy made before the move still joins to one made after it.
        self.rules["email_class"] = {"dev_copy": {"action": "hmac", "label": "EMAIL"}}
        self.rules["card"] = {"dev_copy": {"action": "preserve", "keep_last": 4}}
        self.rows = [("c.s.people", "email", "email_class", None), ("c.s.people", "pan", "card", None)]
        self.save_policy()
        write_csv(self.src / "people.csv", [{"tenant_id": "T-A", "email": "alice@example.com",
                                             "pan": "4111111111111111"}])
        self.cfg.update(tables=["people"], primary_keys={}, joins=[])
        self.save_cfg()
        code, text = run(self.apply_args())
        self.assertEqual(code, 0, text)
        row = read_csv(self.d / "tgt" / "people.csv")[0]
        self.assertEqual(row["email"], "EMAIL_e2143b6a7492")
        self.assertEqual(row["pan"], "0476530587831111")

    def test_preview_writes_nothing(self):
        code, text = run(self.csv_args("run"))
        self.assertEqual(code, 0, text)
        self.assertIn("preview only", text)
        self.assertFalse((self.d / "tgt").exists())

    def test_run_apply_then_verify_passes(self):
        code, text = run(self.apply_args("--tenant-filter", "T-A"))
        self.assertEqual(code, 0, text)
        cust = read_csv(self.d / "tgt" / "customer.csv")
        orders = read_csv(self.d / "tgt" / "orders.csv")
        self.assertEqual({r["tenant_id"] for r in cust + orders}, {"T-A"})
        self.assertEqual(len(cust), 2)
        self.assertEqual(len(orders), 3)
        for r in cust:
            self.assertTrue(r["customer_id"].startswith("CUSTOMER_"))
            self.assertRegex(r["email"], r"^user\.[0-9a-f]{8}@example\.com$")
            self.assertIn(r["full_name"].split()[0], actions.FAKE_FIRST)
            self.assertEqual(len(r["zip_code"]), 3)
            self.assertEqual(r["segment"], "retail")
        self.assertEqual(cust[0]["notes"], "[REDACTED]")
        self.assertEqual(cust[1]["notes"], "", "an empty value stays empty")
        self.assertEqual(orders[0]["card_number"][-4:], "1111")
        self.assertNotEqual(orders[0]["card_number"], "4111111111111111")
        self.assertEqual(len(orders[0]["card_number"]), 16)
        manifest = json.loads((self.d / "tgt" / "mask-clone-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["tenant_filter"], ["T-A"])
        self.assertEqual(manifest["tables"]["customer"]["rows_written"], 2)
        self.assertEqual(len(manifest["key_fingerprint"]), 12)
        self.assertNotIn(os.environ[KEY_ENV], json.dumps(manifest))
        code, text = run(self.csv_args("verify") + ["--tenant-filter", "T-A"])
        self.assertEqual(code, 0, text)
        self.assertIn("child row(s) still match", text)

    def test_mixed_case_classes_still_mask_the_source_columns(self):
        # C1: the classes file says CUSTOMER / Email; the source says customer / email
        self.rows = [(o.replace("customer", "CUSTOMER"), c.title() if c in ("email", "full_name") else c, k, v)
                     for o, c, k, v in self.rows]
        self.save_policy()
        code, text = run(self.apply_args())
        self.assertEqual(code, 0, text)
        out = (self.d / "tgt" / "customer.csv").read_text(encoding="utf-8")
        for r in CUSTOMERS:
            self.assertNotIn(r["email"], out)
            self.assertNotIn(r["full_name"], out)
        code, text = run(self.csv_args("verify"))
        self.assertEqual(code, 0, text)

    def test_planned_table_or_column_not_in_source_refuses_before_writing(self):
        for extra, said in ((("c.s.ghost", "email", "contact", None), "ghost"),
                            (("c.s.customer", "e_mail", "contact", None), "customer.e_mail")):
            with self.subTest(said=said):
                self.rows = list(CLASSES) + [extra]
                self.save_policy()
                target = "tgt_" + said.replace(".", "_")
                code, text = run(self.csv_args("run", target) + ["--apply", "--source-env", "prod",
                                                                "--target-env", "dev"])
                self.assertEqual(code, 1, text)
                self.assertIn(said, text)
                self.assertFalse((self.d / target / "customer.csv").exists(), "nothing is written")

    def test_verify_fails_a_planned_table_or_column_not_in_source(self):
        code, text = run(self.apply_args())
        self.assertEqual(code, 0, text)
        self.rows = list(CLASSES) + [("c.s.ghost", "email", "contact", None),
                                     ("c.s.customer", "e_mail", "contact", None)]
        self.save_policy()
        code, text = run(self.csv_args("verify"))
        self.assertEqual(code, 1, text)
        self.assertRegex(text, r"FAIL  .*ghost")
        self.assertRegex(text, r"FAIL  .*customer\.e_mail")

    def save_unclassified(self, rule):
        doc = dict(policy_doc(self.rules), unclassified={"dev_copy": rule})
        self.policy_path.write_text(json.dumps(doc), encoding="utf-8")
        write_classes(self.classes, self.rows, doc)

    def test_uncatalogued_columns_take_the_unclassified_rule(self):
        # orders.amount, orders.order_id and tenant_id have no row in the classes file; segment has
        # a row with no class
        self.save_unclassified("hmac")
        code, text = run(self.apply_args())
        self.assertEqual(code, 0, text)
        orders = read_csv(self.d / "tgt" / "orders.csv")
        cust = read_csv(self.d / "tgt" / "customer.csv")
        self.assertTrue(all(r["amount"].startswith("AMOUNT_") for r in orders))
        self.assertTrue(all(r["tenant_id"].startswith("TENANT_ID_") for r in orders + cust))
        self.assertTrue(all(r["segment"].startswith("SEGMENT_") for r in cust))
        manifest = json.loads((self.d / "tgt" / "mask-clone-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["tables"]["orders"]["columns"]["amount"], "hmac")
        code, text = run(self.csv_args("verify"))
        self.assertEqual(code, 0, text)
        self.assertIn("orders: 4 sampled row(s), 6 masked column(s)", text)

    def test_uncatalogued_columns_are_kept_without_the_field(self):
        code, text = run(self.apply_args())
        self.assertEqual(code, 0, text)
        self.assertEqual([r["amount"] for r in read_csv(self.d / "tgt" / "orders.csv")],
                         [r["amount"] for r in ORDERS])

    def test_unclassified_rule_mask_clone_cannot_apply_is_exit_2(self):
        self.rows = [r for r in self.rows if r[2]]      # no row without a class: the rule still binds
        self.save_unclassified("drop")
        code, text = run(self.base("plan"))
        self.assertEqual(code, 2, text)
        self.assertIn("columns with no row in the classes file", text)
        self.assertIn("does not support action drop", text)

    def test_date_shift_is_consistent_per_entity(self):
        run(self.apply_args())
        orders = read_csv(self.d / "tgt" / "orders.csv")
        # O1 and O2 belong to C001: 8 days apart in the source, still 8 days apart after shifting
        d1 = dt.date.fromisoformat(orders[0]["order_date"])
        d2 = dt.date.fromisoformat(orders[1]["order_date"])
        self.assertEqual((d2 - d1).days, 8)
        self.assertNotEqual(orders[0]["order_date"], "2026-03-01")

    def test_verify_catches_leaked_value(self):
        run(self.apply_args())
        path = self.d / "tgt" / "customer.csv"
        rows = read_csv(path)
        rows[0]["email"] = CUSTOMERS[0]["email"]
        write_csv(path, rows)
        code, text = run(self.csv_args("verify"))
        self.assertEqual(code, 1)
        self.assertIn("customer.email: target value equals source value", text)

    def test_verify_catches_broken_join(self):
        self.rows = [r if r[:2] != ("c.s.orders", "customer_id") else
                     r[:3] + ([override({"action": "hmac", "label": "OTHER"})],) for r in self.rows]
        self.save_policy()
        run(self.apply_args())
        code, text = run(self.csv_args("verify"))
        self.assertEqual(code, 1)
        self.assertIn("join orders.customer_id -> customer.customer_id", text)

    def test_verify_catches_stray_tenant(self):
        run(self.apply_args())           # no filter: both tenants copied
        code, text = run(self.csv_args("verify") + ["--tenant-filter", "T-A"])
        self.assertEqual(code, 1)
        self.assertIn("outside the filter", text)

    def test_table_without_tenant_column_refused(self):
        write_csv(self.src / "lookup.csv", [{"code": "X", "label": "fake"}])
        self.cfg["tables"] = ["customer", "orders", "lookup"]
        self.save_cfg()
        code, text = run(self.apply_args("--tenant-filter", "T-A"))
        self.assertEqual(code, 1)
        self.assertIn("REFUSED  lookup", text)
        self.cfg["reference_tables"] = ["lookup"]
        self.save_cfg()
        code, text = run(self.apply_args("--tenant-filter", "T-A"))
        self.assertEqual(code, 0, text)

    def test_existing_target_needs_replace(self):
        self.assertEqual(run(self.apply_args())[0], 0)
        self.assertEqual(run(self.apply_args())[0], 2)
        self.assertEqual(run(self.apply_args("--replace"))[0], 0)


class SqliteTests(Base):
    def sqlite_source(self, tables):
        sdb = self.d / "src.sqlite"
        con = sqlite3.connect(sdb)
        for name, (cols, rows) in tables.items():
            con.execute(f"CREATE TABLE {name} ({', '.join(cols)})")
            con.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(cols))})", rows)
        con.commit()
        con.close()
        return sdb

    def test_sqlite_run_and_verify(self):
        sdb = self.sqlite_source({name: (list(rows[0]), [[r[c] for c in rows[0]] for r in rows])
                                  for name, rows in (("customer", CUSTOMERS), ("orders", ORDERS))})
        tdb = self.d / "tgt.sqlite"
        args = ["--source-db", str(sdb), "--target-db", str(tdb), "--tenant-filter", "T-B"]
        code, text = run(self.base("run") + args + ["--apply", "--source-env", "prod", "--target-env", "dev"])
        self.assertEqual(code, 0, text)
        con = sqlite3.connect(tdb)
        rows = con.execute("SELECT customer_id, tenant_id, email FROM customer").fetchall()
        con.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], "T-B")
        self.assertEqual(rows[0][0], tk.token(KEY.encode(), "C003", "CUSTOMER"))
        self.assertTrue(Path(str(tdb) + ".manifest.json").exists())
        code, text = run(self.base("verify") + args)
        self.assertEqual(code, 0, text)

    def test_keep_passes_non_string_values_through_untouched(self):
        # keep returns str(value) in column-actions; on the DB path a kept int, date or NULL must
        # reach the target as the unclassified column would, not as "None" or a reformatted value.
        when = dt.date(2024, 1, 2)
        entry = {"table": "t", "column": "n", "strategy": "keep", "label": "N", "params": {}}
        masker = mc.Masker(KEY.encode())
        row = {"n": 5, "d": when, "z": None}
        out = mc.mask_row(row, {"n": entry, "d": dict(entry, column="d"), "z": dict(entry, column="z")}, masker)
        self.assertEqual(out, row)
        self.assertIs(type(out["n"]), int)
        self.assertIs(type(out["d"]), dt.date)
        self.assertEqual(masker.counts, {})
        self.rules = {"public_count": {"dev_copy": "keep"}, "person_identifier": {"dev_copy": "hmac"}}
        self.rows = [("db.stats", "visits", "public_count", None), ("db.stats", "who", "person_identifier", None)]
        self.save_policy()
        self.cfg.update(tables=["stats"], primary_keys={}, joins=[])
        self.save_cfg()
        sdb = self.sqlite_source({"stats": (["tenant_id", "who", "visits", "plain"],
                                            [["T-A", "p1", 5, 5], ["T-A", "p2", None, None], ["T-A", 42, 0, 0]])})
        tdb = self.d / "tgt.sqlite"
        args = ["--source-db", str(sdb), "--target-db", str(tdb)]
        code, text = run(self.base("run") + args + ["--apply", "--source-env", "prod", "--target-env", "dev"])
        self.assertEqual(code, 0, text)
        con = sqlite3.connect(tdb)
        got = con.execute("SELECT visits, plain, who FROM stats").fetchall()
        con.close()
        self.assertEqual([(v, p) for v, p, _ in got], [("5", "5"), (None, None), ("0", "0")])
        self.assertEqual(got[2][2], tk.token(KEY.encode(), "42", "PERSON_IDENTIFIER"))

    def test_unsafe_identifier_refused(self):
        with self.assertRaises(mc.ConfigError):
            mc._q("customer; DROP TABLE x")


class VendorSqlTests(Base):
    """Snapshot tests of the generators, rewritten for the column-actions names (fake, preserve,
    generalize how=...), the empty-value guard and the fail-closed guards. preserve has no SQL form,
    so the plan here tokenises card numbers instead."""

    def setUp(self):
        super().setUp()
        self.rules["financial"] = {"dev_copy": "hmac"}
        self.save_policy()

    def test_postgres_physical_copy(self):
        sql = pg.generate(self.plan(), "prod", "dev", tenants=["T-A"])
        self.assertIn("CREATE EXTENSION IF NOT EXISTS pgcrypto;", sql)
        self.assertIn("CREATE TABLE dev.customer AS SELECT * FROM prod.customer WHERE tenant_id IN ('T-A');", sql)
        self.assertIn("current_setting('mask.key')", sql)
        self.assertIn("'CUSTOMER' || chr(31)", sql)
        self.assertIn("VACUUM FULL dev.customer;", sql)
        self.assertIn("customer_id = CASE WHEN customer_id IS NULL THEN NULL WHEN (customer_id)::text = '' "
                      "THEN '' ELSE 'CUSTOMER_' || LEFT(encode(hmac(", sql)
        self.assertIn("'DATESHIFT' || chr(31) || (customer_id)::text", sql)
        self.assertIn("'FAKE_CONTACT' || chr(31)", sql)
        self.assertIn("'user.' || LEFT(", sql)
        self.assertIn("LEFT(TRIM((zip_code)::text), 3)", sql)
        self.assertIn("birth_date = CASE WHEN birth_date IS NULL THEN NULL WHEN (birth_date)::text = '' THEN '' "
                      "ELSE (CASE WHEN NULLIF(substring((birth_date)::text from "
                      "'(^[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}$)'), '') IS NULL THEN NULL ELSE to_char((birth_date)::date + ", sql)
        self.assertNotIn("segment =", sql)
        self.assertNotIn(KEY, sql)

    def test_snowflake_clone_and_policies(self):
        plan = self.plan()
        sql = sf.generate(plan, "PROD_DB", "DEV_DB", unmask_role="data_owner", tenants=["T-A"])
        self.assertIn("CREATE DATABASE DEV_DB CLONE PROD_DB;", sql)
        self.assertIn("DATA_RETENTION_TIME_IN_DAYS = 0", sql)
        self.assertIn("DELETE FROM DEV_DB.PUBLIC.orders WHERE tenant_id NOT IN ('T-A');", sql)
        self.assertIn("CREATE OR REPLACE MASKING POLICY DEV_DB.PUBLIC.MP_CUSTOMER_EMAIL AS (val STRING)", sql)
        self.assertIn("IS_ROLE_IN_SESSION('data_owner')", sql)
        self.assertIn("SET MASKING POLICY DEV_DB.PUBLIC.MP_CUSTOMER_BIRTH_DATE USING (birth_date, customer_id);", sql)
        self.assertIn("SHA2(DEV_DB.PUBLIC.MASK_SALT() || 'FAKE_PERSON_NAME' || '|'", sql)
        phys = sf.generate(plan, "PROD_DB", "DEV_DB", physical=True)
        self.assertIn("UPDATE DEV_DB.PUBLIC.customer SET\n", phys)
        self.assertIn("  email = ", phys)
        self.assertNotIn("MASKING POLICY", phys)

    def test_databricks_clone_and_masks(self):
        plan = self.plan()
        sql = dbx.generate(plan, "cat.prod", "cat.dev", unmask_group="data-owner")
        self.assertIn("CREATE TABLE cat.dev.customer SHALLOW CLONE cat.prod.customer;", sql)
        self.assertIn("ALTER TABLE cat.dev.customer ALTER COLUMN email SET MASK cat.dev.mask_customer_email;", sql)
        self.assertIn("SET MASK cat.dev.mask_customer_birth_date USING COLUMNS (customer_id);", sql)
        self.assertIn("secret('mask', 'salt')", sql)
        sub = dbx.generate(plan, "cat.prod", "cat.dev", tenants=["T-A"])
        self.assertIn("CREATE TABLE cat.dev.customer AS SELECT * FROM cat.prod.customer WHERE tenant_id IN ('T-A');", sub)
        self.assertNotIn("SHALLOW CLONE", sub)

    def test_redshift_ddm(self):
        plan = self.plan()
        sql = rs.generate(plan, "prod", "dev", unmask_role="data_owner", tenants=["T-A"])
        self.assertIn("CREATE TABLE dev.orders AS SELECT * FROM prod.orders WHERE tenant_id IN ('T-A');", sql)
        self.assertIn("CREATE MASKING POLICY mp_customer_email WITH (val VARCHAR(256))", sql)
        self.assertIn("ATTACH MASKING POLICY mp_customer_email ON dev.customer(email) TO PUBLIC;", sql)
        self.assertIn("ATTACH MASKING POLICY mp_customer_birth_date ON dev.customer(birth_date) USING (birth_date, customer_id) TO PUBLIC;", sql)
        self.assertIn("TO ROLE data_owner PRIORITY 100;", sql)
        phys = rs.generate(plan, "prod", "dev", physical=True)
        self.assertIn("VACUUM DELETE ONLY dev.customer TO 100 PERCENT;", phys)

    def test_keep_entries_emit_no_sql(self):
        self.rules["free_text"] = {"dev_copy": "keep"}
        self.save_policy()
        sql = pg.generate(self.plan(), "prod", "dev")
        self.assertNotIn("notes =", sql)

    def test_generators_refuse_gaps_and_bad_identifiers(self):
        p = self.d / "plan.json"
        p.write_text(json.dumps({"entries": [], "gaps": [{"table": "t"}]}), encoding="utf-8")
        with self.assertRaises(vs.GenError):
            vs.load_plan(str(p))
        with self.assertRaises(vs.GenError):
            pg.generate(self.plan(), "prod; drop", "dev")

    def test_fake_digits_is_refused_in_sql(self):
        self.rules["person_name"] = {"dev_copy": {"action": "fake", "kind": "digits"}}
        self.save_policy()
        p = self.d / "plan.json"
        self.assertEqual(run(self.base("plan") + ["--out", str(p)])[0], 0)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = vs.run(pg.main, ["--plan", str(p), "--source-schema", "prod", "--target-schema", "dev"])
        self.assertEqual(code, 2)
        self.assertIn("fake kind digits", err.getvalue())
        self.assertIn("customer.full_name", err.getvalue())

    def test_preserve_is_refused_in_sql(self):
        self.rules["financial"] = {"dev_copy": {"action": "preserve", "keep_last": 4}}
        self.save_policy()
        p = self.d / "plan.json"
        self.assertEqual(run(self.base("plan") + ["--out", str(p)])[0], 0)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = vs.run(pg.main, ["--plan", str(p), "--source-schema", "prod", "--target-schema", "dev"])
        self.assertEqual(code, 2)
        self.assertIn("orders.card_number", err.getvalue())
        self.assertIn("preserve", err.getvalue())

    def test_plan_with_an_unclassified_rule_is_refused_in_sql(self):
        doc = dict(policy_doc(self.rules), unclassified={"dev_copy": "hmac"})
        self.policy_path.write_text(json.dumps(doc), encoding="utf-8")
        write_classes(self.classes, self.rows, doc)
        p = self.d / "plan.json"
        code, text = run(self.base("plan") + ["--out", str(p)])
        self.assertEqual(code, 0, text)
        self.assertIn("REST  columns with no row in the classes file: hmac", text)
        self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["unclassified"]["strategy"], "hmac")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = vs.run(pg.main, ["--plan", str(p), "--source-schema", "prod", "--target-schema", "dev"])
        self.assertEqual(code, 2)
        self.assertIn("unclassified dev_copy rule is hmac", err.getvalue())
        self.assertNotIn("unclassified", json.dumps(self.plan_without_field()))

    def plan_without_field(self):
        self.save_policy()
        return self.plan()

    def test_cli_emits_sql(self):
        p = self.d / "plan.json"
        run(self.base("plan") + ["--out", str(p)])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pg.main(["--plan", str(p), "--source-schema", "prod", "--target-schema", "dev"])
        self.assertEqual(code, 0)
        self.assertIn("UPDATE dev.customer SET", out.getvalue())


class SqliteDialect(vs.Dialect):
    """The generators' shared expression code over SQLite, with the keyed hash and the regex search
    as Python functions. Only the dialect primitives differ from a warehouse, so equal outputs here
    mean the SQL formula and the Python rule agree."""
    name = "sqlite"

    def keyed_hex(self, label, val):
        return f"khex({vs.lit(label)}, {val})"

    def left(self, s, n):
        return f"substr({s}, 1, {n})"

    def hex8_to_int(self, h):
        return f"hexint({h})"

    def to_number(self, val):
        return f"CAST({val} AS REAL)"

    def to_text(self, x):
        return f"CAST(CAST({x} AS INTEGER) AS TEXT)"

    def as_text(self, x):
        return f"CAST({x} AS TEXT)"

    def regex_substr(self, val, pattern):
        return f"rx({val}, {vs.lit(pattern)})"

    def is_ascii(self, x):
        return f"(length(CAST({x} AS BLOB)) = length({x}))"

    def add_days(self, val, days):
        return f"addd({val}, {days})"


def _add_days(value, days):
    """A warehouse's date + n days, formatted YYYY-MM-DD; reads Y-M-D with 1- or 2-digit parts."""
    if value is None or days is None:
        return None
    y, m, d = (int(x) for x in value.split("-"))
    return (dt.date(y, m, d) + dt.timedelta(days=days)).isoformat()


def _search(value, pattern):
    m = None if value is None else re.search(pattern, value)
    return m.group(0) if m else None


def sqlite_eval(expr, values):
    con = sqlite3.connect(":memory:")
    con.create_function("khex", 2, lambda label, v: None if v is None else hmac.new(
        KEY.encode(), label.encode() + b"\x1f" + str(v).encode(), hashlib.sha256).hexdigest())
    con.create_function("hexint", 1, lambda h: None if h is None else int(h, 16))
    con.create_function("MOD", 2, lambda a, b: None if a is None else a % b)
    con.create_function("FLOOR", 1, lambda x: None if x is None else math.floor(x))
    con.create_function("LPAD", 3, lambda s, n, c: None if s is None else s.rjust(n, c))
    con.create_function("rx", 2, _search)
    con.create_function("addd", 2, _add_days)
    con.execute("CREATE TABLE t (v, k)")
    con.executemany("INSERT INTO t VALUES (?, ?)", [(v, v) for v in values])
    got = [r[0] for r in con.execute(f"SELECT {expr} FROM t ORDER BY rowid")]
    con.close()
    return got


class SqlPythonParityTests(unittest.TestCase):
    """The SQL a generator emits must give what mask_clone.py run gives for the same value."""

    def same(self, strategy, params, values, label="CONTACT"):
        entry = {"table": "t", "column": "v", "strategy": strategy, "label": label, "params": params}
        sql = sqlite_eval(vs.expression(entry, "v", "k", SqliteDialect()), values)
        masker = mc.Masker(KEY.encode())
        py = [masker.apply(entry, v, {"v": v, "k": v}) for v in values]
        self.assertEqual(sql, py)
        return py

    def test_fake_matches_column_actions(self):
        values = ["alice@example.com", "bob", "555-0100", "", None, "Ünïcode"]
        for kind in ("email", "phone", "name", "text"):
            with self.subTest(kind=kind):
                got = self.same("fake", {"kind": kind}, values)
                self.assertEqual(got[0], actions.apply("alice@example.com", {"action": "fake", "kind": kind},
                                                       key=KEY.encode(), label="CONTACT"))
        self.same("fake", {}, values, label="Mixed_Case")
        self.assertEqual(self.same("fake", {"kind": "name"}, ["alice@example.com"], label="EMAIL"),
                         ["Casey Dummy"])          # the column-actions golden

    def test_hmac_matches(self):
        self.assertEqual(self.same("hmac", {}, ["alice@example.com", "", None], label="EMAIL")[0],
                         "EMAIL_e2143b6a7492")

    def test_generalize_year_and_month_search_anywhere(self):
        values = ["2024-03-15", "2024-3-5", "born 2024-03-01 in X", "1999", "in 1999.", "x2024-01",
                  "2024-123", "12345-01", "no date", "2024-ab", "", None, "15/03/2024",
                  "é2024-01", "\u06632024-01", "Zoë1999"]
        self.same("generalize", {"how": "year"}, values)
        self.same("generalize", {"how": "month"}, values)

    def test_date_shift_matches_and_reads_only_iso_dates(self):
        values = ["2024-03-15", "2024-3-5", "1999-12-31", "03/15/2024", "15.03.2024", "2024-03-15 ",
                  "x2024-03-15", "", None]
        got = self.same("date_shift", {"key_column": "k", "span_days": 30}, values)
        self.assertEqual(got[3:7], [None] * 4, "only the ISO dates Python reads are shifted")
        # a timestamp is shifted by Python, keeping its time; the SQL has no faithful form and nulls it
        entry = {"table": "t", "column": "v", "strategy": "date_shift", "label": "X", "params": {"key_column": "k"}}
        sql = sqlite_eval(vs.expression(entry, "v", "k", SqliteDialect()), ["2024-03-15T10:00:00", "2024-03-15 10:00:00"])
        self.assertEqual(sql, [None, None])

    def test_other_generalize_rules_match(self):
        self.same("generalize", {"how": "zip3"}, [" 02134", "10001", ""])
        self.same("generalize", {"how": "prefix", "n": 2}, ["abcdef", "a", ""])
        self.same("generalize", {"how": "bucket", "n": 10}, ["47", "40", "9.5", ""])

    def test_constants_and_empty_values_match(self):
        self.same("null", {}, ["x", "", None])
        self.same("redact", {}, ["x", "", None])
        self.same("redact", {"text": "<gone>"}, ["x", ""])


class EntrypointTests(unittest.TestCase):
    def test_documented_entrypoints_parse(self):
        manifest = json.loads((HERE / "module.json").read_text(encoding="utf-8"))
        parsed = 0
        for name, line in manifest["entrypoints"].items():
            argv = shlex.split(line)
            if argv[1] != "mask_clone.py":
                continue
            with self.subTest(entrypoint=name), contextlib.redirect_stderr(io.StringIO()):
                mc.build_parser().parse_args(argv[2:])
            parsed += 1
        self.assertEqual(parsed, 3)


if __name__ == "__main__":
    unittest.main()
