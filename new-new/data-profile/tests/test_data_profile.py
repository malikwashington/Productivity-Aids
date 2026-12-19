"""Offline tests for data_profile.py (stdlib + sqlite3 only)."""
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import data_profile as dp  # noqa: E402


def run(args):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return dp.main(args)

CUSTOMERS = "customer_id,code,email,score,joined\n1,ABC-123,a@example.com,10,2026-01-01\n" \
            "2,ABD-456,b@example.com,20,2026-01-02\n3,XYZ-789,,30,2026-01-03\n4,ABC-124,d@example.com,40,\n"
ORDERS = "order_id,customer_id,amount\n100,1,9.50\n101,1,3.25\n102,2,7.00\n103,3,1.00\n104,4,2.00\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "customers.csv").write_text(CUSTOMERS, encoding="utf-8")
        (self.dir / "orders.csv").write_text(ORDERS, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_profile(self, *extra):
        out = self.dir / "p.json"
        rc = run(["profile", "--csv", str(self.dir / "customers.csv"), "--csv", str(self.dir / "orders.csv"),
                      "--out-json", str(out), "--out-md", str(self.dir / "p.md"), *extra])
        self.assertEqual(rc, 0)
        return json.loads(out.read_text(encoding="utf-8"))

    @staticmethod
    def col(doc, table, name):
        t = next(t for t in doc["tables"] if t["table"] == table)
        return next(c for c in t["columns"] if c["name"] == name)


class ProfileCsv(Base):
    def test_metrics(self):
        doc = self.run_profile()
        email = self.col(doc, "customers", "email")
        self.assertEqual(email["nulls"], 1)
        self.assertEqual(email["null_pct"], 25.0)
        code = self.col(doc, "customers", "code")
        self.assertEqual(code["patterns"][0], ["AAA-999", 4])
        self.assertEqual(code["min"], "ABC-123")
        score = self.col(doc, "customers", "score")
        self.assertEqual(score["inferred_type"], "int")
        self.assertEqual((score["min"], score["max"]), (10, 40))
        self.assertEqual(score["quantiles"]["p50"], 25)
        self.assertEqual(self.col(doc, "customers", "joined")["inferred_type"], "date")
        self.assertEqual(self.col(doc, "orders", "amount")["inferred_type"], "decimal")
        self.assertTrue((self.dir / "p.md").read_text(encoding="utf-8").startswith("# Data profile"))

    def test_keys_and_fks(self):
        doc = self.run_profile()
        cust = next(t for t in doc["tables"] if t["table"] == "customers")
        self.assertIn("customer_id", cust["candidate_keys"])
        fks = {(f["child_table"], f["child_column"], f["parent_table"], f["parent_column"])
               for f in doc["candidate_foreign_keys"]}
        self.assertIn(("orders", "customer_id", "customers", "customer_id"), fks)

    def test_sensitive_plain_list(self):
        s = self.dir / "sens.txt"
        s.write_text("# sensitive\ncustomers.email\n", encoding="utf-8")
        doc = self.run_profile("--sensitive", str(s))
        email = self.col(doc, "customers", "email")
        self.assertEqual(email["top_values"], "suppressed")
        self.assertEqual(email["min"], "suppressed")
        self.assertNotIn("a@example.com", (self.dir / "p.json").read_text(encoding="utf-8"))
        self.assertNotIn("a@example.com", (self.dir / "p.md").read_text(encoding="utf-8"))

    def test_sensitive_classify_csv(self):
        s = self.dir / "column_classes.csv"
        s.write_text("object,column,data_classes,severity\nsales.customers,email,contact,high\n"
                     "sales.customers,code,,\n", encoding="utf-8")
        doc = self.run_profile("--sensitive", str(s))
        self.assertTrue(self.col(doc, "customers", "email")["sensitive"])
        self.assertIsInstance(self.col(doc, "customers", "code")["top_values"], list)

    def test_sensitive_csv_column_has_no_quantiles_patterns_or_lengths(self):
        (self.dir / "pay.csv").write_text("id,salary\n1,81234\n2,95678\n3,102345\n", encoding="utf-8")
        s = self.dir / "sens.txt"
        s.write_text("pay.salary\n", encoding="utf-8")
        out = self.dir / "pay.json"
        md = self.dir / "pay.md"
        rc = run(["profile", "--csv", str(self.dir / "pay.csv"), "--sensitive", str(s),
                  "--out-json", str(out), "--out-md", str(md)])
        self.assertEqual(rc, 0)
        doc = json.loads(out.read_text(encoding="utf-8"))
        c = self.col(doc, "pay", "salary")
        self.assertEqual(c["quantiles"], "suppressed")
        self.assertEqual(c["patterns"], "suppressed")
        self.assertEqual(c["length"]["histogram"], "suppressed")
        self.assertEqual((c["length"]["min"], c["length"]["max"]), ("suppressed", "suppressed"))
        self.assertEqual((c["count"], c["nulls"], c["distinct"]), (3, 0, 3))
        salary_json = json.dumps(c)
        for value in ("81234", "95678", "102345", "99999"):
            self.assertNotIn(value, salary_json)
        self.assertNotIn("99999", md.read_text(encoding="utf-8"))
        for value in ("81234", "95678", "102345"):
            self.assertNotIn(value, md.read_text(encoding="utf-8"))
        # the non-sensitive column keeps its detail
        self.assertIsInstance(self.col(doc, "pay", "id")["quantiles"], dict)

    def test_diff_tolerates_suppressed_columns(self):
        (self.dir / "pay.csv").write_text("id,salary\n1,81234\n2,95678\n", encoding="utf-8")
        s = self.dir / "sens.txt"
        s.write_text("pay.salary\n", encoding="utf-8")
        a, b = self.dir / "a.json", self.dir / "b.json"
        for o in (a, b):
            run(["profile", "--csv", str(self.dir / "pay.csv"), "--sensitive", str(s),
                 "--out-json", str(o), "--out-md", str(self.dir / "x.md")])
        self.assertEqual(run(["diff", "--base", str(a), "--new", str(b), "--out-json", str(self.dir / "d.json"),
                              "--out-md", str(self.dir / "d.md")]), 0)

    def test_distinct_cap(self):
        cfg = self.dir / "cfg.json"
        cfg.write_text(json.dumps({"distinct_cap": 2}), encoding="utf-8")
        doc = self.run_profile("--config", str(cfg))
        cid = self.col(doc, "customers", "customer_id")
        self.assertFalse(cid["distinct_exact"])
        self.assertEqual(cid["distinct"], 2)
        cust = next(t for t in doc["tables"] if t["table"] == "customers")
        self.assertNotIn("customer_id", cust["candidate_keys"])

    def test_missing_file_is_exit_2(self):
        self.assertEqual(run(["profile", "--csv", str(self.dir / "nope.csv")]), 2)


class Diff(Base):
    def test_no_drift_and_drift(self):
        base = self.run_profile()
        (self.dir / "base.json").write_text(json.dumps(base), encoding="utf-8")
        rc = run(["diff", "--base", str(self.dir / "base.json"), "--new", str(self.dir / "base.json"),
                      "--out-json", str(self.dir / "d.json"), "--out-md", str(self.dir / "d.md")])
        self.assertEqual(rc, 0)
        (self.dir / "customers.csv").write_text(
            "customer_id,code,email,score\n1,ABC-123,,10\n1,AB-1,,999\n2,ABC-1,,5\n3,AB-12,,1\n", encoding="utf-8")
        self.run_profile()
        rc = run(["diff", "--base", str(self.dir / "base.json"), "--new", str(self.dir / "p.json"),
                      "--out-json", str(self.dir / "d.json"), "--out-md", str(self.dir / "d.md")])
        self.assertEqual(rc, 1)
        kinds = {(f["column"], f["kind"]) for f in json.loads((self.dir / "d.json").read_text())["findings"]}
        for expected in [("joined", "column_removed"), ("email", "null_pct"), ("customer_id", "key_lost"),
                         ("score", "range_expanded"), ("code", "new_patterns")]:
            self.assertIn(expected, kinds)


class Database(Base):
    def test_sqlite_profile(self):
        db = self.dir / "t.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE customer (id INTEGER, name TEXT, secret TEXT)")
        con.executemany("INSERT INTO customer VALUES (?,?,?)", [(1, "a", "s1"), (2, "b", "s2"), (3, None, "s3")])
        con.commit()
        con.close()
        s = self.dir / "sens.txt"
        s.write_text("secret\n", encoding="utf-8")
        out = self.dir / "db.json"
        rc = run(["profile", "--dbapi", "sqlite", "--database", str(db), "--table", "customer",
                      "--sensitive", str(s), "--out-json", str(out), "--out-md", str(self.dir / "db.md")])
        self.assertEqual(rc, 0)
        doc = json.loads(out.read_text())
        t = doc["tables"][0]
        self.assertEqual(t["row_count"], 3)
        cols = {c["name"]: c for c in t["columns"]}
        self.assertEqual(cols["id"]["inferred_type"], "int")
        self.assertEqual(cols["name"]["nulls"], 1)
        self.assertEqual(cols["secret"]["top_values"], "suppressed")
        self.assertNotIn("s1", out.read_text())
        self.assertIn("id", t["candidate_keys"])

    def test_sensitive_db_column_issues_no_quantile_sql(self):
        db = self.dir / "t.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE pay (id INTEGER, salary INTEGER)")
        con.executemany("INSERT INTO pay VALUES (?,?)", [(1, 81234), (2, 95678), (3, 102345)])
        con.commit()
        con.close()
        spec = dp.load_dialect("sqlite")
        sqls = dp.column_sql(spec, "pay", "salary", dp.DEFAULTS, True, None)
        self.assertEqual(set(sqls), {"profile"})
        for banned in ("MIN(", "MAX(", "LENGTH", "AVG("):
            self.assertNotIn(banned, sqls["profile"].upper())
        spec_pg = dp.load_dialect("postgres")
        self.assertNotIn("quantiles", dp.column_sql(spec_pg, "pay", "salary", dp.DEFAULTS, True, True))
        self.assertIn("quantiles", dp.column_sql(spec_pg, "pay", "id", dp.DEFAULTS, False, True))

        con = sqlite3.connect(db)
        seen = []
        con.set_trace_callback(seen.append)
        doc = dp.profile_db(con, spec, "pay", dp.DEFAULTS, dp.load_sensitive(None, ["pay.salary"]))
        salary_sql = [q for q in seen if "salary" in q]
        self.assertTrue(salary_sql)
        for q in salary_sql:
            for banned in ("MIN(", "MAX(", "LENGTH", "AVG(", "GROUP BY", "PERCENTILE"):
                self.assertNotIn(banned, q.upper())
        c = next(c for c in doc["columns"] if c["name"] == "salary")
        self.assertEqual(c["quantiles"], "suppressed")
        self.assertEqual(c["patterns"], "suppressed")
        self.assertEqual(c["length"]["histogram"], "suppressed")
        self.assertEqual((c["length"]["min"], c["length"]["max"]), ("suppressed", "suppressed"))
        self.assertEqual((c["count"], c["distinct"]), (3, 3))
        text = json.dumps(c)
        for value in ("81234", "95678", "102345"):
            self.assertNotIn(value, text)

    def test_bad_table_identifier(self):
        db = self.dir / "t.db"
        sqlite3.connect(db).close()
        self.assertEqual(run(["profile", "--dbapi", "sqlite", "--database", str(db),
                                  "--table", "x; DROP TABLE y"]), 2)


