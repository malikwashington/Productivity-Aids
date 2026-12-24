"""Offline tests for mask_clone.py and its vendor SQL generators. Fake data only."""
import contextlib
import csv
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import mask_clone as mc  # noqa: E402
import _tokenizer as tk  # noqa: E402
import _vendor_sql as vs  # noqa: E402

sys.path.insert(0, str(HERE / "postgres"))
sys.path.insert(0, str(HERE / "snowflake"))
sys.path.insert(0, str(HERE / "databricks"))
sys.path.insert(0, str(HERE / "redshift"))
import postgres_mask_clone as pg  # noqa: E402
import snowflake_mask_clone as sf  # noqa: E402
import databricks_mask_clone as dbx  # noqa: E402
import redshift_mask_clone as rs  # noqa: E402

KEY_ENV = "MASK_CLONE_TEST_KEY"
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
CLASSES = [
    ("c.s.customer", "customer_id", "person_identifier"),
    ("c.s.customer", "full_name", "person_identifier"),
    ("c.s.customer", "email", "person_identifier"),
    ("c.s.customer", "birth_date", "person_identifier"),
    ("c.s.customer", "zip_code", "person_identifier"),
    ("c.s.customer", "notes", "person_identifier"),
    ("c.s.customer", "segment", ""),
    ("c.s.orders", "customer_id", "person_identifier"),
    ("c.s.orders", "card_number", "financial"),
    ("c.s.orders", "order_date", "person_attribute"),
]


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
        self.classes = self.d / "column_classes.csv"
        with open(self.classes, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["object", "column", "data_classes", "severity", "matched_on", "gated", "gate",
                        "finding", "definition"])
            for o, c, k in CLASSES:
                w.writerow([o, c, k, "high" if k else "", "", "false", "", "unmasked" if k else "", ""])
        self.cfg = json.loads((HERE / "mask-clone.example.json").read_text(encoding="utf-8"))
        self.cfg["key_env"] = KEY_ENV
        self.cfg["reference_tables"] = []
        self.cfg["strategies_by_column"]["orders.order_date"] = {"strategy": "date_shift"}
        self.cfg_path = self.d / "mask-clone.json"
        self.save_cfg()
        os.environ[KEY_ENV] = "unit-test-key-not-a-secret-0123"

    def tearDown(self):
        os.environ.pop(KEY_ENV, None)
        self.tmp.cleanup()

    def save_cfg(self):
        self.cfg_path.write_text(json.dumps(self.cfg), encoding="utf-8")

    def base(self, cmd):
        return [cmd, "--classes", str(self.classes), "--config", str(self.cfg_path)]

    def csv_args(self, cmd, target="tgt"):
        return self.base(cmd) + ["--source-dir", str(self.src), "--target-dir", str(self.d / target)]


class PlanTests(Base):
    def test_complete_plan_writes_json(self):
        out = self.d / "plan.json"
        code, text = run(self.base("plan") + ["--out", str(out)])
        self.assertEqual(code, 0, text)
        plan = json.loads(out.read_text(encoding="utf-8"))
        strategies = {(e["table"], e["column"]): e["strategy"] for e in plan["entries"]}
        self.assertEqual(strategies[("customer", "email")], "synth")
        self.assertEqual(strategies[("orders", "card_number")], "format_preserving")
        self.assertNotIn(("customer", "segment"), strategies)

    def test_gap_exits_1_with_list(self):
        del self.cfg["strategies_by_class"]["financial"]
        self.save_cfg()
        code, text = run(self.base("plan"))
        self.assertEqual(code, 1)
        self.assertIn("GAP   orders.card_number", text)
        self.assertIn("no strategy for class financial", text)

    def test_keep_is_a_gap(self):
        self.cfg["strategies_by_column"]["customer.notes"] = "keep"
        self.save_cfg()
        code, text = run(self.base("plan"))
        self.assertEqual(code, 1)
        self.assertIn("'keep' is not a masking strategy", text)

    def test_most_restrictive_class_wins(self):
        entries, gaps = mc.build_plan(
            [{"object": "t", "table": "t", "column": "x", "classes": ["person_identifier", "credential"]}],
            self.cfg)
        self.assertEqual(gaps, [])
        self.assertEqual(entries[0]["strategy"], "null")

    def test_unknown_strategy_is_bad_config(self):
        self.cfg["strategies_by_column"]["customer.notes"] = "scramble"
        self.save_cfg()
        code, _ = run(self.base("plan"))
        self.assertEqual(code, 2)

    def test_date_shift_without_key_column_is_gap(self):
        self.cfg["date_shift"]["key_columns"] = {}
        self.save_cfg()
        code, text = run(self.base("plan"))
        self.assertEqual(code, 1)
        self.assertIn("date_shift needs a key_column", text)


