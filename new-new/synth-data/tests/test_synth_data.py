import contextlib
import copy
import csv
import hashlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import synth_data as sd  # noqa: E402

EXAMPLE = ROOT / "synth-data.example.json"


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = sd.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


def tree_hash(folder: Path) -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


def spec():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class Determinism(unittest.TestCase):
    def test_csv_byte_identical_across_runs(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a", Path(d) / "b"
            self.assertEqual(run("generate", "--spec", EXAMPLE, "--format", "csv", "--out", a)[0], 0)
            self.assertEqual(run("generate", "--spec", EXAMPLE, "--format", "csv", "--out", b)[0], 0)
            self.assertEqual(tree_hash(a), tree_hash(b))
            self.assertEqual(len(tree_hash(a)), 3)

    def test_sql_byte_identical_and_seed_changes_output(self):
        with tempfile.TemporaryDirectory() as d:
            p1, p2, p3 = (Path(d) / n for n in ("1.sql", "2.sql", "3.sql"))
            run("generate", "--spec", EXAMPLE, "--format", "sql", "--out", p1, "--ddl")
            run("generate", "--spec", EXAMPLE, "--format", "sql", "--out", p2, "--ddl")
            run("generate", "--spec", EXAMPLE, "--format", "sql", "--out", p3, "--ddl", "--seed", "7")
            self.assertEqual(p1.read_bytes(), p2.read_bytes())
            self.assertNotEqual(p1.read_bytes(), p3.read_bytes())

    def test_adding_a_column_does_not_shift_others(self):
        s1, s2 = spec(), spec()
        s2["tables"][1]["columns"].append({"name": "extra", "type": "int", "generator": "int_range"})
        d1, d2 = sd.generate(s1), sd.generate(s2)
        h1, r1 = d1["customer"]
        h2, r2 = d2["customer"]
        i1, i2 = h1.index("email"), h2.index("email")
        self.assertEqual([r[i1] for r in r1], [r[i2] for r in r2])

    def test_sqlite_content_identical(self):
        with tempfile.TemporaryDirectory() as d:
            dbs = [Path(d) / "a.db", Path(d) / "b.db"]
            for p in dbs:
                self.assertEqual(run("generate", "--spec", EXAMPLE, "--format", "sqlite", "--out", p)[0], 0)
            dumps = []
            for p in dbs:
                con = sqlite3.connect(str(p))
                dumps.append("\n".join(con.iterdump()))
                con.close()
            self.assertEqual(dumps[0], dumps[1])
            # same sqlite library and page layout -> the files are byte-identical too
            self.assertEqual(dbs[0].read_bytes(), dbs[1].read_bytes())


class Integrity(unittest.TestCase):
    def setUp(self):
        self.data = sd.generate(spec())

    def rows(self, t):
        h, rows = self.data[t]
        return [dict(zip(h, r)) for r in rows]

    def test_row_counts_with_tenants(self):
        self.assertEqual(len(self.rows("status_code")), 3)    # shared, not tenant-scoped
        self.assertEqual(len(self.rows("customer")), 10)      # 5 per tenant x 2
        self.assertEqual(len(self.rows("orders")), 24)

    def test_fk_consistent_and_tenant_isolated(self):
        cust = {r["customer_id"]: r["tenant_key"] for r in self.rows("customer")}
        codes = {r["code"] for r in self.rows("status_code")}
        for o in self.rows("orders"):
            self.assertIn(o["customer_id"], cust)
            self.assertEqual(cust[o["customer_id"]], o["tenant_key"], "FK crossed a tenant")
            self.assertIn(o["status"], codes)

    def test_unique_and_sequence(self):
        c = self.rows("customer")
        self.assertEqual([r["customer_id"] for r in c], list(range(1000, 1010)))
        for col in ("email", "account_code"):
            vals = [r[col] for r in c]
            self.assertEqual(len(vals), len(set(vals)))

    def test_fake_value_shapes(self):
        import re
        for r in self.rows("customer"):
            self.assertTrue(r["email"].endswith("@example.com"))
            self.assertRegex(r["account_code"], r"^ACC-[A-Z]{3}-\d{4}$")
            if r["phone"] is not None:
                self.assertRegex(r["phone"], r"^555-555-01\d\d$")
            self.assertRegex(r["customer_uuid"], r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
            first, last = r["full_name"].split(" ")
            self.assertIn(first, sd.FIRST)
            self.assertIn(last, sd.LAST)
            self.assertTrue("2026-01-01" <= r["created_on"] <= "2026-06-30")
            self.assertIsInstance(r["is_active"], bool)
            self.assertTrue(re.match(r"^tenant_00[12]$", r["tenant_key"]))

    def test_null_rate_and_weights_roughly_hold(self):
        s = spec()
        s.pop("tenants")
        s["tables"][2]["rows"] = 2000
        s["tables"][1]["rows"] = 2000
        d = sd.generate(s)
        h, rows = d["orders"]
        notes = [r[h.index("note")] for r in rows]
        self.assertTrue(0.4 < notes.count(None) / len(notes) < 0.6)
        prods = [r[h.index("product")] for r in rows]
        self.assertGreater(prods.count("widget"), prods.count("doohickey"))   # zipf skew
        h, rows = d["customer"]
        seg = [r[h.index("segment")] for r in rows]
        self.assertGreater(seg.count("small"), seg.count("large") * 3)


class SqlOutput(unittest.TestCase):
    def test_sqlite_dialect_sql_executes(self):
        s = spec()
        text = sd.render_sql(sd.generate(s), s, "sqlite", ddl=True)
        con = sqlite3.connect(":memory:")
        try:
            con.executescript(text)
            self.assertEqual(con.execute('select count(*) from "orders"').fetchone()[0], 24)
        finally:
            con.close()

    def test_quoting(self):
        self.assertEqual(sd.qi("a`b", "databricks"), "`a``b`")
        self.assertEqual(sd.qi('a"b', "postgres"), '"a""b"')
        self.assertEqual(sd.qi("a]b", "sqlserver"), "[a]]b]")
        self.assertEqual(sd.sql_lit("it's", "postgres"), "'it''s'")
        self.assertEqual(sd.sql_lit("a\\b", "snowflake"), "'a\\\\b'")
        self.assertEqual(sd.sql_lit(True, "sqlite"), "1")
        self.assertEqual(sd.sql_lit(None, "ansi"), "NULL")


class BadSpecs(unittest.TestCase):
    def check(self, mutate, needle):
        s = spec()
        mutate(s)
        with self.assertRaises(sd.SpecError) as cm:
            sd.generate(s)
        self.assertIn(needle, str(cm.exception))

    def test_unknown_generator(self):
        self.check(lambda s: s["tables"][0]["columns"][1].update(generator="nope"), "unknown generator")

    def test_unknown_fk(self):
        self.check(lambda s: s["tables"][2]["columns"][1].update(fk="ghost.id"), "not in spec")

    def test_cycle(self):
        def m(s):
            s["tables"][1]["columns"].append({"name": "last_order", "type": "int", "fk": "orders.order_id"})
        self.check(m, "FK cycle")

    def test_unique_exhausted(self):
        self.check(lambda s: s["tables"][0].update(rows=4), "unique")

    def test_real_email_domain_refused(self):
        self.check(lambda s: s["tables"][1]["columns"][3].update(domain="mail.invalid"), "reserved example domain")

    def test_cli_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.json"
            p.write_text('{"tables": []}', encoding="utf-8")
            self.assertEqual(run("validate", "--spec", p)[0], 2)
            self.assertEqual(run("validate", "--spec", EXAMPLE)[0], 0)


class Derive(unittest.TestCase):
    def test_from_columns_and_profile(self):
        with tempfile.TemporaryDirectory() as d:
            cols = Path(d) / "columns.csv"
            cols.write_text(
                "table_schema,table_name,column_name,ordinal_position,data_type,character_maximum_length,numeric_precision,numeric_scale,is_nullable\n"
                "sales,orders,order_id,1,integer,,32,0,NO\n"
                "sales,orders,status,2,character varying,10,,,YES\n"
                "sales,orders,amount,3,numeric,,12,2,YES\n"
                "sales,orders,ordered_at,4,timestamp without time zone,,,,NO\n"
                "sales,orders,contact_email,5,varchar,200,,,YES\n", encoding="utf-8")
            prof = Path(d) / "profile.json"
            prof.write_text(json.dumps({"tables": {"sales.orders": {"columns": {
                "status": {"null_rate": 0.0, "top_values": [{"value": "OPEN", "count": 9}, {"value": "CLOSED", "count": 1}]},
                "amount": {"null_pct": 10, "min": 1, "max": 2}}}}}), encoding="utf-8")
            out = Path(d) / "spec.json"
            code, _, err = run("derive", "--columns", cols, "--profile", prof, "--rows", "20", "--tenants", "2", "--out", out)
            self.assertEqual(code, 0, err)
            s = json.loads(out.read_text(encoding="utf-8"))
            c = {x["name"]: x for x in s["tables"][0]["columns"]}
            self.assertEqual(c["order_id"]["generator"], "sequence")
            self.assertEqual(c["status"]["generator"], "choice")
            self.assertEqual(c["status"]["values"], ["OPEN", "CLOSED"])
            self.assertEqual(c["amount"]["null_rate"], 0.1)
            self.assertEqual((c["amount"]["min"], c["amount"]["max"]), (1, 2))
            self.assertEqual(c["contact_email"]["generator"], "email")
            self.assertEqual(c["ordered_at"]["type"], "timestamp")
            data = sd.generate(s)
            h, rows = data["sales_orders"]
            self.assertEqual(len(rows), 40)
            self.assertTrue(all(1 <= r[h.index("amount")] <= 2 for r in rows if r[h.index("amount")] is not None))

    def test_from_data_profile_output_only(self):
        """The shape data_profile.py writes: a table list, [value, count] pairs, null_pct in percent,
        "suppressed" for sensitive columns."""
        prof = {"tables": [{"table": "orders", "row_count": 4, "columns": [
            {"name": "id", "position": 1, "inferred_type": "int", "count": 4, "nulls": 0, "null_pct": 0.0,
             "distinct": 4, "min": 1, "max": 4, "top_values": [["1", 1], ["2", 1], ["3", 1], ["4", 1]],
             "top_values_exact": True},
            {"name": "status", "position": 2, "inferred_type": "str", "count": 4, "nulls": 0, "null_pct": 0.0,
             "distinct": 2, "min": "closed", "max": "open", "top_values": [["open", 3], ["closed", 1]],
             "top_values_exact": True},
            {"name": "amount", "position": 3, "inferred_type": "decimal", "count": 4, "nulls": 1, "null_pct": 0.5,
             "distinct": 3, "min": 7.25, "max": 20, "top_values": [["10.5", 1], ["20", 1], ["7.25", 1]],
             "top_values_exact": True},
            {"name": "note", "position": 4, "inferred_type": "str", "count": 4, "nulls": 0, "null_pct": 0.0,
             "distinct": 2, "sensitive": True, "min": "suppressed", "max": "suppressed",
             "top_values": "suppressed", "top_values_exact": True}]}]}
        with tempfile.TemporaryDirectory() as d:
            p, out = Path(d) / "profile.json", Path(d) / "spec.json"
            p.write_text(json.dumps(prof), encoding="utf-8")
            code, _, err = run("derive", "--profile", p, "--out", out)
            self.assertEqual(code, 0, err)
            text = out.read_text(encoding="utf-8")
            self.assertNotIn("suppressed", text)
            c = {x["name"]: x for x in json.loads(text)["tables"][0]["columns"]}
            self.assertEqual(c["id"]["generator"], "sequence")
            self.assertEqual((c["status"]["values"], c["status"]["weights"]), (["open", "closed"], [3, 1]))
            self.assertEqual(c["amount"]["null_rate"], 0.005)      # null_pct 0.5 is half a percent
            self.assertEqual(c["amount"]["generator"], "float_range")
            self.assertEqual(c["note"]["generator"], "lorem")
            self.assertEqual(run("validate", "--spec", out)[0], 0)

    def test_derive_needs_an_input(self):
        with tempfile.TemporaryDirectory() as d:
            code, _, err = run("derive", "--out", Path(d) / "spec.json")
            self.assertEqual(code, 2, err)


class Pattern(unittest.TestCase):
    def test_regex_lite(self):
        from random import Random
        p = sd.parse_pattern(r"[A-C]{2}-\d{1,3}x?\.[=]")
        for i in range(50):
            v = sd.gen_pattern(p, Random(i))
            self.assertRegex(v, r"^[A-C]{2}-\d{1,3}x?\.=$")


if __name__ == "__main__":
    unittest.main()