class Compile(Base):
    def test_every_dialect(self):
        cols = self.dir / "columns.csv"
        cols.write_text("table_schema,table_name,column_name,data_type\nsales,orders,order_id,integer\n"
                        "sales,orders,note,text\nother,orders,x,text\n", encoding="utf-8")
        for dialect in ["sqlite", "postgres", "snowflake", "databricks", "redshift", "sqlserver"]:
            out = self.dir / f"{dialect}.sql"
            rc = run(["compile", "--dialect", dialect, "--table", "sales.orders", "--columns-csv", str(cols),
                          "--out-sql", str(out)])
            self.assertEqual(rc, 0, dialect)
            sql = out.read_text(encoding="utf-8")
            for token in ("{col}", "{table}", "{len}", "{exprs}", "{p}", "{n}"):
                self.assertNotIn(token, sql, dialect)
            self.assertIn("order_id", sql)
            self.assertNotIn(" x", sql.replace("max", ""))
            if dialect != "sqlite":
                self.assertEqual(sql.count("quantile") + sql.upper().count("PERCENTILE") > 0, True, dialect)
        self.assertIn("[sales].[orders]", (self.dir / "sqlserver.sql").read_text())
        self.assertIn("`sales`.`orders`", (self.dir / "databricks.sql").read_text())

    def test_compile_omits_sensitive_value_sql(self):
        for dialect in ["sqlite", "postgres", "snowflake", "databricks", "redshift", "sqlserver"]:
            out = self.dir / f"s_{dialect}.sql"
            rc = run(["compile", "--dialect", dialect, "--table", "pay", "--columns", "salary,id",
                      "--sensitive", str(self._sens()), "--out-sql", str(out)])
            self.assertEqual(rc, 0, dialect)
            sql = out.read_text(encoding="utf-8")
            block = sql.split("-- column salary", 1)[1].split("-- column id", 1)[0]
            for banned in ("MIN(", "MAX(", "LENGTH", "LEN(", "AVG(", "PERCENTILE", "QUANTILE", "GROUP BY"):
                self.assertNotIn(banned, block.upper(), dialect)
            self.assertIn("COUNT(DISTINCT", block.upper(), dialect)
            self.assertIn("PERCENTILE" if dialect != "sqlite" else "COUNT(", sql.split("-- column id", 1)[1].upper())

    def _sens(self):
        s = self.dir / "sens_c.txt"
        s.write_text("pay.salary\n", encoding="utf-8")
        return s

    def test_unknown_dialect(self):
        self.assertEqual(run(["compile", "--dialect", "nosuch", "--table", "t", "--columns", "a"]), 2)


if __name__ == "__main__":
    unittest.main()
