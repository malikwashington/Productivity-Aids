"""Tests for sql_scope_guard.py. Offline and deterministic.

The rule tests need sqlglot; without it they are skipped with that reason. The config-parsing
tests are pure Python and always run.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kit")
HERE = Path(os.path.join(KIT, "sql-and-write-gates"))
sys.path.insert(0, str(HERE))

import sql_scope_guard as g  # noqa: E402

SCRIPT = HERE / "sql_scope_guard.py"
NO_SQLGLOT = g.sqlglot is None
SKIP_REASON = "sqlglot is not installed (pip install sqlglot); the rule checks cannot run without it"

GOV = {"sales.orders": "tenant_id", "sales.order_lines": "tenant_id", "crm.accounts": "org_id"}


def ok(sql, **kw):
    kw.setdefault("governed_tables", GOV)
    return g.check(sql, **kw)


class ConfigParsing(unittest.TestCase):
    """Pure Python: runs with or without sqlglot."""

    def test_dict_form_is_normalised(self):
        out = g.parse_governed({"Sales.Orders": "Tenant_ID", "accounts": "org_id"})
        self.assertEqual(out, {("sales", "orders"): "tenant_id", ("accounts",): "org_id"})

    def test_list_form(self):
        out = g.parse_governed([{"table": "c.s.t", "tenant_column": "tid"}])
        self.assertEqual(out, {("c", "s", "t"): "tid"})

    def test_bad_names_rejected(self):
        for bad in ({"a.b.c.d": "x"}, {"a;drop": "x"}, {"t": "bad col"}, {"": "x"}, ["t"], "t"):
            with self.assertRaises(g.ConfigError, msg=bad):
                g.parse_governed(bad)

    def test_conflicting_duplicate_rejected(self):
        with self.assertRaises(g.ConfigError):
            g.parse_governed([{"table": "t", "tenant_column": "a"}, {"table": "T", "tenant_column": "b"}])

    def test_load_config_defaults_and_validation(self):
        cfg = g.load_config({})
        self.assertEqual(cfg["tenant_value"], "bind_or_session")
        self.assertEqual(cfg["governed_tables"], {})
        self.assertIn("current_setting", cfg["session_functions"])
        for bad in ({"tenantValue": "literal"}, {"sessionFunctions": "x"}, {"allowSelectStar": "yes"},
                    {"governedTables": {}, "governed_tables": {}}, {"sqlFields": []},
                    {"tenantValue": "session", "sessionFunctions": []}, []):
            with self.assertRaises(g.ConfigError, msg=bad):
                g.load_config(bad)

    def test_example_config_loads(self):
        cfg = g.load_config({**json.loads((HERE / "sql-scope-guard.example.json").read_text("utf-8")),
                             "governedTables": {"s.t": "tenant_id"}})
        self.assertEqual(cfg["governed_tables"], {("s", "t"): "tenant_id"})

    def test_example_json_is_valid_json_with_placeholders(self):
        data = json.loads((HERE / "sql-scope-guard.example.json").read_text("utf-8"))
        self.assertIn("governedTables", data)

    def test_missing_config_file(self):
        with self.assertRaises(g.ConfigError):
            g.load_config(str(HERE / "does-not-exist.json"))

    def test_governed_suffix_matching(self):
        gov = g.parse_governed({"sales.orders": "tenant_id"})
        self.assertEqual(g.governed_column(gov, ("orders",)), "tenant_id")            # ambiguous -> governed
        self.assertEqual(g.governed_column(gov, ("cat", "sales", "orders")), "tenant_id")
        self.assertIsNone(g.governed_column(gov, ("hr", "orders")))
        self.assertIsNone(g.governed_column(gov, ("orders_archive",)))


@unittest.skipIf(NO_SQLGLOT, SKIP_REASON)
class OriginalRules(unittest.TestCase):
    """Rules 1-3 behave exactly as in the original guard."""

    def test_rule1_star(self):
        for sql in ("SELECT * FROM v WHERE id = 1", "SELECT t.* FROM v t WHERE id = 1"):
            with self.assertRaisesRegex(g.ScopeError, "SELECT \\*"):
                g.check(sql)
        self.assertEqual(g.check("SELECT COUNT(*) FROM v").shape, "summary")
        g.check("SELECT a FROM v WHERE EXISTS (SELECT * FROM w WHERE w.id = v.id)")
        with self.assertRaisesRegex(g.ScopeError, "COUNT"):
            g.check("SELECT COUNT(*) FROM v", allow_count_star=False)

    def test_rule2_row_list(self):
        with self.assertRaisesRegex(g.ScopeError, "narrowing"):
            g.check("SELECT a, b FROM v")
        g.check("SELECT a, b FROM v", require_narrowing_where=False)
        g.check("SELECT a, COUNT(b) FROM v GROUP BY a")

    def test_rule3_always_true(self):
        for sql in ("SELECT a FROM v WHERE 1=1", "SELECT a FROM v WHERE 'a'='a'", "SELECT a FROM v WHERE TRUE",
                    "SELECT a FROM v WHERE x = x", "SELECT a FROM v WHERE 1 > 0",
                    "SELECT a FROM v WHERE b = 2 OR 'a'='a'"):
            with self.assertRaisesRegex(g.ScopeError, "always true", msg=sql):
                g.check(sql)
        with self.assertRaisesRegex(g.ScopeError, "join condition"):
            g.check("SELECT a FROM v JOIN w ON 1=1 WHERE v.b = 2")

    def test_not_select_and_multi(self):
        with self.assertRaisesRegex(g.ScopeError, "Only SELECT"):
            g.check("DELETE FROM v WHERE id = 1")
        with self.assertRaisesRegex(g.ScopeError, "Exactly one"):
            g.check("SELECT a FROM v WHERE b = 1; SELECT a FROM v WHERE b = 2")

    def test_no_governed_tables_means_no_rule4(self):
        self.assertEqual(g.check("SELECT a FROM sales.orders WHERE b = 1").tenant_pins, ())


@unittest.skipIf(NO_SQLGLOT, SKIP_REASON)
class Rule4Passes(unittest.TestCase):

    def test_bind_shapes(self):
        cases = [("databricks", "SELECT a FROM sales.orders WHERE tenant_id = :tid"),
                 ("sqlite", "SELECT a FROM sales.orders WHERE tenant_id = ?"),
                 ("postgres", "SELECT a FROM sales.orders WHERE tenant_id = %(tid)s"),
                 ("postgres", "SELECT a FROM sales.orders WHERE tenant_id = %s"),
                 ("postgres", "SELECT a FROM sales.orders WHERE tenant_id = $1"),
                 ("tsql", "SELECT a FROM sales.orders WHERE tenant_id = @p")]
        for dialect, sql in cases:
            scope = ok(sql, dialect=dialect)
            self.assertEqual(scope.tenant_pins, ("sales.orders AS orders: = bind",), msg=sql)

    def test_value_on_left(self):
        ok("SELECT a FROM sales.orders WHERE :tid = tenant_id")

    def test_session_function(self):
        ok("SELECT a FROM sales.orders WHERE tenant_id = current_setting('app.tenant_id')::int",
           dialect="postgres")
        ok("SELECT a FROM sales.orders WHERE tenant_id = CAST(current_setting('app.tenant_id') AS INT)",
           dialect="postgres", tenant_value="session")

    def test_in_list_of_binds(self):
        scope = ok("SELECT a FROM sales.orders WHERE tenant_id IN (:a, :b) AND status = 'open'")
        self.assertIn("IN bind", scope.tenant_pins[0])

    def test_alias_and_qualified(self):
        ok("SELECT o.a FROM sales.orders AS o WHERE o.tenant_id = :t")
        ok("SELECT o.a FROM cat.sales.orders o WHERE o.tenant_id = :t")

    def test_join_with_both_pinned_and_propagation(self):
        ok("SELECT o.a, l.b FROM sales.orders o JOIN sales.order_lines l "
           "ON l.order_id = o.id AND l.tenant_id = o.tenant_id WHERE o.tenant_id = :t")
        ok("SELECT o.a, l.b FROM sales.orders o JOIN sales.order_lines l ON l.order_id = o.id "
           "WHERE o.tenant_id = :t AND l.tenant_id = :t")
        ok("SELECT o.a, l.b FROM sales.orders o, sales.order_lines l "
           "WHERE l.tenant_id = o.tenant_id AND o.tenant_id = :t AND l.order_id = o.id")

    def test_propagation_across_different_column_names(self):
        ok("SELECT o.a FROM sales.orders o JOIN crm.accounts c ON c.org_id = o.tenant_id "
           "WHERE o.tenant_id = :t")

    def test_left_join_on_pins_joined_table(self):
        ok("SELECT o.a FROM sales.orders o LEFT JOIN sales.order_lines l "
           "ON l.order_id = o.id AND l.tenant_id = :t WHERE o.tenant_id = :t")

    def test_cte_and_union_and_subquery(self):
        ok("WITH x AS (SELECT a, tenant_id FROM sales.orders WHERE tenant_id = :t) SELECT a FROM x WHERE a > 1")
        ok("SELECT a FROM sales.orders WHERE tenant_id = :t UNION ALL "
           "SELECT a FROM sales.order_lines WHERE tenant_id = :t")
        ok("SELECT s.a FROM (SELECT a FROM sales.orders WHERE tenant_id = :t) s WHERE s.a > 1")

    def test_correlated_subquery_inherits_outer_pin(self):
        ok("SELECT o.a FROM sales.orders o WHERE o.tenant_id = :t AND EXISTS "
           "(SELECT 1 FROM sales.order_lines l WHERE l.order_id = o.id AND l.tenant_id = o.tenant_id)")

    def test_summary_pinned(self):
        self.assertEqual(ok("SELECT COUNT(a) FROM sales.orders WHERE tenant_id = :t").shape, "summary")

    def test_unqualified_with_one_governed_among_many(self):
        ok("SELECT o.a FROM sales.orders o JOIN ref.status s ON s.code = o.status WHERE tenant_id = :t")

    def test_any_mode_allows_literal(self):
        ok("SELECT a FROM sales.orders WHERE tenant_id = 'tenant-a'", tenant_value="any")

    def test_misspelt_keyword_is_an_error_not_a_bypass(self):
        with self.assertRaises(TypeError):
            g.check("SELECT a FROM sales.orders WHERE b = 1", governed_table=GOV)

    def test_library_with_loaded_config(self):
        cfg = g.load_config({"governedTables": GOV})
        cfg.pop("sql_fields")
        self.assertTrue(g.check("SELECT a FROM sales.orders WHERE tenant_id = :t", **cfg).tenant_pins)

    def test_ungoverned_table_untouched(self):
        self.assertEqual(ok("SELECT a FROM ref.status WHERE code = 'x'").tenant_pins, ())


@unittest.skipIf(NO_SQLGLOT, SKIP_REASON)
class Rule4Fails(unittest.TestCase):

    def deny(self, sql, pattern="tenant-scoped", **kw):
        with self.assertRaisesRegex(g.ScopeError, pattern, msg=sql):
            ok(sql, **kw)

    def test_no_predicate(self):
        self.deny("SELECT a FROM sales.orders WHERE status = 'open'", "no = or IN")

    def test_summary_without_pin(self):
        self.deny("SELECT COUNT(a) FROM sales.orders")

    def test_or_branch_does_not_count(self):
        self.deny("SELECT a FROM sales.orders WHERE tenant_id = :t OR status = 'open'", "OR branch")
        self.deny("SELECT a FROM sales.orders WHERE (tenant_id = :t OR tenant_id = :u) AND b = 1", "OR branch")

    def test_self_comparison(self):
        self.deny("SELECT o.a FROM sales.orders o WHERE o.tenant_id = tenant_id AND o.b = 1")

    def test_literal_rejected_by_default(self):
        self.deny("SELECT a FROM sales.orders WHERE tenant_id = 'tenant-a'", "literal")
        self.deny("SELECT a FROM sales.orders WHERE tenant_id IN (:a, 'tenant-b')", "literal")
        self.deny("SELECT a FROM sales.orders WHERE tenant_id = 7", "literal", tenant_value="bind")

    def test_mode_specific(self):
        self.deny("SELECT a FROM sales.orders WHERE tenant_id = :t", "bind", tenant_value="session")
        self.deny("SELECT a FROM sales.orders WHERE tenant_id = current_setting('x')", "session",
                  tenant_value="bind", dialect="postgres")
        self.deny("SELECT a FROM sales.orders WHERE tenant_id = upper(:t)", "other")

    def test_subquery_in_list_rejected(self):
        self.deny("SELECT a FROM sales.orders WHERE tenant_id IN (SELECT t FROM ref.allowed WHERE u = :u)")

    def test_not_and_inequality(self):
        self.deny("SELECT a FROM sales.orders WHERE NOT tenant_id = :t")
        self.deny("SELECT a FROM sales.orders WHERE tenant_id <> :t")
        self.deny("SELECT a FROM sales.orders WHERE tenant_id >= :t")

    def test_join_second_table_unpinned(self):
        self.deny("SELECT o.a FROM sales.orders o JOIN sales.order_lines l ON l.order_id = o.id "
                  "WHERE o.tenant_id = :t", "order_lines")

    def test_left_join_on_does_not_pin_left_table(self):
        self.deny("SELECT o.a FROM sales.orders o LEFT JOIN ref.x x ON x.id = o.id AND o.tenant_id = :t "
                  "WHERE o.b = 1", "orders")

    def test_left_join_on_propagation_does_not_flow_back(self):
        self.deny("SELECT o.a FROM sales.orders o LEFT JOIN sales.order_lines l "
                  "ON l.tenant_id = o.tenant_id AND l.tenant_id = :t WHERE o.b = 1", "orders")

    def test_right_and_full_join_on_ignored(self):
        self.deny("SELECT o.a FROM ref.x x RIGHT JOIN sales.orders o ON o.id = x.id AND o.tenant_id = :t "
                  "WHERE x.b = 1")

    def test_one_union_branch_unpinned(self):
        self.deny("SELECT a FROM sales.orders WHERE tenant_id = :t UNION ALL "
                  "SELECT a FROM sales.order_lines WHERE b = 1", "order_lines")

    def test_cte_body_unpinned_outer_filter_does_not_help(self):
        self.deny("WITH x AS (SELECT a, tenant_id FROM sales.orders) SELECT a FROM x WHERE tenant_id = :t")

    def test_derived_table_outer_filter_does_not_help(self):
        self.deny("SELECT s.a FROM (SELECT a, tenant_id FROM sales.orders) s WHERE s.tenant_id = :t")

    def test_subquery_in_where_unpinned(self):
        self.deny("SELECT o.a FROM sales.orders o WHERE o.tenant_id = :t AND o.id IN "
                  "(SELECT l.order_id FROM sales.order_lines l WHERE l.qty > 1)", "order_lines")

    def test_unqualified_ambiguous_between_two_governed(self):
        self.deny("SELECT o.a FROM sales.orders o JOIN sales.order_lines l ON l.order_id = o.id "
                  "WHERE tenant_id = :t")

    def test_self_join_each_reference_needs_pin(self):
        self.deny("SELECT a.x FROM sales.orders a JOIN sales.orders b ON b.parent = a.id WHERE a.tenant_id = :t")
        ok("SELECT a.x FROM sales.orders a JOIN sales.orders b ON b.parent = a.id "
           "AND b.tenant_id = a.tenant_id WHERE a.tenant_id = :t")

    def test_wrong_column(self):
        self.deny("SELECT a FROM crm.accounts WHERE tenant_id = :t")

    def test_unqualified_reference_to_qualified_config(self):
        self.deny("SELECT a FROM orders WHERE b = 1")

    def test_rule4_applies_before_rule2(self):
        self.deny("SELECT a FROM sales.orders")


@unittest.skipIf(NO_SQLGLOT, SKIP_REASON)
class CommandLineAndHook(unittest.TestCase):

    def run_cli(self, *args, stdin=None, env=None):
        full_env = dict(os.environ)
        full_env.pop(g.CONFIG_ENV, None)
        full_env.update(env or {})
        return subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin, capture_output=True,
                              text=True, env=full_env, timeout=60)

    def test_cli_pass_fail_badconfig(self):
        r = self.run_cli("--sql", "SELECT a FROM sales.orders WHERE tenant_id = :t", "--governed",
                         "sales.orders=tenant_id")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("tenant pin", r.stdout)
        r = self.run_cli("--sql", "SELECT a FROM sales.orders WHERE b = :t", "--governed", "sales.orders=tenant_id")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL", r.stdout)
        r = self.run_cli("--sql", "SELECT a FROM v WHERE b = 1", "--governed", "no-equals-sign")
        self.assertEqual(r.returncode, 2)

    def test_cli_with_config_file(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "cfg.json"
            cfg.write_text(json.dumps({"governedTables": {"sales.orders": "tenant_id"}, "tenantValue": "any"}))
            r = self.run_cli("--sql", "SELECT a FROM sales.orders WHERE tenant_id = 'x'", "--config", str(cfg))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = self.run_cli("--sql", "SELECT a FROM sales.orders WHERE tenant_id = 'x'", "--config", str(cfg),
                             "--tenant-value", "bind")
            self.assertEqual(r.returncode, 1)

    def hook(self, cfg, payload):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cfg.json"
            if cfg is not None:
                path.write_text(json.dumps(cfg) if not isinstance(cfg, str) else cfg)
            return self.run_cli(stdin=payload, env={g.CONFIG_ENV: str(path)})

    def test_hook_deny_output(self):
        cfg = {"governedTables": {"sales.orders": "tenant_id"}}
        r = self.hook(cfg, json.dumps({"tool_input": {"sql": "SELECT a FROM sales.orders WHERE b = 1"}}))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertEqual(out["hookEventName"], "PreToolUse")
        self.assertTrue(out["permissionDecisionReason"].startswith("[sql-scope-guard]"))
        self.assertIn("tenant-scoped", out["permissionDecisionReason"])

    def test_hook_allow_is_silent(self):
        cfg = {"governedTables": {"sales.orders": "tenant_id"}}
        r = self.hook(cfg, json.dumps({"tool_input": {"query": "SELECT a FROM sales.orders WHERE tenant_id = :t"}}))
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""), r.stderr)

    def test_hook_fails_closed(self):
        good = json.dumps({"tool_input": {"sql": "SELECT a FROM v WHERE b = 1"}})
        self.assertEqual(self.hook(None, good).returncode, 2)                          # missing config
        self.assertEqual(self.hook("{not json", good).returncode, 2)                   # unreadable config
        self.assertEqual(self.hook({"tenantValue": "nope"}, good).returncode, 2)       # invalid config
        self.assertEqual(self.hook({}, "not json").returncode, 2)                      # bad payload
        self.assertEqual(self.hook({}, json.dumps({"tool_input": {"x": "y"}})).returncode, 2)   # no SQL


class OldConfigShape(unittest.TestCase):
    """Runs with or without sqlglot: the old names are refused before sqlglot is needed."""

    def run_hook(self, script, env_extra):
        env = {k: v for k, v in os.environ.items() if k not in (g.CONFIG_ENV, g.OLD_CONFIG_ENV)}
        env.update(env_extra)
        return subprocess.run([sys.executable, str(script)], input='{"tool_input": {"sql": "SELECT 1"}}',
                              capture_output=True, text=True, env=env, timeout=60)

    def test_old_env_name_is_refused_naming_the_new_one(self):
        r = self.run_hook(SCRIPT, {g.OLD_CONFIG_ENV: "x.json"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("SQL_SCOPE_GUARD_CONFIG", r.stderr)

    def test_old_config_file_name_is_refused_naming_the_new_one(self):
        with tempfile.TemporaryDirectory() as d:
            script = Path(d) / "sql_scope_guard.py"
            script.write_text(SCRIPT.read_text("utf-8"), "utf-8")
            (Path(d) / "sql-scope-guard-tenant.json").write_text("{}")
            r = self.run_hook(script, {})
        self.assertEqual(r.returncode, 2)
        self.assertIn("sql-scope-guard.json", r.stderr)


if __name__ == "__main__":
    unittest.main()
