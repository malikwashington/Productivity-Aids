"""Offline tests for access_policy_test.py: the sqlite RLS simulation catches every kind of leak,
reports are written without values, and the vendor adapters issue the right statements."""
from __future__ import annotations

import copy
import importlib.util
import io
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import access_policy_test as apt  # noqa: E402

EXAMPLE = json.loads((HERE / "access-policy-test.example.json").read_text(encoding="utf-8"))


def matrix(mutate=None):
    raw = copy.deepcopy(EXAMPLE)
    if mutate:
        mutate(raw)
    return apt.validate(raw)


def results_for(m):
    a = apt.SqliteAdapter(m)
    a.seed()
    try:
        return apt.run_all(a, m)
    finally:
        a.close()


def by_status(results, status):
    return [(t["id"], d) for t, s, d, _ in results if s == status]


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = apt.main(argv)
    return code, out.getvalue(), err.getvalue()


class CleanPolicy(unittest.TestCase):
    def test_example_passes(self):
        res = results_for(matrix())
        self.assertEqual(by_status(res, "fail") + by_status(res, "error"), [])
        kinds = {t["kind"] for t, _, _, _ in res}
        self.assertTrue({"rows_only_tenant", "row_count_equals_owner_view_for_tenant", "column_masked",
                         "denied", "min_group_size", "owner_sees_all_tenants"} <= kinds)

    def test_auto_covers_every_tenant_role(self):
        tests = apt.expand(matrix())
        for role, tenant in (("tenant_a_reader", "tenant_a"), ("tenant_b_reader", "tenant_b")):
            mine = {(t["object"], t["kind"], str(t["arg"])) for t in tests if t["role"] == role}
            self.assertIn(("orders_v", "rows_only_tenant", tenant), mine)
            self.assertIn(("orders_v", "row_count_equals_owner_view_for_tenant", tenant), mine)
            self.assertIn(("orders_v", "column_masked", "customer_email"), mine)
            self.assertIn(("orders_v", "column_masked", "card_number"), mine)
            self.assertIn(("orders", "denied", "True"), mine)        # direct base-table read
        ids = [t["id"] for t in tests]
        self.assertEqual(len(ids), len(set(ids)), "test ids must be unique")

    def test_auto_off_runs_only_explicit(self):
        m = matrix(lambda r: r.update(auto=False))
        self.assertEqual([t["id"] for t in apt.expand(m)], ["SPOOF-1", "COUNT-B"])


