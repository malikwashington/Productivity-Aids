import csv
import datetime as dt
import io
import json
import shlex
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "dbt"))
sys.path.insert(0, str(ROOT / "aws"))
import dq_assert as dq  # noqa: E402
import export_dbt  # noqa: E402
import export_dqdl  # noqa: E402


def quiet(fn, *args):
    buf = io.StringIO()
    with redirect_stdout(buf), redirect_stderr(buf):
        code = fn(list(args))
    return code, buf.getvalue()


def make_db(path: Path, fresh=True):
    conn = sqlite3.connect(str(path))
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    loaded = (now - dt.timedelta(hours=1 if fresh else 100)).strftime("%Y-%m-%d %H:%M:%S")
    conn.executescript("""
        CREATE TABLE customer (customer_id INTEGER, email TEXT);
        CREATE TABLE orders (order_id INTEGER, customer_id INTEGER, status TEXT, amount REAL,
                             ordered_at TEXT, shipped_at TEXT, loaded_at TEXT);
        CREATE TABLE order_lines (order_id INTEGER, line_no INTEGER);
        INSERT INTO customer VALUES (1, 'a@example.com'), (2, 'not-an-email');
        INSERT INTO order_lines VALUES (10, 1), (10, 2), (11, 1);
    """)
    conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?)", [
        (10, 1, "open", 5.0, "2026-01-01", "2026-01-02", loaded),
        (11, 2, "shipped", 7.5, "2026-01-01", "2026-01-03", loaded),
    ])
    conn.commit()
    return conn


