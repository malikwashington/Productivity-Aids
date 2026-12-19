"""Offline tests for tenant_isolation.py: spec validation, every vendor generator, and audit."""
from __future__ import annotations

import copy
import csv
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import tenant_isolation as ti  # noqa: E402

EXAMPLE = json.loads((HERE / "tenant-isolation.example.json").read_text(encoding="utf-8"))


def spec(**overrides):
    raw = copy.deepcopy(EXAMPLE)
    raw.update(overrides)
    return ti.normalize(raw)


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ti.main(argv)
    return code, out.getvalue(), err.getvalue()


def table_block(sql: str, name: str) -> str:
    """The postgres section for one table, from its header comment to the next one."""
    start = sql.index(f"-- {name}  (tenant key:")
    nxt = sql.find("\n-- app.", start + 10)
    end = sql.find("-- Verify after applying", start)
    return sql[start:(nxt if 0 < nxt < end else end)]


class SpecValidation(unittest.TestCase):
    def test_example_is_valid(self):
        s = spec()
        self.assertEqual(s["tenants"], ["tenant_a", "tenant_b"])
        self.assertEqual([t["name"] for t in s["tables"]], ["app.orders", "app.invoices"])
        self.assertEqual(s["unmask_roles"], ["app_data_owner"])

    def test_rejects_injection_in_identifiers(self):
        bad = [
            {"tenants": ["tenant_a'; DROP TABLE x; --"]},
            {"tenants": ["Tenant-A"]},
            {"tables": [{"name": "app.orders; DROP", "tenant_key": "tenant_id"}]},
            {"tables": [{"name": "app.orders", "tenant_key": "tenant id"}]},
            {"session_key": "app.tenant_id') OR true --"},
            {"app": "1app"},
        ]
        for override in bad:
            with self.subTest(override=override), self.assertRaises(ti.SpecError):
                spec(**override)

    def test_rejects_bad_models(self):
        cases = [
            {"tenants": []},
            {"tenants": ["tenant_a", "tenant_a"]},
            {"tables": []},
            {"tenant_key_type": "varchar"},
            {"tables": [{"name": "app.t", "tenant_key": "tenant_id", "columns": ["id", "tenant_id"],
                         "masks": [{"column": "tenant_id", "mask": "redact"}]}]},
            {"tables": [{"name": "app.t", "tenant_key": "tenant_id",
                         "masks": [{"column": "email", "mask": "redact"}]}]},
            {"tables": [{"name": "app.t", "tenant_key": "tenant_id", "columns": ["id"]}]},
            {"tables": [{"name": "app.t", "tenant_key": "tenant_id", "columns": ["id", "tenant_id", "e"],
                         "masks": [{"column": "e", "mask": "scramble"}]}]},
            {"break_glass": {"max_minutes": 0}},
        ]
        for override in cases:
            with self.subTest(override=override), self.assertRaises(ti.SpecError):
                spec(**override)

    def test_cli_bad_spec_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.json"
            p.write_text(json.dumps({"tenants": ["x;y"], "tables": []}), encoding="utf-8")
            code, _, err = run(["generate", "--spec", str(p)])
            self.assertEqual(code, 2)
            self.assertIn("tenant id", err)
            p.write_text("{not json", encoding="utf-8")
            self.assertEqual(run(["generate", "--spec", str(p)])[0], 2)


