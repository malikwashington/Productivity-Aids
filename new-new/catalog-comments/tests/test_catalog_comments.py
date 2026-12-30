import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import catalog_comments as cc  # noqa: E402

EX = ROOT / "example"


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cc.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class Coverage(unittest.TestCase):
    def test_json_numbers(self):
        code, out, _ = run("coverage", "--columns", EX / "columns.csv", "--tables", EX / "tables.csv", "--format", "json")
        self.assertEqual(code, 0)
        rep = json.loads(out)
        t = rep["total"]
        # documented: order_id, amount, code, label ("TBD" is a placeholder)
        self.assertEqual((t["columns"], t["documented"], t["pct"]), (8, 4, 50.0))
        self.assertEqual(t["tables_with_comment"], 1)
        self.assertEqual(t["tables_fully_documented"], 1)
        self.assertIn("sales.orders.order_ts", rep["missing"])
        self.assertEqual(rep["schemas"]["ref"]["pct"], 100.0)

    def test_min_coverage_gate(self):
        code, _, err = run("coverage", "--columns", EX / "columns.csv", "--min-coverage", "80")
        self.assertEqual(code, 1)
        self.assertIn("FAIL", err)

    def test_projected_gate_passes_with_dictionary(self):
        code, out, _ = run("coverage", "--columns", EX / "columns.csv", "--dictionary", EX / "dictionary.csv",
                           "--min-coverage", "100", "--gate", "projected")
        self.assertEqual(code, 0, out)
        self.assertIn("PROJECTED", out)

    def test_harvest_columns_without_comment_column_is_error(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.csv"
            p.write_text("table_schema,table_name,column_name\ns,t,a\ns,t,b\n", encoding="utf-8")
            code, out, err = run("coverage", "--columns", p, "--format", "json")
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn(f"no comment column found in {p} (looked for: comment, column_comment, description, remarks, business_definition)", err)

    def test_empty_comment_column_is_zero_percent(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.csv"
            p.write_text("table_schema,table_name,column_name,comment\ns,t,a,\ns,t,b,\n", encoding="utf-8")
            code, out, _ = run("coverage", "--columns", p, "--format", "json")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["total"]["pct"], 0.0)

    def test_missing_file_exit_2(self):
        self.assertEqual(run("coverage", "--columns", "nope.csv")[0], 2)


class Escaping(unittest.TestCase):
    E = {"object": "sales.orders", "column": "note", "description": "It's a \\ path", "kb_id": ""}

    def test_postgres(self):
        self.assertEqual(cc.ddl(self.E, "postgres", False, "alter"),
                         "COMMENT ON COLUMN sales.orders.note IS 'It''s a \\ path';")

    def test_snowflake(self):
        self.assertEqual(cc.ddl(self.E, "snowflake", False, "alter"),
                         "ALTER TABLE sales.orders ALTER COLUMN note COMMENT 'It''s a \\\\ path';")

    def test_databricks_both_styles(self):
        self.assertEqual(cc.ddl(self.E, "databricks", False, "alter"),
                         "ALTER TABLE sales.orders ALTER COLUMN note COMMENT 'It\\'s a \\\\ path';")
        self.assertEqual(cc.ddl(self.E, "databricks", False, "comment-on"),
                         "COMMENT ON COLUMN sales.orders.note IS 'It\\'s a \\\\ path';")

    def test_identifier_quoting(self):
        self.assertEqual(cc.ident("Order Total", "postgres"), '"Order Total"')
        self.assertEqual(cc.ident('we"ird', "redshift"), '"we""ird"')
        self.assertEqual(cc.ident("ORDERS", "postgres"), '"ORDERS"')
        self.assertEqual(cc.ident("ORDERS", "snowflake"), "ORDERS")
        self.assertEqual(cc.ident("my col", "databricks"), "`my col`")

    def test_table_comment_forms(self):
        e = dict(self.E, column="")
        self.assertTrue(cc.ddl(e, "redshift", False, "alter").startswith("COMMENT ON TABLE sales.orders IS"))
        self.assertTrue(cc.ddl(e, "snowflake", False, "alter").startswith("ALTER TABLE sales.orders SET COMMENT ="))

    def test_postgres_literal_roundtrips_in_sqlite(self):
        # sqlite uses the same standard '' escaping, so the literal must read back exactly
        import sqlite3
        s = "He said \"hi\" and it's ok -- not a comment /* nor this */"
        con = sqlite3.connect(":memory:")
        try:
            got = con.execute("select " + cc.lit(s, "postgres")).fetchone()[0]
        finally:
            con.close()
        self.assertEqual(got, s)


class Generate(unittest.TestCase):
    def test_postgres_file_skips_unchanged(self):
        code, out, _ = run("generate", "--dictionary", EX / "dictionary.csv", "--dialect", "postgres",
                           "--columns", EX / "columns.csv", "--tables", EX / "tables.csv")
        self.assertEqual(code, 0)
        self.assertIn("BEGIN;", out)
        self.assertIn("COMMENT ON TABLE sales.customers IS 'One row per customer, the \"account holder\".';", out)
        self.assertIn("It''s the event time.", out)
        self.assertNotIn("sales.orders.order_id", out)  # already the catalog comment

    def test_generate_columns_without_comment_column_is_error(self):
        with tempfile.TemporaryDirectory() as d:
            c = Path(d) / "c.csv"
            c.write_text("table_schema,table_name,column_name\nsales,orders,order_id\n", encoding="utf-8")
            code, out, err = run("generate", "--dictionary", EX / "dictionary.csv", "--dialect", "postgres", "--columns", c)
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn(f"no comment column found in {c} (looked for: ", err)

    def test_generate_empty_comment_column_is_valid(self):
        with tempfile.TemporaryDirectory() as d:
            c = Path(d) / "c.csv"
            c.write_text("table_schema,table_name,column_name,comment\nsales,orders,order_id,\n", encoding="utf-8")
            code, out, _ = run("generate", "--dictionary", EX / "dictionary.csv", "--dialect", "postgres", "--columns", c)
            self.assertEqual(code, 0)
            self.assertIn("sales.orders.order_id", out)

    def test_strict_unknown_target(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "dict.csv"
            p.write_text("object,column,description\nsales.ghost,x,Does not exist.\n", encoding="utf-8")
            self.assertEqual(run("generate", "--dictionary", p, "--dialect", "postgres",
                                 "--columns", EX / "columns.csv")[0], 0)
            self.assertEqual(run("generate", "--dictionary", p, "--dialect", "postgres",
                                 "--columns", EX / "columns.csv", "--strict")[0], 1)

    def test_conflict_is_bad_input(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "dict.csv"
            p.write_text("object,column,description\ns.t,a,One.\ns.t,a,Two.\n", encoding="utf-8")
            self.assertEqual(run("generate", "--dictionary", p, "--dialect", "postgres")[0], 2)

    def test_bad_object_is_bad_input(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "dict.csv"
            p.write_text("object,column,description\nnoschema,a,One.\n", encoding="utf-8")
            self.assertEqual(run("generate", "--dictionary", p, "--dialect", "postgres")[0], 2)

    def test_kb_id_suffix(self):
        code, out, _ = run("generate", "--dictionary", EX / "dictionary.csv", "--dialect", "snowflake", "--include-kb-id")
        self.assertIn("[KB-000000000003]", out)
        self.assertNotIn("BEGIN;", out)

    def test_dbt_models_and_sources(self):
        code, out, _ = run("generate", "--dictionary", EX / "dictionary.csv", "--dialect", "dbt")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("version: 2\n"))
        self.assertIn('description: "One row per customer, the \\"account holder\\"."', out)
        self.assertIn('kb_id: "KB-000000000002"', out)
        code, out, _ = run("generate", "--dictionary", EX / "dictionary.csv", "--dialect", "dbt", "--dbt-kind", "sources")
        self.assertIn('  - name: "sales"', out)
        self.assertIn("    tables:", out)

    def test_dbt_yaml_is_json_compatible_scalars(self):
        # the double-quoted YAML scalar escaping is a subset of JSON string escaping
        s = 'a "b" \\ c\nd'
        self.assertEqual(json.loads(cc.yq(s)), s)

    def test_out_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.sql"
            code, _, _ = run("generate", "--dictionary", EX / "dictionary.csv", "--dialect", "databricks", "--out", p)
            self.assertEqual(code, 0)
            self.assertIn("ALTER TABLE sales.orders ALTER COLUMN order_ts COMMENT 'Time the order was placed (UTC). It\\'s the event time.';",
                          p.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