class ReadOnlyCheckTests(unittest.TestCase):
    def test_accepts_select_and_with(self):
        dq.builtin_readonly("SELECT 1")
        dq.builtin_readonly("WITH x AS (SELECT 1 AS a) SELECT a FROM x;")
        dq.builtin_readonly("SELECT 'drop table x; delete' AS s")      # keywords inside a literal

    def test_rejects_writes(self):
        for sql in ("DELETE FROM t", "SELECT 1; DROP TABLE t", "SELECT * INTO t2 FROM t",
                    "WITH x AS (SELECT 1) INSERT INTO t SELECT * FROM x", "UPDATE t SET a = 1"):
            with self.assertRaises(ValueError, msg=sql):
                dq.readonly_check(sql)

    def test_fallback_without_guardrail(self):
        saved = dict(dq._GUARD)
        dq._GUARD.update(loaded=True, mod=None)
        try:
            self.assertEqual(dq.readonly_check("SELECT 1"), "builtin")
            with self.assertRaises(ValueError):
                dq.readonly_check("SELECT 1; DELETE FROM t")
        finally:
            dq._GUARD.clear(); dq._GUARD.update(saved)

    def test_custom_sql_write_is_refused_at_compile(self):
        suite = {"checks": [{"name": "bad", "type": "custom_sql", "sql": "DELETE FROM orders"}]}
        for c in suite["checks"]:
            c.setdefault("severity", "error"); c.setdefault("sample", 5)
        with self.assertRaises(SystemExit):
            dq.compile_suite(suite, dq.load_dialect("sqlite"))

    def test_identifier_injection_refused(self):
        with self.assertRaises(SystemExit):
            dq.Compiler(dq.SQLITE).ident("orders; drop")


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.suite = ROOT / "dq-assert.example.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_suite(self, fresh=True):
        db = self.tmp / "t.db"
        make_db(db, fresh).close()
        code, out = quiet(dq.main, "run", "--suite", str(self.suite), "--sqlite", str(db), "--out", str(self.tmp / "r"))
        res = json.loads((self.tmp / "r" / "results.json").read_text(encoding="utf-8"))
        return code, {r["name"]: r for r in res["results"]}, out

    def test_all_checks_execute(self):
        code, res, out = self.run_suite()
        self.assertEqual({r["status"] for r in res.values()} - {"pass", "fail"}, set(), out)
        self.assertEqual(res["customer_email_format"]["status"], "fail")        # warn only
        self.assertEqual(res["customer_email_format"]["failing_count"], 1)
        self.assertEqual(res["order_lines_key_unique"]["status"], "pass")
        self.assertEqual(code, 0, out)                                          # only a warn failed

    def test_stale_data_fails_error_severity(self):
        code, res, _ = self.run_suite(fresh=False)
        self.assertEqual(res["orders_fresh"]["status"], "fail")
        self.assertEqual(code, 1)
        junit = (self.tmp / "r" / "junit.xml").read_text(encoding="utf-8")
        self.assertIn('failures="2"', junit)
        self.assertIn("orders_fresh", (self.tmp / "r" / "results.md").read_text(encoding="utf-8"))

    def test_samples_capped(self):
        db = self.tmp / "t.db"
        conn = make_db(db)
        conn.executemany("INSERT INTO customer VALUES (?, ?)", [(i, "bad") for i in range(3, 30)])
        conn.commit(); conn.close()
        quiet(dq.main, "run", "--suite", str(self.suite), "--sqlite", str(db), "--out", str(self.tmp / "r"),
              "--raw-samples")
        res = {r["name"]: r for r in json.loads((self.tmp / "r" / "results.json").read_text())["results"]}
        self.assertEqual(res["customer_email_format"]["failing_count"], 28)
        self.assertEqual(len(res["customer_email_format"]["sample"]), 5)

    def run_with(self, *extra):
        db = self.tmp / "t.db"
        make_db(db).close()
        code, out = quiet(dq.main, "run", "--suite", str(self.suite), "--sqlite", str(db),
                          "--out", str(self.tmp / "r"), *extra)
        text = (self.tmp / "r" / "results.json").read_text(encoding="utf-8")
        return code, {r["name"]: r for r in json.loads(text)["results"]}, text, out

    def test_samples_are_withheld_without_classes(self):
        # I4: no classes file and no --raw-samples: the count and the column names only
        code, res, text, out = self.run_with()
        self.assertEqual(code, 0, out)
        r = res["customer_email_format"]
        self.assertEqual(r["failing_count"], 1)
        self.assertEqual(r["sample"], [])
        self.assertEqual(r["sample_columns"], ["customer_id", "email"])
        self.assertEqual(r["sample_values"], "withheld")
        self.assertNotIn("not-an-email", text)

    def test_raw_samples_flag_writes_the_rows(self):
        code, res, text, out = self.run_with("--raw-samples")
        self.assertEqual(code, 0, out)
        self.assertEqual(res["customer_email_format"]["sample"], [{"customer_id": 2, "email": "not-an-email"}])
        self.assertNotIn("sample_values", res["customer_email_format"])

    def test_classified_values_are_tagged_whatever_the_case(self):
        write_classes(self.tmp / "classes.csv", [("s.CUSTOMER", "EMAIL", ["person_identifier"]),
                                                 ("s.customer", "customer_id", [])])
        code, res, text, out = self.run_with("--classified", str(self.tmp / "classes.csv"))
        self.assertEqual(code, 0, out)
        r = res["customer_email_format"]
        self.assertEqual(r["sample_values"], "classified columns tagged")
        self.assertEqual(r["sample"][0]["customer_id"], 2, "an unclassified column stays raw")
        self.assertRegex(r["sample"][0]["email"], r"^sha256:[0-9a-f]{16}$")
        self.assertNotIn("not-an-email", text)

    def test_classified_and_raw_samples_together_is_exit_2(self):
        write_classes(self.tmp / "classes.csv", [("s.customer", "email", ["person_identifier"])])
        db = self.tmp / "t.db"
        make_db(db).close()
        with self.assertRaises(SystemExit) as ctx:      # argparse refuses the pair
            quiet(dq.main, "run", "--suite", str(self.suite), "--sqlite", str(db), "--out",
                  str(self.tmp / "r"), "--raw-samples", "--classified", str(self.tmp / "classes.csv"))
        self.assertEqual(ctx.exception.code, 2)

    def test_missing_table_is_error_not_pass(self):
        suite = self.tmp / "s.json"
        suite.write_text(json.dumps({"checks": [{"type": "not_null", "table": "nope", "columns": ["a"]}]}))
        db = self.tmp / "e.db"; sqlite3.connect(str(db)).close()
        code, _ = quiet(dq.main, "run", "--suite", str(suite), "--sqlite", str(db), "--out", str(self.tmp / "r"))
        self.assertEqual(code, 1)

    def test_bad_suite_exit_2(self):
        suite = self.tmp / "s.json"
        suite.write_text(json.dumps({"checks": [{"type": "bogus", "table": "t"}]}))
        code, _ = quiet(dq.main, "compile", "--suite", str(suite), "--out", str(self.tmp / "c"))
        self.assertEqual(code, 2)


class CompileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_compile_every_dialect(self):
        for d in ("sqlite", "postgres", "snowflake", "databricks", "redshift"):
            out = self.tmp / d
            code, msg = quiet(dq.main, "compile", "--suite", str(ROOT / "dq-assert.example.json"), "--dialect", d, "--out", str(out))
            self.assertEqual(code, 0, msg)
            files = sorted(out.glob("*.sql"))
            self.assertEqual(len(files), 10)
            body = (out / "09_orders_fresh.sql").read_text(encoding="utf-8")
            self.assertIn("SELECT COUNT(*) AS failing", body)
        self.assertIn("`orders`", (self.tmp / "databricks" / "02_orders_pk_not_null.sql").read_text())
        self.assertIn("REGEXP_LIKE", (self.tmp / "snowflake" / "08_customer_email_format.sql").read_text())


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        with (self.tmp / "columns.csv").open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["table_schema", "table_name", "column_name", "ordinal_position", "data_type", "is_nullable"])
            w.writerows([["s", "customer", "customer_id", 1, "integer", "NO"], ["s", "customer", "email", 2, "text", "YES"],
                         ["s", "orders", "order_id", 1, "integer", "NO"], ["s", "orders", "customer_id", 2, "integer", "NO"]])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_heuristic_keys_are_warn(self):
        suite = dq.bootstrap(self.tmp / "columns.csv")
        names = {c["name"]: c for c in suite["checks"]}
        self.assertEqual(names["pk_unique_orders"]["severity"], "warn")
        self.assertIn("not_null_orders_customer_id", names)

    def test_constraints_and_classified(self):
        with (self.tmp / "keys.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["table_schema", "table_name", "constraint_type", "column_name", "ref_table_schema", "ref_table_name", "ref_column_name"])
            w.writerow(["s", "orders", "PRIMARY KEY", "order_id", "", "", ""])
            w.writerow(["s", "orders", "FOREIGN KEY", "customer_id", "s", "customer", "customer_id"])
        write_classes(self.tmp / "classes.csv", [("s.customer", "email", ["person_identifier"])])
        suite = dq.bootstrap(self.tmp / "columns.csv", self.tmp / "keys.csv", self.tmp / "classes.csv")
        names = {c["name"]: c for c in suite["checks"]}
        self.assertEqual(names["pk_unique_orders"]["severity"], "error")
        self.assertEqual(names["fk_orders_customer_id"]["ref_table"], "s.customer")
        self.assertEqual(names["format_customer_email"]["type"], "regex")
        self.assertEqual(names["format_customer_email"]["severity"], "error")
        compiled = dq.compile_suite(suite_defaults(suite), dq.SQLITE)
        self.assertTrue(compiled)


    def test_bootstrap_reads_through_column_classify(self):
        # classes come from column-classify's load_classes: the classes of every object that names the
        # same table.column are unioned (row order never picks), and a row with no class tags nothing
        rows = [("s.customer", "email", ["person_identifier"]), ("crm.customer", "email", ["contact"]),
                ("s.orders", "customer_id", [])]
        for order in (rows, rows[::-1]):
            with self.subTest(first=order[0][0]):
                write_classes(self.tmp / "classes.csv", order)
                suite = dq.bootstrap(self.tmp / "columns.csv", classified=self.tmp / "classes.csv")
                names = {c["name"]: c for c in suite["checks"]}
                self.assertEqual(names["format_customer_email"]["note"], "classified: contact;person_identifier")
                self.assertNotIn("note", names["not_null_orders_customer_id"])
        # a file in column-classify's old shape is refused, as every reader of the file refuses it
        (self.tmp / "old.csv").write_text("object,column,data_classes,severity\ns.customer,email,person_identifier,high\n",
                                          encoding="utf-8")
        code, out = quiet(dq.main, "bootstrap", "--columns", str(self.tmp / "columns.csv"),
                          "--classified", str(self.tmp / "old.csv"), "--out", str(self.tmp / "suite.json"))
        self.assertEqual(code, 2)
        self.assertIn("old shape", out)
        self.assertFalse((self.tmp / "suite.json").exists())

    def test_documented_entrypoints_parse(self):
        manifest = json.loads((ROOT / "module.json").read_text(encoding="utf-8"))
        own = {n: line for n, line in manifest["entrypoints"].items() if shlex.split(line)[1] == "dq_assert.py"}
        self.assertEqual(sorted(own), ["bootstrap", "compile", "run"])
        for name, line in own.items():
            with self.subTest(entrypoint=name), redirect_stderr(io.StringIO()):
                dq.build_parser().parse_args(shlex.split(line)[2:])

    def test_depends_on_the_masking_layer(self):
        manifest = json.loads((ROOT / "module.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["depends_on"], ["sql-text", "column-classify", "data-classes", "column-actions"])


CSV_FIELDS = ["object", "column", "data_classes", "extends", "overrides", "severity", "matched_on",
              "gated", "gate", "finding", "definition", "policy_version", "policy_sha256"]


def write_classes(path, rows):
    """A column_classes.csv as column-classify writes it. rows: (object, column, classes). bootstrap
    reads classes for severity only, so the policy hash is a placeholder."""
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n")
        w.writeheader()
        for obj, column, classes in rows:
            w.writerow({"object": obj, "column": column, "data_classes": ";".join(classes), "extends": "",
                        "overrides": "", "severity": "high" if classes else "",
                        "matched_on": f"name:{column}" if classes else "", "gated": "false", "gate": "",
                        "finding": "unmasked" if classes else "", "definition": "",
                        "policy_version": "test.1", "policy_sha256": "0" * 64})


def suite_defaults(suite):
    for c in suite["checks"]:
        c.setdefault("sample", 20)
    return suite


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_dbt(self):
        out = self.tmp / "schema.yml"
        code, _ = quiet(export_dbt.main, "--suite", str(ROOT / "dq-assert.example.json"), "--out", str(out))
        self.assertEqual(code, 0)
        text = out.read_text(encoding="utf-8")
        for needle in ("version: 2", "- name: orders", "relationships:", "to: ref('customer')",
                       "dbt_utils.unique_combination_of_columns", "severity: 'warn'", "no_orders_after_ship"):
            self.assertIn(needle, text)

    def test_dqdl(self):
        code, _ = quiet(export_dqdl.main, "--suite", str(ROOT / "dq-assert.example.json"), "--out", str(self.tmp))
        self.assertEqual(code, 0)
        text = (self.tmp / "orders.dqdl").read_text(encoding="utf-8")
        for needle in ('IsComplete "order_id"', 'IsUnique "order_id"', 'ColumnValues "status" in',
                       'DataFreshness "loaded_at" <= 26 hours', 'ReferentialIntegrity "customer_id" "customer.customer_id"',
                       "RowCount >= 1", "CustomSql"):
            self.assertIn(needle, text)
        self.assertTrue((self.tmp / "customer.warn.dqdl").is_file())


class AmbiguousSampleTests(unittest.TestCase):
    """A check on a view: the classifications name the column on the base table, not the view."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE orders_view (order_id INTEGER, email TEXT)")
        self.conn.execute("INSERT INTO orders_view VALUES (7, 'alice.synthetic@example.test')")
        self.compiled = [{"check": {"name": "view_email", "type": "custom_sql", "severity": "warn",
                                    "table": "orders_view", "sample": 5},
                          "sql": {"count": "SELECT COUNT(*) FROM orders_view",
                                  "sample": "SELECT order_id, email FROM orders_view", "failing": "x"}}]

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def sample(self, rows):
        write_classes(self.tmp / "c.csv", rows)
        classes = dq.column_classify().load_classes(self.tmp / "c.csv")
        return dq.run_suite(self.compiled, self.conn, classes=classes)[0]["sample"][0]

    def test_sample_hidden_when_classified_on_other_object(self):
        row = self.sample([("s.customers", "email", ["person_identifier"])])
        self.assertRegex(row["email"], r"^sha256:[0-9a-f]{16}$")
        self.assertEqual(row["order_id"], 7)

    def test_sample_shown_when_explicitly_unclassified_here(self):
        self.compiled[0]["check"]["table"] = "s.orders_view"      # same qualified name as the row
        row = self.sample([("s.customers", "email", ["person_identifier"]), ("s.orders_view", "email", [])])
        self.assertEqual(row["email"], "alice.synthetic@example.test")

    def test_sample_shown_when_classified_nowhere(self):
        row = self.sample([("s.customers", "customer_id", ["person_identifier"])])
        self.assertEqual(row["email"], "alice.synthetic@example.test")

    def test_clearance_for_another_schemas_object_is_not_clearance(self):
        self.compiled[0]["check"]["table"] = "main.orders_view"
        row = self.sample([("main.customers", "email", ["person_identifier"]), ("archive.orders_view", "email", [])])
        self.assertRegex(row["email"], r"^sha256:")
        row = self.sample([("main.customers", "email", ["person_identifier"]), ("main.orders_view", "email", [])])
        self.assertEqual(row["email"], "alice.synthetic@example.test")

    def test_sample_hidden_when_check_has_no_table(self):
        self.compiled[0]["check"]["table"] = ""
        row = self.sample([("s.customers", "email", ["person_identifier"])])
        self.assertRegex(row["email"], r"^sha256:")

    def test_clearance_needs_the_same_qualification_and_fails_closed(self):
        """Ruled fail-closed: a row clears a column only for the same fully qualified object, so a check on
        the bare `orders_view` is not cleared by a row for `s.orders_view` (the same table, written
        differently) and the sample is tagged. Over-hiding is the accepted cost of never showing a value
        on evidence about another object."""
        row = self.sample([("s.customers", "email", ["person_identifier"]), ("s.orders_view", "email", [])])
        self.assertRegex(row["email"], r"^sha256:[0-9a-f]{16}$")
        self.compiled[0]["check"]["table"] = "S.Orders_View"           # folded like column-classify folds
        row = self.sample([("s.customers", "email", ["person_identifier"]), ("s.orders_view", "email", [])])
        self.assertEqual(row["email"], "alice.synthetic@example.test")

    def test_quoted_dot_spellings_of_one_object_clear_each_other(self):
        """Regression (1152f21, task 7 F2): `"a.b".orders_view` and `[a.b].orders_view` name one object
        (column-classify folds `"x"` and `[x]` alike); a row for the unclassified column on either spelling
        clears it. _same_object split on the dot inside the quotes, so the value was tagged. At 15a6e0f it
        showed."""
        self.compiled[0]["check"]["table"] = '"a.b".orders_view'
        for spelling in ('"a.b".orders_view', "[a.b].orders_view", "`a.b`.orders_view"):
            with self.subTest(spelling=spelling):
                row = self.sample([("s.customers", "email", ["person_identifier"]), (spelling, "email", [])])
                self.assertEqual(row["email"], "alice.synthetic@example.test")

    @unittest.expectedFailure
    def test_an_empty_schema_component_does_not_clear_a_column_for_another_object(self):
        """Third pass at a01e308, Task 7 F1, same at 15a6e0f. Wanted: an "unclassified here" row for
        `sales..orders_view` (an empty schema part) is not the object `sales.orders_view`, so the email there
        stays tagged while `customers.email` is classified. Now: the parser drops the empty part, the two names
        compare equal, and the raw address is shown."""
        self.compiled[0]["check"]["table"] = "sales.orders_view"
        row = self.sample([("customers", "email", ["person_identifier"]), ("sales..orders_view", "email", [])])
        self.assertRegex(row["email"], r"^sha256:[0-9a-f]{16}$")

    @unittest.expectedFailure
    def test_a_whole_name_quoted_two_ways_clears_its_own_unclassified_column(self):
        """Third pass at a01e308, Task 7 F3, REGRESSION against 15a6e0f. Wanted: a check on `"orders.2026"` and
        an "unclassified here" row for `[orders.2026]` name one object (column-classify folds `"x"` and `[x]`
        alike), so the value shows, as the test above has it for a quoted schema. Now: the single quoted part is
        not matched to the bracketed spelling and the sample is tagged."""
        self.compiled[0]["check"]["table"] = '"orders.2026"'
        row = self.sample([("customers", "email", ["person_identifier"]), ("[orders.2026]", "email", [])])
        self.assertEqual(row["email"], "alice.synthetic@example.test")

    def test_a_quoted_dot_schema_is_not_the_same_object_as_its_parts(self):
        """The quote-aware split keeps `"a.b".orders_view` apart from `a.b.orders_view` and from another
        schema's view, so those rows still do not clear the column."""
        self.compiled[0]["check"]["table"] = '"a.b".orders_view'
        for other in ("a.orders_view", "c.orders_view", "[a.c].orders_view"):
            with self.subTest(other=other):
                row = self.sample([("s.customers", "email", ["person_identifier"]), (other, "email", [])])
                self.assertRegex(row["email"], r"^sha256:")


if __name__ == "__main__":
    unittest.main()