class RunVerifyCsvTests(Base):
    def test_missing_key_fails_closed(self):
        os.environ.pop(KEY_ENV)
        code, text = run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev"])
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
        code, text = run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev"])
        self.assertEqual(code, 0, text)
        m = json.loads((self.d / "tgt" / "mask-clone-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["kind"], "redaction-manifest")
        self.assertEqual(m["flow"], {"source_env": "prod", "target_env": "dev"})
        self.assertEqual({o["table"] for o in m["outputs"]}, {"customer", "orders"})
        for o in m["outputs"]:
            self.assertEqual(o["sha256"], m["tables"][o["table"]]["sha256"])
            self.assertEqual(len(o["sha256"]), 64)

    def test_preview_writes_nothing(self):
        code, text = run(self.csv_args("run"))
        self.assertEqual(code, 0, text)
        self.assertIn("preview only", text)
        self.assertFalse((self.d / "tgt").exists())

    def test_run_apply_then_verify_passes(self):
        code, text = run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev", "--tenant-filter", "T-A"])
        self.assertEqual(code, 0, text)
        cust = read_csv(self.d / "tgt" / "customer.csv")
        orders = read_csv(self.d / "tgt" / "orders.csv")
        self.assertEqual({r["tenant_id"] for r in cust + orders}, {"T-A"})
        self.assertEqual(len(cust), 2)
        self.assertEqual(len(orders), 3)
        for r in cust:
            self.assertTrue(r["customer_id"].startswith("CUSTOMER_"))
            self.assertTrue(r["email"].endswith("@example.com"))
            self.assertNotIn(r["email"], {c["email"] for c in CUSTOMERS})
            self.assertEqual(len(r["zip_code"]), 3)
            self.assertEqual(r["segment"], "retail")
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

    def test_date_shift_is_consistent_per_entity(self):
        run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev"])
        orders = read_csv(self.d / "tgt" / "orders.csv")
        # O1 and O2 belong to C001: 8 days apart in the source, still 8 days apart after shifting
        import datetime as dt
        d1 = dt.date.fromisoformat(orders[0]["order_date"])
        d2 = dt.date.fromisoformat(orders[1]["order_date"])
        self.assertEqual((d2 - d1).days, 8)
        self.assertNotEqual(orders[0]["order_date"], "2026-03-01")

    def test_verify_catches_leaked_value(self):
        run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev"])
        path = self.d / "tgt" / "customer.csv"
        rows = read_csv(path)
        rows[0]["email"] = CUSTOMERS[0]["email"]
        write_csv(path, rows)
        code, text = run(self.csv_args("verify"))
        self.assertEqual(code, 1)
        self.assertIn("customer.email: target value equals source value", text)

    def test_verify_catches_broken_join(self):
        self.cfg["strategies_by_column"]["orders.customer_id"] = {"strategy": "hmac", "label": "OTHER"}
        self.save_cfg()
        run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev"])
        code, text = run(self.csv_args("verify"))
        self.assertEqual(code, 1)
        self.assertIn("join orders.customer_id -> customer.customer_id", text)

    def test_verify_catches_stray_tenant(self):
        self.cfg["tenant_column"] = "tenant_id"
        self.save_cfg()
        run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev"])           # no filter: both tenants copied
        code, text = run(self.csv_args("verify") + ["--tenant-filter", "T-A"])
        self.assertEqual(code, 1)
        self.assertIn("outside the filter", text)

    def test_table_without_tenant_column_refused(self):
        write_csv(self.src / "lookup.csv", [{"code": "X", "label": "fake"}])
        self.cfg["tables"] = ["customer", "orders", "lookup"]
        self.save_cfg()
        code, text = run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev", "--tenant-filter", "T-A"])
        self.assertEqual(code, 1)
        self.assertIn("REFUSED  lookup", text)
        self.cfg["reference_tables"] = ["lookup"]
        self.save_cfg()
        code, text = run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev", "--tenant-filter", "T-A"])
        self.assertEqual(code, 0, text)

    def test_existing_target_needs_replace(self):
        self.assertEqual(run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev"])[0], 0)
        self.assertEqual(run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev"])[0], 2)
        self.assertEqual(run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev", "--replace"])[0], 0)

    def test_run_refuses_plan_with_gaps(self):
        del self.cfg["strategies_by_class"]["financial"]
        self.save_cfg()
        code, text = run(self.csv_args("run") + ["--apply", "--source-env", "prod", "--target-env", "dev"])
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", text)


class SqliteTests(Base):
    def test_sqlite_run_and_verify(self):
        sdb, tdb = self.d / "src.sqlite", self.d / "tgt.sqlite"
        con = sqlite3.connect(sdb)
        for name, rows in (("customer", CUSTOMERS), ("orders", ORDERS)):
            cols = list(rows[0])
            con.execute(f"CREATE TABLE {name} ({', '.join(cols)})")
            con.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(cols))})",
                            [[r[c] for c in cols] for r in rows])
        con.commit()
        con.close()
        args = ["--source-db", str(sdb), "--target-db", str(tdb), "--tenant-filter", "T-B"]
        code, text = run(self.base("run") + args + ["--apply", "--source-env", "prod", "--target-env", "dev"])
        self.assertEqual(code, 0, text)
        con = sqlite3.connect(tdb)
        rows = con.execute("SELECT customer_id, tenant_id, email FROM customer").fetchall()
        con.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], "T-B")
        self.assertEqual(rows[0][0], tk.token(tk.load_key(KEY_ENV), "C003", "CUSTOMER"))
        self.assertTrue(Path(str(tdb) + ".manifest.json").exists())
        code, text = run(self.base("verify") + args)
        self.assertEqual(code, 0, text)

    def test_unsafe_identifier_refused(self):
        with self.assertRaises(mc.ConfigError):
            mc._q("customer; DROP TABLE x")


