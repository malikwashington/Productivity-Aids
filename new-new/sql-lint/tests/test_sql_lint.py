"""Rule-by-rule tests for sql_lint.py: each rule fires on the bug and stays quiet on the safe form."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import sql_lint as sl  # noqa: E402


def rules(sql, packs=(), **cfg):
    c = sl.load_config(None, packs)
    c.update(cfg)
    findings, _ = sl.lint_text(sql, "x.sql", sl.Ctx(c))
    return [f["rule"] for f in findings]


class TokenizerTest(unittest.TestCase):
    def test_strings_comments_quoted(self):
        sql = "SELECT 'it''s -- not /* a */ comment', \"a;b\", `c` FROM t -- DELETE FROM x\n/* UPDATE y */;"
        kinds = [t.kind for t in sl.tokenize(sql)]
        self.assertEqual(kinds.count("comment"), 2)
        self.assertEqual([t.value for t in sl.tokenize(sql) if t.kind == "qident"], ["a;b", "c"])
        self.assertEqual(len(sl.split_statements(sl.tokenize(sql))), 1)
        self.assertEqual(rules(sql), [])

    def test_dollar_quote_and_lines(self):
        toks = sl.tokenize("SELECT $body$ DELETE FROM x; $body$;\nSELECT 1")
        self.assertEqual(toks[1].kind, "string")
        self.assertEqual(toks[-1].line, 2)
        self.assertEqual(rules("SELECT $$ DELETE FROM x $$"), [])

    def test_backslash_escapes_in_databricks_pack(self):
        sql = "SELECT 'it\\'s; DELETE FROM x' AS a FROM t WHERE 1=1"
        self.assertEqual(rules(sql, packs=["databricks"]), [])


class CoreRulesTest(unittest.TestCase):
    def test_delete_update(self):
        self.assertEqual(rules("DELETE FROM t"), ["delete-without-where"])
        self.assertEqual(rules("UPDATE t SET a = 1"), ["update-without-where"])
        self.assertEqual(rules("DELETE FROM t WHERE id = 1; UPDATE t SET a = 1 WHERE b = 2"), [])
        self.assertEqual(rules("WITH x AS (SELECT 1 FROM s WHERE 1=1) DELETE FROM t"), ["delete-without-where"])
        self.assertEqual(rules("MERGE INTO t USING s ON t.id = s.id WHEN MATCHED THEN DELETE"), [])

    def test_not_in(self):
        self.assertEqual(rules("SELECT a FROM t WHERE a NOT IN (SELECT b FROM u)"), ["not-in-subquery"])
        self.assertEqual(rules("SELECT a FROM t WHERE a NOT IN (1, 2)"), [])

    def test_joins(self):
        self.assertEqual(rules("SELECT a.x FROM a, b WHERE a.id = b.id"), ["comma-join"])
        self.assertEqual(rules("SELECT a.x FROM a, b"), ["implicit-cross-join"])
        self.assertEqual(rules("SELECT a.x FROM a JOIN b"), ["implicit-cross-join"])
        self.assertEqual(rules("SELECT a.x FROM a JOIN b ON a.id = b.id LEFT JOIN c USING (id)"), [])
        self.assertEqual(rules("SELECT a.x FROM a CROSS JOIN b"), [])
        self.assertEqual(rules("SELECT a.x FROM a, LATERAL flatten(a.v) f"), [])
        self.assertEqual(rules("SELECT a.x FROM a, unnest(a.v) u"), [])
        self.assertEqual(rules("SELECT extract(year FROM ts), substring(s FROM 1 FOR 2) FROM a"), [])
        self.assertEqual(rules("DELETE FROM t USING a, b WHERE t.id = a.id AND a.k = b.k"), [])

    def test_select_star_in_view(self):
        self.assertEqual(rules("CREATE OR REPLACE VIEW v AS SELECT * FROM t"), ["select-star-in-view"])
        self.assertEqual(rules("CREATE VIEW v AS SELECT t.* FROM t"), ["select-star-in-view"])
        self.assertEqual(rules("CREATE VIEW v AS SELECT count(*), a * 2 FROM t WHERE EXISTS (SELECT * FROM u)"), [])
        self.assertEqual(rules("SELECT * FROM t"), [])

    def test_between_timestamp(self):
        self.assertEqual(rules("SELECT 1 FROM t WHERE t.created_at BETWEEN '2026-01-01' AND '2026-02-01'"),
                         ["between-timestamp"])
        self.assertEqual(rules("SELECT 1 FROM t WHERE load_ts NOT BETWEEN 1 AND 2"), ["between-timestamp"])
        self.assertEqual(rules("SELECT 1 FROM t WHERE amount BETWEEN 1 AND 2"), [])
        self.assertEqual(rules("SELECT 1 FROM t WHERE amount BETWEEN 1 AND 2", timestamp_suffixes=["amount"]),
                         ["between-timestamp"])

    def test_hardcoded_env(self):
        self.assertEqual(rules("SELECT a FROM sales_prod.orders"), ["hardcoded-env"])
        self.assertEqual(rules("SELECT a FROM t WHERE p = 's3://bucket-dev/x'"), ["hardcoded-env"])
        self.assertEqual(rules("SELECT product, developer FROM production_line"), [])
        self.assertEqual(rules("SELECT a FROM x_sbx", env_markers=["sbx"]), ["hardcoded-env"])
        self.assertEqual(rules("-- runs in prod\nSELECT a FROM t"), [])

    def test_tenant_predicate(self):
        cfg = dict(governed_tables=["sales.orders"], tenant_column="tenant_id")
        self.assertEqual(rules("SELECT o.id FROM sales.orders o", **cfg), ["missing-tenant-predicate"])
        self.assertEqual(rules("SELECT o.id FROM db.sales.orders o JOIN x ON o.id = x.id", **cfg),
                         ["missing-tenant-predicate"])
        self.assertEqual(rules("SELECT o.id FROM sales.orders o WHERE o.tenant_id = :t", **cfg), [])
        self.assertEqual(rules("SELECT o.id FROM x JOIN sales.orders o ON o.tenant_id = x.tenant_id", **cfg), [])
        self.assertEqual(rules("UPDATE sales.orders SET a = 1 WHERE id = 2", **cfg), ["missing-tenant-predicate"])
        self.assertEqual(rules("SELECT tenant_id FROM sales.orders WHERE id = 1", **cfg), ["missing-tenant-predicate"])
        self.assertEqual(rules("SELECT id FROM other.orders", **cfg), [])

    def test_order_by(self):
        self.assertEqual(rules("SELECT a FROM (SELECT a FROM t ORDER BY a) s"), ["order-by-without-limit"])
        self.assertEqual(rules("CREATE VIEW v AS SELECT a FROM t ORDER BY a"), ["order-by-without-limit"])
        self.assertEqual(rules("SELECT a FROM (SELECT a FROM t ORDER BY a LIMIT 5) s ORDER BY a"), [])
        self.assertEqual(rules("SELECT row_number() OVER (PARTITION BY a ORDER BY b) FROM t ORDER BY 1"), [])

    def test_eq_null(self):
        self.assertEqual(rules("SELECT a FROM t WHERE a = NULL"), ["eq-null"])
        self.assertEqual(rules("SELECT a FROM t WHERE a <> NULL OR NULL = b"), ["eq-null", "eq-null"])
        self.assertEqual(rules("UPDATE t SET a = NULL, b = NULL WHERE c IS NULL"), [])
        self.assertEqual(rules("UPDATE t SET a = NULL WHERE c = NULL"), ["eq-null"])


class SuppressionTest(unittest.TestCase):
    def test_reason_required(self):
        sql = "DELETE FROM t; -- sql-lint: disable=delete-without-where\n"
        self.assertEqual(sorted(rules(sql)), ["bad-suppression", "delete-without-where"])

    def test_suppressed_with_reason_same_and_next_line(self):
        self.assertEqual(rules('DELETE FROM t; -- sql-lint: disable=delete-without-where reason="scratch table"'), [])
        self.assertEqual(rules('-- sql-lint: disable=delete-without-where,eq-null reason="reset"\nDELETE FROM t'), [])
        self.assertEqual(rules('-- sql-lint: disable=eq-null reason="x"\n\nDELETE FROM t'), ["delete-without-where"])

    def test_unknown_rule(self):
        self.assertEqual(rules('SELECT 1; -- sql-lint: disable=no-such-rule reason="x"'), ["bad-suppression"])

    def test_config_disable(self):
        self.assertEqual(rules("DELETE FROM t", disable=["delete-without-where"]), [])


class PackTest(unittest.TestCase):
    def test_redshift(self):
        sql = "BEGIN;\nDELETE FROM t WHERE 1=1;\nTRUNCATE t;\nCOMMIT;\nTRUNCATE u;"
        self.assertEqual(rules(sql), [])
        self.assertEqual(rules(sql, packs=["redshift"]), ["truncate-in-transaction"])
        self.assertEqual(rules("SELECT 1 FROM t WHERE a IS NOT DISTINCT FROM b", packs=["redshift"]), ["is-distinct-from"])
        self.assertEqual(rules('BEGIN;\nTRUNCATE t; -- sql-lint: disable=truncate-in-transaction reason="empty ok"\nEND;',
                               packs=["redshift"]), [])

    def test_snowflake(self):
        self.assertEqual(rules("BEGIN;\nCREATE TABLE x (a INT);\nCOMMIT;", packs=["snowflake"]), ["ddl-in-transaction"])
        self.assertEqual(rules("CREATE OR REPLACE TABLE x (a INT)", packs=["snowflake"]), ["create-or-replace-table"])
        self.assertEqual(rules("CREATE OR REPLACE VIEW v COPY GRANTS AS SELECT a FROM t", packs=["snowflake"]), [])
        self.assertEqual(rules("COPY INTO t FROM @s ON_ERROR = 'CONTINUE'", packs=["snowflake"]), ["copy-on-error-continue"])

    def test_databricks(self):
        # overwrite-without-column-list also fires on both overwrites (no column list); see test_databricks_merge_rules.
        self.assertEqual(rules("INSERT OVERWRITE t SELECT a FROM s", packs=["databricks"]),
                         ["insert-overwrite-all", "overwrite-without-column-list"])
        self.assertEqual(rules("INSERT OVERWRITE t PARTITION (d = '2026-01-01') SELECT a FROM s", packs=["databricks"]),
                         ["overwrite-without-column-list"])
        self.assertEqual(rules("VACUUM t RETAIN 0 HOURS", packs=["databricks"]), ["vacuum-short-retention"])
        self.assertEqual(rules("BEGIN", packs=["databricks"]), ["transaction-statement"])

    def test_postgres(self):
        self.assertEqual(rules("CREATE INDEX ix ON t (a)", packs=["postgres"]), ["create-index-blocking"])
        self.assertEqual(rules("CREATE UNIQUE INDEX CONCURRENTLY ix ON t (a)", packs=["postgres"]), [])
        self.assertEqual(rules("ALTER TABLE t ALTER COLUMN a TYPE BIGINT", packs=["postgres"]), ["alter-column-type"])

    def test_unknown_pack(self):
        with self.assertRaises(ValueError):
            sl.Ctx(sl.load_config(None, ["nope"]))


class CliTest(unittest.TestCase):
    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = sl.main(list(args))
        return rc, out.getvalue()

    def test_text_json_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "sub").mkdir()
            (d / "sub" / "bad.sql").write_text("SELECT 1;\nDELETE FROM t;\n", encoding="utf-8")
            (d / "ok.sql").write_text("SELECT a FROM t WHERE a IS NULL;\n", encoding="utf-8")
            rc, out = self.cli(str(d))
            self.assertEqual(rc, 1)
            self.assertRegex(out.strip(), r"bad\.sql:2 delete-without-where ")
            rc, out = self.cli(str(d), "--format", "json")
            data = json.loads(out)
            self.assertEqual((data["files"], len(data["findings"])), (2, 1))
            self.assertEqual(self.cli(str(d / "ok.sql"))[0], 0)
            self.assertEqual(self.cli(str(d / "missing.sql"))[0], 2)
            cfg = d / "c.json"
            cfg.write_text('{"bogus": 1}', encoding="utf-8")
            self.assertEqual(self.cli(str(d), "--config", str(cfg))[0], 2)

    def test_example_config_loads(self):
        rc, out = self.cli("--list-rules", "--config", str(ROOT / "sql-lint.example.json"))
        self.assertEqual(rc, 0)
        self.assertIn("truncate-in-transaction", out)


if __name__ == "__main__":
    unittest.main()