class PostgresGenerator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = spec()
        cls.sql = ti.generate(cls.spec, "postgres")

    def test_deterministic(self):
        self.assertEqual(self.sql, ti.generate(spec(), "postgres"))

    def test_every_table_enabled_and_forced(self):
        for t in ("app.orders", "app.invoices"):
            block = table_block(self.sql, t)
            self.assertIn(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;", block)
            self.assertIn(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY;", block)
            self.assertLess(block.index("ENABLE ROW LEVEL SECURITY"), block.index("FORCE ROW LEVEL SECURITY"))
        self.assertEqual(self.sql.count("ENABLE ROW LEVEL SECURITY;"), 2)
        self.assertEqual(self.sql.count("FORCE ROW LEVEL SECURITY;"), 2)

    def test_force_is_explained(self):
        self.assertRegex(self.sql, r"FORCE matters: without it the table OWNER[^\n]*\n--[^\n]*bypasses every policy")

    def test_policy_has_using_and_with_check_on_session_setting(self):
        for t in ("app.orders", "app.invoices"):
            block = table_block(self.sql, t)
            m = re.search(rf"CREATE POLICY tenant_isolation ON {re.escape(t)}\n"
                          r"  AS PERMISSIVE FOR ALL TO PUBLIC\n"
                          r"  USING \((?P<using>.*?)\)\n  WITH CHECK \((?P<check>.*?)\);", block, re.S)
            self.assertIsNotNone(m, block)
            self.assertEqual(m["using"], m["check"], "USING and WITH CHECK must enforce the same rule")
            self.assertIn("tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::text", m["using"])
            self.assertIn("app_security.tenant_permitted(tenant_id)", m["using"])
            self.assertIn(f"DROP POLICY IF EXISTS tenant_isolation ON {t};", block)

    def test_key_type_and_custom_key_flow_through(self):
        s = spec(tenant_key_type="uuid", tables=[
            {"name": "core.accounts", "tenant_key": "org_id", "columns": ["id", "org_id"]}])
        sql = ti.generate(s, "postgres")
        self.assertIn("org_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid", sql)
        self.assertIn("tenant_permitted(p_tenant uuid)", sql)
        self.assertIn("tenant_id uuid NOT NULL", sql)
        self.assertIn("ALTER TABLE core.accounts FORCE ROW LEVEL SECURITY;", sql)

    def test_session_key_is_configurable(self):
        sql = ti.generate(spec(session_key="ctx.org"), "postgres")
        self.assertIn("current_setting('ctx.org', true)", sql)
        self.assertNotIn("app.tenant_id", sql)

    def test_roles_per_tenant_and_never_bypass(self):
        for tenant in ("tenant_a", "tenant_b"):
            for kind in ("reader", "writer"):
                self.assertIn(f"CREATE ROLE app_{tenant}_{kind} NOLOGIN NOBYPASSRLS;", self.sql)
                self.assertIn(f"VALUES ('{tenant}', 'app_{tenant}_{kind}')", self.sql)
        self.assertIn("CREATE ROLE app_break_glass NOLOGIN NOBYPASSRLS;", self.sql)
        code = "\n".join(l for l in self.sql.splitlines() if not l.lstrip().startswith("--"))
        self.assertNotRegex(code, r"(?<!NO)BYPASSRLS")
        self.assertNotIn("SUPERUSER", code.upper())

    def test_session_context_comes_from_identity(self):
        fn = self.sql[self.sql.index("CREATE OR REPLACE FUNCTION app_security.set_tenant_from_identity()"):]
        fn = fn[:fn.index("END $fn$;")]
        self.assertIn("SECURITY INVOKER", fn)
        self.assertIn("pg_has_role(current_user, r.role_name, 'MEMBER')", fn)
        self.assertIn("INTO STRICT", fn)
        self.assertIn("set_config('app.tenant_id', v_tenant::text, true)", fn)
        self.assertIn("too_many_rows", fn)
        self.assertIn("NEVER passes a tenant id taken from a request", self.sql)
        # the session function takes no argument: there is no tenant parameter to supply
        self.assertNotRegex(self.sql, r"set_tenant_from_identity\(\s*\w")

    def test_backstop_checks_role_membership(self):
        fn = self.sql[self.sql.index("FUNCTION app_security.tenant_permitted("):]
        fn = fn[:fn.index("$fn$;")]
        self.assertIn("SECURITY INVOKER", fn)
        self.assertIn("r.tenant_id = p_tenant", fn)
        self.assertIn("pg_has_role(current_user, r.role_name, 'MEMBER')", fn)

    def test_break_glass_is_audited_and_read_only(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS app_security.break_glass_log", self.sql)
        self.assertIn("REVOKE ALL ON app_security.break_glass_log FROM PUBLIC;", self.sql)
        self.assertIn("INSERT INTO app_security.break_glass_log (opened_by, reason, expires_at)", self.sql)
        self.assertIn("length(coalesce(trim(p_reason), '')) < 15", self.sql)
        self.assertIn("p_minutes > 60", self.sql)
        for t in ("app.orders", "app.invoices"):
            self.assertIn(f"CREATE POLICY break_glass_read ON {t}\n  AS PERMISSIVE FOR SELECT TO app_break_glass\n"
                          f"  USING (app_security.break_glass_active());", self.sql)
        self.assertNotRegex(self.sql, r"break_glass\w*\s+ON [\w.]+\s+AS PERMISSIVE FOR (ALL|INSERT|UPDATE|DELETE)")
        self.assertIn("SET search_path = pg_catalog, app_security", self.sql)

    def test_masked_table_grants_and_view(self):
        block = table_block(self.sql, "app.orders")
        self.assertIn("REVOKE ALL ON app.orders FROM PUBLIC;", block)
        # readers never get the raw table
        self.assertNotRegex(block, r"GRANT SELECT ON app\.orders TO [^;]*reader")
        self.assertIn("GRANT SELECT (order_id, tenant_id, amount, created_at) ON app.orders TO "
                      "app_tenant_a_writer, app_tenant_b_writer;", block)
        self.assertIn("CREATE OR REPLACE VIEW app.orders_v WITH (security_barrier = true) AS", block)
        self.assertIn("CASE WHEN pg_has_role(current_user, 'app_data_owner', 'MEMBER') THEN customer_email::text "
                      "ELSE regexp_replace(customer_email::text, '^[^@]+', '****') END AS customer_email", block)
        self.assertIn("'****' || right(card_number::text, 4) AS card_number", block)   # no unmask roles
        self.assertIn("ALTER VIEW app.orders_v OWNER TO app_view_owner;", block)
        self.assertIn("GRANT SELECT ON app.orders_v TO app_tenant_a_reader, app_tenant_b_reader", block)

    def test_unmasked_table_grants(self):
        block = table_block(self.sql, "app.invoices")
        self.assertIn("GRANT SELECT ON app.invoices TO app_tenant_a_reader, app_tenant_b_reader, app_break_glass;", block)
        self.assertIn("GRANT SELECT, INSERT, UPDATE, DELETE ON app.invoices TO app_tenant_a_writer, "
                      "app_tenant_b_writer;", block)
        self.assertNotIn("CREATE OR REPLACE VIEW", block)

    def test_no_view_owner_without_masks(self):
        s = spec(tables=[{"name": "app.invoices", "tenant_key": "tenant_id"}])
        self.assertNotIn("app_view_owner", ti.generate(s, "postgres"))

    def test_cli_writes_file(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "pg.sql"
            code, _, _ = run(["generate", "--spec", str(HERE / "tenant-isolation.example.json"),
                              "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertIn("FORCE ROW LEVEL SECURITY", out.read_text(encoding="utf-8"))


class OtherVendors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = spec()

    def test_all_vendors_to_directory(self):
        with tempfile.TemporaryDirectory() as d:
            code, _, _ = run(["generate", "--spec", str(HERE / "tenant-isolation.example.json"),
                              "--vendor", "all", "--out", d])
            self.assertEqual(code, 0)
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()),
                             sorted(f"{v}.sql" for v in ti.VENDORS))

    def test_snowflake(self):
        sql = ti.generate(self.spec, "snowflake")
        self.assertIn("CREATE OR REPLACE ROW ACCESS POLICY APP_SECURITY.TENANT_ROW_ACCESS", sql)
        self.assertIn("IS_ROLE_IN_SESSION(M.ROLE_NAME)", sql)
        for t in ("APP.ORDERS", "APP.INVOICES"):
            self.assertIn(f"ALTER TABLE {t} ADD ROW ACCESS POLICY APP_SECURITY.TENANT_ROW_ACCESS ON (TENANT_ID);", sql)
            self.assertIn(f"CREATE OR REPLACE SECURE VIEW {t}_SV", sql)
        self.assertIn("SET MASKING POLICY APP_SECURITY.MASK_ORDERS_CUSTOMER_EMAIL", sql)
        self.assertIn("IS_ROLE_IN_SESSION('APP_DATA_OWNER') THEN val", sql)
        self.assertIn("ACCOUNT_USAGE.QUERY_HISTORY", sql)

    def test_databricks(self):
        sql = ti.generate(self.spec, "databricks")
        self.assertIn("CREATE OR REPLACE FUNCTION app_security.tenant_row_filter(tenant_val STRING)", sql)
        self.assertIn("(tenant_val = 'tenant_a' AND (is_account_group_member('app_tenant_a_reader')", sql)
        self.assertIn("ALTER TABLE app.orders SET ROW FILTER app_security.tenant_row_filter ON (tenant_id);", sql)
        self.assertIn("ALTER TABLE app.orders ALTER COLUMN customer_email SET MASK app_security.mask_orders_customer_email;", sql)
        self.assertIn("CREATE OR REPLACE VIEW app.orders_dv AS", sql)
        self.assertIn("system.access.audit", sql)

    def test_redshift(self):
        sql = ti.generate(self.spec, "redshift")
        self.assertIn("CREATE RLS POLICY app_rls_tenant_a_tenant_id\nWITH (tenant_id VARCHAR(256))\n"
                      "USING (tenant_id = 'tenant_a');", sql)
        for t in ("app.orders", "app.invoices"):
            self.assertIn(f"ALTER TABLE {t} ROW LEVEL SECURITY ON;", sql)
            self.assertIn(f"ATTACH RLS POLICY app_rls_tenant_b_tenant_id ON {t} TO ROLE app_tenant_b_reader;", sql)
        self.assertIn("GRANT IGNORE RLS TO ROLE app_break_glass;", sql)
        self.assertIn("ATTACH MASKING POLICY app_mask_orders_customer_email ON app.orders(customer_email) TO PUBLIC;", sql)
        self.assertIn("TO ROLE app_data_owner PRIORITY 100;", sql)
        self.assertLess(sql.index("CREATE MASKING POLICY app_unmasked"), sql.index("ATTACH MASKING POLICY app_unmasked"))

    def test_sqlserver(self):
        sql = ti.generate(self.spec, "sqlserver")
        self.assertIn("CREATE SECURITY POLICY [app_security].[tenant_isolation]", sql)
        for t in ("[app].[orders]", "[app].[invoices]"):
            self.assertIn(f"ADD FILTER PREDICATE [app_security].[fn_tenant_filter](tenant_id) ON {t}", sql)
            for when in ("AFTER INSERT", "AFTER UPDATE", "BEFORE UPDATE", "BEFORE DELETE"):
                self.assertIn(f"ADD BLOCK PREDICATE [app_security].[fn_tenant_block](tenant_id) ON {t} {when}", sql)
        self.assertIn("RETURNS TABLE WITH SCHEMABINDING", sql)
        self.assertIn("@read_only = 1", sql)
        block_fn = sql[sql.index("[fn_tenant_block](@tenant_id"):]
        block_fn = block_fn[:block_fn.index("GO")]
        self.assertNotIn("break_glass", block_fn)           # break-glass never writes across tenants
        self.assertIn("ADD MASKED WITH (FUNCTION = 'email()')", sql)
        self.assertIn("CREATE DATABASE AUDIT SPECIFICATION", sql)


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


class Audit(unittest.TestCase):
    COLS = [
        ("cat.app.orders", "order_id"), ("cat.app.orders", "tenant_id"),
        ("cat.app.invoices", "invoice_id"),                      # spec says tenant table; column missing
        ("cat.app.payments", "payment_id"), ("cat.app.payments", "tenant_id"),   # scoped by column
        ("cat.app.currency_rates", "code"),                       # exempt
        ("cat.app.notes", "note_id"),                             # shared, not exempt
    ]

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.dir = Path(self.d.name)
        self.cols = self.dir / "columns.csv"
        write_csv(self.cols, ["table", "column", "definition"], [(t, c, "") for t, c in self.COLS])
        self.spec_path = HERE / "tenant-isolation.example.json"

    def tearDown(self):
        self.d.cleanup()

    def test_findings(self):
        with open(self.cols, encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        pol = [{"table": "app.orders", "policy": "tenant_isolation", "rls_enabled": "true", "rls_forced": "false"}]
        f = ti.audit(rows, pol, spec(), strict=True)
        got = {(t, k) for t, k, _ in f}
        self.assertIn(("cat.app.invoices", "missing_tenant_column"), got)
        self.assertIn(("cat.app.invoices", "missing_policy"), got)
        self.assertIn(("cat.app.payments", "missing_policy"), got)
        self.assertIn(("cat.app.orders", "rls_not_forced"), got)
        self.assertIn(("cat.app.notes", "unscoped_table"), got)
        self.assertNotIn(("cat.app.currency_rates", "unscoped_table"), got)
        self.assertNotIn(("cat.app.orders", "missing_policy"), got)

    def test_table_not_found(self):
        f = ti.audit([{"table": "x.y", "column": "tenant_id"}], None, spec())
        self.assertIn(("app.orders", "table_not_found"), {(t, k) for t, k, _ in f})

    def test_clean_exits_0_and_findings_exit_1(self):
        cols = self.dir / "clean.csv"
        write_csv(cols, ["object", "column"], [("app.orders", "tenant_id"), ("app.invoices", "tenant_id")])
        pols = self.dir / "policies.csv"
        write_csv(pols, ["table", "policy", "rls_enabled", "rls_forced"],
                  [("app.orders", "tenant_isolation", "t", "t"), ("app.invoices", "tenant_isolation", "t", "t")])
        out = self.dir / "audit.csv"
        code, stdout, _ = run(["audit", "--columns", str(cols), "--policies", str(pols),
                               "--spec", str(self.spec_path), "--out", str(out)])
        self.assertEqual(code, 0, stdout)
        code, stdout, _ = run(["audit", "--columns", str(self.cols), "--policies", str(pols),
                               "--spec", str(self.spec_path), "--strict", "--out", str(out)])
        self.assertEqual(code, 1)
        self.assertIn("missing_tenant_column", out.read_text(encoding="utf-8"))

    def test_without_policies_says_so(self):
        out = self.dir / "audit.csv"
        code, stdout, _ = run(["audit", "--columns", str(self.cols), "--out", str(out)])
        self.assertIn("NOT checked", stdout)
        self.assertEqual(code, 0)     # no spec, no strict: payments has its column; nothing to flag

    def test_bad_columns_csv_exits_2(self):
        bad = self.dir / "bad.csv"
        write_csv(bad, ["name"], [("x",)])
        self.assertEqual(run(["audit", "--columns", str(bad), "--out", str(self.dir / "o.csv")])[0], 2)


if __name__ == "__main__":
    unittest.main()