class VendorSqlTests(Base):
    def plan(self):
        entries, gaps = mc.build_plan(mc.read_classes(self.classes), self.cfg)
        self.assertEqual(gaps, [])
        return {"entries": entries, "gaps": [], "tenant_column": "tenant_id", "reference_tables": []}

    def test_postgres_physical_copy(self):
        sql = pg.generate(self.plan(), "prod", "dev", tenants=["T-A"])
        self.assertIn("CREATE EXTENSION IF NOT EXISTS pgcrypto;", sql)
        self.assertIn("CREATE TABLE dev.customer AS SELECT * FROM prod.customer WHERE tenant_id IN ('T-A');", sql)
        self.assertIn("current_setting('mask.key')", sql)
        self.assertIn("'CUSTOMER' || chr(31)", sql)
        self.assertIn("VACUUM FULL dev.customer;", sql)
        self.assertIn("customer_id = 'CUSTOMER_' || LEFT(encode(hmac(", sql)
        self.assertIn("'DATESHIFT' || chr(31) || (customer_id)::text", sql)
        self.assertNotIn(os.environ[KEY_ENV], sql)

    def test_snowflake_clone_and_policies(self):
        sql = sf.generate(self.plan(), "PROD_DB", "DEV_DB", unmask_role="data_owner", tenants=["T-A"])
        self.assertIn("CREATE DATABASE DEV_DB CLONE PROD_DB;", sql)
        self.assertIn("DATA_RETENTION_TIME_IN_DAYS = 0", sql)
        self.assertIn("DELETE FROM DEV_DB.PUBLIC.orders WHERE tenant_id NOT IN ('T-A');", sql)
        self.assertIn("CREATE OR REPLACE MASKING POLICY DEV_DB.PUBLIC.MP_CUSTOMER_EMAIL AS (val STRING)", sql)
        self.assertIn("IS_ROLE_IN_SESSION('data_owner')", sql)
        self.assertIn("SET MASKING POLICY DEV_DB.PUBLIC.MP_CUSTOMER_BIRTH_DATE USING (birth_date, customer_id);", sql)
        phys = sf.generate(self.plan(), "PROD_DB", "DEV_DB", physical=True)
        self.assertIn("UPDATE DEV_DB.PUBLIC.customer SET\n", phys)
        self.assertIn("  email = ", phys)
        self.assertNotIn("MASKING POLICY", phys)

    def test_databricks_clone_and_masks(self):
        sql = dbx.generate(self.plan(), "cat.prod", "cat.dev", unmask_group="data-owner")
        self.assertIn("CREATE TABLE cat.dev.customer SHALLOW CLONE cat.prod.customer;", sql)
        self.assertIn("ALTER TABLE cat.dev.customer ALTER COLUMN email SET MASK cat.dev.mask_customer_email;", sql)
        self.assertIn("SET MASK cat.dev.mask_customer_birth_date USING COLUMNS (customer_id);", sql)
        self.assertIn("secret('mask', 'salt')", sql)
        sub = dbx.generate(self.plan(), "cat.prod", "cat.dev", tenants=["T-A"])
        self.assertIn("CREATE TABLE cat.dev.customer AS SELECT * FROM cat.prod.customer WHERE tenant_id IN ('T-A');", sub)
        self.assertNotIn("SHALLOW CLONE", sub)

    def test_redshift_ddm(self):
        sql = rs.generate(self.plan(), "prod", "dev", unmask_role="data_owner", tenants=["T-A"])
        self.assertIn("CREATE TABLE dev.orders AS SELECT * FROM prod.orders WHERE tenant_id IN ('T-A');", sql)
        self.assertIn("CREATE MASKING POLICY mp_customer_email WITH (val VARCHAR(256))", sql)
        self.assertIn("ATTACH MASKING POLICY mp_customer_email ON dev.customer(email) TO PUBLIC;", sql)
        self.assertIn("ATTACH MASKING POLICY mp_customer_birth_date ON dev.customer(birth_date) USING (birth_date, customer_id) TO PUBLIC;", sql)
        self.assertIn("TO ROLE data_owner PRIORITY 100;", sql)
        phys = rs.generate(self.plan(), "prod", "dev", physical=True)
        self.assertIn("VACUUM DELETE ONLY dev.customer TO 100 PERCENT;", phys)

    def test_generators_refuse_gaps_and_bad_identifiers(self):
        p = self.d / "plan.json"
        p.write_text(json.dumps({"entries": [], "gaps": [{"table": "t"}]}), encoding="utf-8")
        with self.assertRaises(vs.GenError):
            vs.load_plan(str(p))
        with self.assertRaises(vs.GenError):
            pg.generate(self.plan(), "prod; drop", "dev")

    def test_cli_emits_sql(self):
        p = self.d / "plan.json"
        run(self.base("plan") + ["--out", str(p)])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pg.main(["--plan", str(p), "--source-schema", "prod", "--target-schema", "dev"])
        self.assertEqual(code, 0)
        self.assertIn("UPDATE dev.customer SET", out.getvalue())


if __name__ == "__main__":
    unittest.main()