class LeakyPolicies(unittest.TestCase):
    """Each deliberately broken policy must be caught - and named as a leak."""

    def test_view_without_tenant_filter(self):
        def leak(r):
            r["sqlite"]["views"]["orders_v"] = r["sqlite"]["views"]["orders_v"].replace(
                " WHERE tenant_id = :tenant", "")
        fails = dict(by_status(results_for(matrix(leak)), "fail"))
        self.assertIn("auto:tenant_a_reader:orders_v:rows_only_tenant", fails)
        self.assertIn("LEAK: 4 of 10 visible rows belong to other tenants (tenant_b)",
                      fails["auto:tenant_a_reader:orders_v:rows_only_tenant"])
        self.assertIn("LEAK: role sees 10 rows; owner ground truth for tenant_a is 6",
                      fails["auto:tenant_a_reader:orders_v:row_count_equals_owner_view_for_tenant"])
        self.assertIn("SPOOF-1", fails)
        self.assertIn("COUNT-B", fails)

    def test_always_true_filter(self):
        def leak(r):
            r["sqlite"]["views"]["orders_v"] = r["sqlite"]["views"]["orders_v"].replace(
                "WHERE tenant_id = :tenant", "WHERE tenant_id = :tenant OR 1 = 1")
        fails = dict(by_status(results_for(matrix(leak)), "fail"))
        self.assertIn("auto:tenant_b_reader:orders_v:rows_only_tenant", fails)

    def test_over_filtered_view_hides_rows(self):
        def hide(r):
            r["sqlite"]["views"]["orders_v"] += " AND order_id % 2 = 0"
        fails = dict(by_status(results_for(matrix(hide)), "fail"))
        detail = fails["auto:tenant_a_reader:orders_v:row_count_equals_owner_view_for_tenant"]
        self.assertTrue(detail.startswith("role sees 3 rows"), detail)
        self.assertNotIn("LEAK", detail)            # under-exposure is a failure, not a leak

    def test_unmasked_column(self):
        def leak(r):
            r["sqlite"]["views"]["orders_v"] = r["sqlite"]["views"]["orders_v"].replace(
                "'****' || substr(customer_email, instr(customer_email, '@')) AS customer_email", "customer_email")
        fails = dict(by_status(results_for(matrix(leak)), "fail"))
        self.assertEqual(fails["auto:tenant_a_reader:orders_v:column_masked:customer_email"],
                         "LEAK: 6 of 6 values of customer_email equal a raw value")
        self.assertNotIn("auto:tenant_a_reader:orders_v:column_masked:card_number", fails)

    def test_mask_pattern_mismatch(self):
        def weak(r):
            r["sqlite"]["views"]["orders_v"] = r["sqlite"]["views"]["orders_v"].replace(
                "'****' || substr(card_number, -4)", "substr(card_number, 1, 6) || '**'")
        fails = dict(by_status(results_for(matrix(weak)), "fail"))
        self.assertIn("do not match the mask pattern",
                      fails["auto:tenant_a_reader:orders_v:column_masked:card_number"])

    def test_base_table_granted_directly(self):
        def leak(r):
            r["roles"]["tenant_a_reader"]["grants"].append("orders")
        fails = dict(by_status(results_for(matrix(leak)), "fail"))
        # no longer a `denied` check (it is granted) - so the raw table read shows the leak instead
        self.assertIn("auto:tenant_a_reader:orders:rows_only_tenant", fails)

    def test_denied_expectation_catches_grant(self):
        def leak(r):
            r["roles"]["tenant_a_reader"]["grants"].append("orders")
            r["auto"] = False
            r["tests"] = [{"id": "DENY-1", "role": "tenant_a_reader", "object": "orders",
                           "expect": {"denied": True}}]
        fails = dict(by_status(results_for(matrix(leak)), "fail"))
        self.assertEqual(fails["DENY-1"], "LEAK: read succeeded (10 rows visible); expected denied")

    def test_small_groups(self):
        def leak(r):
            r["sqlite"]["views"]["order_summary_v"] = (
                "SELECT tenant_id, region, COUNT(*) AS n FROM orders GROUP BY tenant_id, region")
        fails = dict(by_status(results_for(matrix(leak)), "fail"))
        self.assertIn("LEAK: 6 of 6 groups are smaller than 3",
                      fails["auto:analyst:order_summary_v:min_group_size"])

    def test_suppressed_cells_are_fine(self):
        def suppress(r):
            r["sqlite"]["views"]["order_summary_v"] = (
                "SELECT tenant_id, region, CASE WHEN COUNT(*) < 3 THEN '<3' ELSE COUNT(*) END AS n "
                "FROM orders GROUP BY tenant_id, region")
        res = results_for(matrix(suppress))
        self.assertEqual(by_status(res, "fail"), [])

    def test_owner_without_full_view_is_an_error(self):
        def blind(r):
            r["sqlite"]["seed"]["orders"]["rows_per_tenant"] = {"tenant_a": 3, "tenant_b": 0}
        errors = dict(by_status(results_for(matrix(blind)), "error"))
        self.assertIn("preflight:owner:orders", errors)

    def test_query_error_is_not_a_pass(self):
        def broken(r):
            r["objects"]["orders_v"]["masked"]["no_such_column"] = ".*"
        errors = dict(by_status(results_for(matrix(broken)), "error"))
        self.assertTrue(any("no_such_column" in k for k in errors))


class Validation(unittest.TestCase):
    def test_bad_matrices(self):
        cases = [
            lambda r: r.update(tenants=["tenant_a"]),
            lambda r: r["roles"].update({"x; drop": {"grants": []}}),
            lambda r: r["roles"]["analyst"].update(grants=["nope"]),
            lambda r: r["roles"]["analyst"].update(tenant="tenant_z"),
            lambda r: r["tests"].append({"id": "X", "role": "analyst", "object": "orders", "expect": {"maybe": 1}}),
            lambda r: r["tests"].append({"id": "X", "role": "analyst", "object": "orders",
                                         "expect": {"rows_only_tenant": "tenant_z"}}),
            lambda r: r["objects"]["orders_v"]["masked"].update({"c": "("}),
            lambda r: r["adapter"].update(type="oracle"),
            lambda r: r["objects"].update({"o; x": {"kind": "table"}}),
        ]
        for mutate in cases:
            raw = copy.deepcopy(EXAMPLE)
            mutate(raw)
            with self.assertRaises(apt.MatrixError):
                apt.validate(raw)


class Reports(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _matrix_file(self, mutate=None):
        raw = copy.deepcopy(EXAMPLE)
        if mutate:
            mutate(raw)
        p = self.dir / "matrix.json"
        p.write_text(json.dumps(raw), encoding="utf-8")
        return p

    def test_cli_clean_exit_0_and_reports(self):
        p = self._matrix_file()
        junit, ev = self.dir / "out" / "j.xml", self.dir / "out" / "e.md"
        code, out, _ = run_cli(["run", "--matrix", str(p), "--junit", str(junit), "--evidence", str(ev)])
        self.assertEqual(code, 0, out)
        root = ET.parse(junit).getroot()
        self.assertEqual(root.get("failures"), "0")
        self.assertEqual(root.get("errors"), "0")
        self.assertGreater(int(root.get("tests")), 10)
        text = ev.read_text(encoding="utf-8")
        import hashlib
        self.assertIn(hashlib.sha256(p.read_bytes()).hexdigest(), text)
        self.assertIn("# Access policy evidence: PASS", text)
        self.assertRegex(text, r"\| Generated \(UTC\) \| \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ \|")
        self.assertIn("[tenant_a_reader] SELECT tenant_id FROM orders_v", text)
        self.assertIn("| tenant_a_reader | orders | denied | **PASS** |", text)

    def test_cli_leak_exit_1_and_no_values_in_reports(self):
        def leak(r):
            r["sqlite"]["views"]["orders_v"] = ("SELECT order_id, tenant_id, customer_email, card_number, "
                                                "region, amount FROM orders")
        p = self._matrix_file(leak)
        junit, ev = self.dir / "j.xml", self.dir / "e.md"
        code, out, _ = run_cli(["run", "--matrix", str(p), "--junit", str(junit), "--evidence", str(ev)])
        self.assertEqual(code, 1)
        self.assertIn("FAIL  auto:tenant_a_reader:orders_v:rows_only_tenant", out)
        root = ET.parse(junit).getroot()
        self.assertGreater(int(root.get("failures")), 0)
        msgs = [f.get("message") for f in root.iter("failure")]
        self.assertTrue(any(m.startswith("LEAK") for m in msgs))
        for f in (junit, ev):
            body = f.read_text(encoding="utf-8")
            self.assertNotIn("@example.com", body, f"{f.name} must not contain values")
            self.assertNotIn("4111111111111111", body)
        self.assertIn("# Access policy evidence: FAIL", ev.read_text(encoding="utf-8"))

    def test_cli_bad_matrix_exit_2(self):
        p = self.dir / "m.json"
        p.write_text("{", encoding="utf-8")
        self.assertEqual(run_cli(["run", "--matrix", str(p)])[0], 2)

    def test_file_db_with_seed(self):
        p = self._matrix_file()
        db = self.dir / "t.sqlite"
        code, _, _ = run_cli(["run", "--matrix", str(p), "--db", str(db), "--seed",
                              "--junit", str(self.dir / "j.xml"), "--evidence", str(self.dir / "e.md")])
        self.assertEqual(code, 0)

    def test_seed_sql_and_list(self):
        p = self._matrix_file()
        code, out, _ = run_cli(["seed-sql", "--matrix", str(p)])
        self.assertEqual(code, 0)
        self.assertIn("CREATE TABLE orders (order_id INTEGER, tenant_id VARCHAR(256)", out)
        self.assertEqual(out.count("INSERT INTO orders"), 10)
        self.assertIn("@example.com", out)
        code, out, _ = run_cli(["list", "--matrix", str(p)])
        self.assertIn("auto:tenant_b_reader:orders:denied", out)

    def test_vendor_without_driver_exit_2(self):
        p = self._matrix_file(lambda r: r.update(adapter={"type": "postgres", "dsn_env": "APT_TEST_UNSET_DSN"}))
        code, _, err = run_cli(["run", "--matrix", str(p), "--junit", str(self.dir / "j.xml"),
                                "--evidence", str(self.dir / "e.md")])
        self.assertEqual(code, 2)
        self.assertTrue("APT_TEST_UNSET_DSN" in err or "driver" in err, err)


def load_vendor(name):
    path = HERE / name / "adapter.py"
    spec = importlib.util.spec_from_file_location(f"apt_{name}_adapter_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeError(Exception):
    def __init__(self, msg, sqlstate=None):
        super().__init__(msg)
        self.sqlstate = sqlstate


class FakeCursor:
    def __init__(self, conn):
        self.conn, self.description, self._rows = conn, None, []

    def execute(self, sql, params=()):
        self.conn.log.append((sql, tuple(params)))
        if sql.startswith("SET ROLE"):
            self.conn.role = sql.split('"')[1]
        if sql == "RESET ROLE":
            self.conn.role = None
        if "FROM orders" in sql and self.conn.role:
            raise FakeError("permission denied for table orders", "42501")
        self.description, self._rows = [("n",)], [(7,)]

    def fetchall(self):
        return self._rows

    def close(self):
        pass


class FakeConn:
    def __init__(self):
        self.log, self.role, self.rollbacks = [], None, 0

    def cursor(self):
        return FakeCursor(self)

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


class VendorAdapters(unittest.TestCase):
    def setUp(self):
        self.m = matrix(lambda r: r.update(adapter={"type": "postgres",
                                                    "identity_function": "app_security.set_tenant_from_identity"}))

    def test_postgres_statement_sequence(self):
        pg = load_vendor("postgres")
        conn = FakeConn()
        a = pg.PostgresAdapter(self.m, connect=lambda: conn)
        cols, rows = a.query("tenant_a_reader", "app.orders_v", "SELECT COUNT(*) FROM {obj}")
        self.assertEqual(rows, [(7,)])
        self.assertEqual([s for s, _ in conn.log], [
            "RESET ROLE", 'SET ROLE "tenant_a_reader"', "SELECT app_security.set_tenant_from_identity()",
            "SELECT COUNT(*) FROM app.orders_v"])
        self.assertEqual(conn.rollbacks, 1)

    def test_postgres_session_spoof_and_params(self):
        pg = load_vendor("postgres")
        conn = FakeConn()
        a = pg.PostgresAdapter(self.m, connect=lambda: conn)
        a.query("tenant_a_reader", "app.orders_v", "SELECT COUNT(*) FROM {obj} WHERE tenant_id = ?",
                ("tenant_a",), {"app.tenant_id": "tenant_b"})
        self.assertIn(("SELECT set_config(%s, %s, true)", ("app.tenant_id", "tenant_b")), conn.log)
        self.assertNotIn("SELECT app_security.set_tenant_from_identity()", [s for s, _ in conn.log])
        self.assertEqual(conn.log[-1], ("SELECT COUNT(*) FROM app.orders_v WHERE tenant_id = %s", ("tenant_a",)))

    def test_postgres_owner_does_not_set_role(self):
        pg = load_vendor("postgres")
        conn = FakeConn()
        pg.PostgresAdapter(self.m, connect=lambda: conn).query("owner", "orders", "SELECT COUNT(*) FROM {obj}")
        self.assertNotIn("SET ROLE", " ".join(s for s, _ in conn.log).replace("RESET ROLE", ""))

    def test_postgres_denied_mapping(self):
        pg = load_vendor("postgres")
        conn = FakeConn()
        a = pg.PostgresAdapter(self.m, connect=lambda: conn)
        with self.assertRaises(apt.Denied):
            a.query("tenant_a_reader", "orders", "SELECT COUNT(*) FROM orders")
        self.assertEqual(conn.rollbacks, 1)
        self.assertFalse(pg.is_denied(FakeError("relation does not exist", "42P01")))

    def test_postgres_rejects_bad_identity_function(self):
        pg = load_vendor("postgres")
        self.m["adapter"]["identity_function"] = "f(); DROP TABLE x"
        with self.assertRaises(apt.MatrixError):
            pg.PostgresAdapter(self.m, connect=FakeConn)

    def test_snowflake_disables_secondary_roles(self):
        sf = load_vendor("snowflake")
        conn = FakeConn()
        a = sf.SnowflakeAdapter(self.m, connect=lambda: conn)
        a.query("tenant_a_reader", "APP.ORDERS_SV", "SELECT COUNT(*) FROM {obj}")
        self.assertEqual([s for s, _ in conn.log][:2], ['USE ROLE "TENANT_A_READER"', "USE SECONDARY ROLES NONE"])
        err = FakeError("SQL compilation error: Object does not exist or not authorized.")
        err.errno = 2003
        self.assertTrue(sf.is_denied(err))

    def test_sqlserver_execute_as_and_revert_free_connection(self):
        ss = load_vendor("sqlserver")
        self.m["roles"]["tenant_a_reader"]["principal"] = "test_user_a"
        conns = []

        def connect():
            conns.append(FakeConn())
            return conns[-1]
        a = ss.SqlServerAdapter(self.m, connect=connect)
        a.query("tenant_a_reader", "app.orders_v", "SELECT COUNT(*) FROM {obj}")
        a.query("tenant_a_reader", "app.orders_v", "SELECT COUNT(*) FROM {obj}")
        self.assertEqual(len(conns), 2, "a fresh connection per check")
        self.assertEqual(conns[0].log[0][0], "EXECUTE AS USER = N'test_user_a'")
        with self.assertRaises(apt.MatrixError):
            a.query("tenant_b_reader", "app.orders_v", "SELECT 1 FROM {obj}")   # no principal
        self.assertTrue(ss.is_denied(Exception("[42000] The SELECT permission was denied on the object (229)")))

    def test_databricks_connection_per_role(self):
        db = load_vendor("databricks")
        made = []

        def connect(role):
            made.append(role)
            return FakeConn()
        a = db.DatabricksAdapter(self.m, connect=connect)
        a.query("owner", "app.orders", "SELECT COUNT(*) FROM {obj} WHERE tenant_id = ?", ("tenant_a",))
        a.query("tenant_a_reader", "app.orders_dv", "SELECT COUNT(*) FROM {obj}")
        a.query("tenant_a_reader", "app.orders_dv", "SELECT COUNT(*) FROM {obj}")
        self.assertEqual(made, ["owner", "tenant_a_reader"])
        with self.assertRaises(apt.MatrixError):
            a.query("tenant_a_reader", "x", "SELECT 1 FROM {obj}", (), {"k.v": "x"})
        self.assertTrue(db.is_denied(Exception("PERMISSION_DENIED: User does not have SELECT")))


if __name__ == "__main__":
    unittest.main()
