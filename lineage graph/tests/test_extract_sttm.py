"""extract_sttm: per-report CSVs must say which report a row belongs to."""
from __future__ import annotations

import csv
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HAVE_DEPS = all(importlib.util.find_spec(m) for m in ("openpyxl", "sqlglot"))
SCRIPT = Path(__file__).resolve().parents[1] / "sttm-extract" / "extract_sttm.py"

CLEAN_SQL = ("select o.order_id, p.amount as total from acme.orders o "
             "join acme.payments p on p.order_id = o.order_id where p.amount > 0")
# Cut off inside the join condition, as a workbook cell cut at the Excel limit would be.
CUT_SQL = "select c.customer_id as cust, c.region from acme.customers c join acme.regions r on (c.region = "


def load_module():
    spec = importlib.util.spec_from_file_location("extract_sttm_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read(folder: Path, name: str) -> list:
    with (folder / name).open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class ReportSeqTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import openpyxl
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Queries"
        ws.append(["Report Name", "Backend SQL"])
        ws.append(["Daily Sales", CLEAN_SQL])
        ws.append(["Daily Sales", CUT_SQL])
        wb.save(root / "acme.xlsx")
        cls.out = root / "out"
        with redirect_stdout(io.StringIO()):
            load_module().main(["--workbook", str(root / "acme.xlsx"), "--out-dir", str(cls.out),
                                "--no-sql-files"])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_reports_file_numbers_both_and_covers_both_paths(self):
        rows = read(self.out, "sttm_reports.csv")
        self.assertEqual([(r["report_seq"], r["sql_status"]) for r in rows],
                         [("1", "ok"), ("2", "parse_error")])

    def test_report_seq_sits_right_after_tab(self):
        for name in ("columns", "tables", "joins", "filters"):
            with (self.out / f"sttm_report_{name}.csv").open(encoding="utf-8-sig") as f:
                header = next(csv.reader(f))
            self.assertEqual(header[:3], ["tab", "report_seq", "report_name"], name)

    def test_tables_belong_to_the_right_report(self):
        got = {(r["report_seq"], r["table"]) for r in read(self.out, "sttm_report_tables.csv")}
        self.assertEqual(got, {("1", "acme.orders"), ("1", "acme.payments"), ("2", "acme.customers"), ("2", "acme.regions")})

    def test_columns_belong_to_the_right_report(self):
        got = {(r["report_seq"], r["report_label"]) for r in read(self.out, "sttm_report_columns.csv")}
        self.assertIn(("1", "order_id"), got)
        self.assertIn(("1", "total"), got)
        self.assertIn(("2", "cust"), got)
        self.assertNotIn(("1", "cust"), got)
        self.assertNotIn(("2", "total"), got)

    def test_filters_belong_to_the_right_report(self):
        rows = read(self.out, "sttm_report_filters.csv")
        self.assertEqual([r["report_seq"] for r in rows], ["1"])

    def test_joins_belong_to_the_right_report(self):
        rows = read(self.out, "sttm_report_joins.csv")
        self.assertEqual([(r["report_seq"], r["right_source"]) for r in rows], [("1", "acme.payments AS p")])


def extract(reports, extra_rows=(), dialect=None, files=("reports", "report_columns", "issues")):
    """Run the extractor on one query tab; returns the rows of the named CSVs."""
    import openpyxl
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Queries"
        ws.append(["Report Name", "Backend SQL"])
        for name, sql in reports:
            ws.append([name, sql])
        for row in extra_rows:
            ws.append(list(row))
        wb.save(root / "acme.xlsx")
        args = ["--workbook", str(root / "acme.xlsx"), "--out-dir", str(root / "out"), "--no-sql-files"]
        if dialect:
            (root / "c.json").write_text(json.dumps({"default_dialect": [dialect, ["postgres", None]]}), encoding="utf-8")
            args += ["--config", str(root / "c.json")]
        with redirect_stdout(io.StringIO()):
            load_module().main(args)
        return tuple(read(root / "out", f"sttm_{name}.csv") for name in files)


def refs(sql, dialect=None):
    """{label: source_columns} for one report."""
    cols, = extract([("r", sql)], dialect=dialect, files=("report_columns",))
    return {c["report_label"]: c["source_columns"] for c in cols}


def tables(sql, dialect=None):
    """(sorted distinct tables listed for one report, its not_analysed text)."""
    reports, rows = extract([("r", sql)], dialect=dialect, files=("reports", "report_tables"))
    return sorted({r["table"] for r in rows}), reports[0]["not_analysed"]


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class TabShapeTest(unittest.TestCase):
    def run_tabs(self, tabs, config=None):
        import openpyxl
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for title, rows in tabs.items():
            ws = wb.create_sheet(title)
            for row in rows:
                ws.append(row)
        wb.save(root / "acme.xlsx")
        args = ["--workbook", str(root / "acme.xlsx"), "--out-dir", str(root / "out"), "--no-sql-files"]
        if config:
            (root / "c.json").write_text(json.dumps(config), encoding="utf-8")
            args += ["--config", str(root / "c.json")]
        with redirect_stdout(io.StringIO()):
            load_module().main(args)
        fields = {(r["tab"], r["table_name"], r["field_name"]) for r in read(root / "out", "sttm_table_fields.csv")}
        issues = [(r["tab"], r["issue"]) for r in read(root / "out", "sttm_issues.csv")]
        return fields, issues

    LOG = [["Version", "Date", "Author", "Notes"], ["1.0", "2026-01-05", "Jane Example", "First draft, see mail"],
           ["1.1", "2026-02-01", "Jane Example", "approved"]]
    TABLES = [["warehouse.orders", "warehouse.items"], ["order_id", "item_id"], ["amount", None]]

    def test_only_a_tab_shaped_like_a_table_list_becomes_tables(self):
        fields, issues = self.run_tabs({"Change log": self.LOG, "Tables": self.TABLES, "Blank": []})
        self.assertEqual(fields, {("Tables", "warehouse.orders", "order_id"), ("Tables", "warehouse.orders", "amount"),
                                  ("Tables", "warehouse.items", "item_id")})
        self.assertEqual(issues, [("Change log", "unrecognised_tab")])

    def test_a_tab_where_only_half_the_cells_look_like_columns_is_not_a_table_list(self):
        log = [["version", "author"], ["1.0", "Jane"], ["1.1", "Ana"]]
        self.assertEqual(self.run_tabs({"Log": log}), (set(), [("Log", "unrecognised_tab")]))

    def test_configured_tab_keeps_its_tables_through_the_converter(self):
        import openpyxl
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wb = openpyxl.Workbook()
            wb.active.title = "Model"
            for row in (["acme.orders"], ["Order Id"], ["Net Amount"], ["region"]):
                wb.active.append(row)
            wb.save(root / "acme.xlsx")
            (root / "c.json").write_text(json.dumps({"tab_to_package": {"Model": "Sales"}}), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                load_module().main(["--workbook", str(root / "acme.xlsx"), "--out-dir", str(root / "x"),
                                    "--config", str(root / "c.json")])
            run = subprocess.run([sys.executable, str(SCRIPT.with_name("sttm_to_lineage.py")), "--sttm", str(root / "x"),
                                  "--out", str(root / "l")], capture_output=True, text=True, check=True)
            self.assertEqual({r["id"] for r in read(root / "l", "nodes.csv")}, {"acme.orders", "pkg:Sales"})
            self.assertEqual([(r["source"], r["target"]) for r in read(root / "l", "edges.csv")], [("acme.orders", "pkg:Sales")])
            self.assertEqual([r["name"] for r in read(root / "l", "columns.csv")], ["region"])
            self.assertIn("wide-tab field names that are not plain identifiers", run.stdout + run.stderr)

    def test_a_tab_that_fails_is_reported_and_the_others_are_kept(self):
        import openpyxl
        from contextlib import redirect_stderr
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wb = openpyxl.Workbook()
            wb.active.title = "Good"
            wb.create_sheet("Bad"); wb.create_sheet("Last")
            for tab, sql in (("Good", "select id from acme.a"), ("Bad", "select id from acme.b"), ("Last", "select id from acme.c")):
                wb[tab].append(["Report Name", "SQL"])
                wb[tab].append([f"{tab} one", sql])
                wb[tab].append([f"{tab} two", sql])
            wb.save(root / "acme.xlsx")
            mod = load_module()
            real = mod.analyse_report

            def fails_on_second_bad(tab, name, *rest):
                if name == "Bad two":
                    raise RuntimeError("invented failure")
                return real(tab, name, *rest)
            mod.analyse_report = fails_on_second_bad
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = mod.main(["--workbook", str(root / "acme.xlsx"), "--out-dir", str(root / "x"), "--no-sql-files"])
            self.assertEqual(code, 1)
            self.assertIn("Bad", err.getvalue())
            for name in ("sttm_reports", "sttm_report_tables", "sttm_report_columns"):
                self.assertEqual({r["tab"] for r in read(root / "x", f"{name}.csv")}, {"Good", "Last"}, name)
            self.assertEqual([(r["tab"], r["issue"], r["detail"]) for r in read(root / "x", "sttm_issues.csv")],
                             [("Bad", "tab_error", "RuntimeError: invented failure")])
            run = subprocess.run([sys.executable, str(SCRIPT.with_name("sttm_to_lineage.py")), "--sttm", str(root / "x"),
                                  "--out", str(root / "l")], capture_output=True, text=True, check=True)
            self.assertIn("tab not read by the extractor: Bad (RuntimeError: invented failure)", run.stdout + run.stderr)

    def test_a_tab_named_in_the_config_is_taken_at_its_word(self):
        rows = [["orders"], ["Order Id"], ["Net Amount"]]
        self.assertEqual(self.run_tabs({"Model": rows})[0], set())
        fields, issues = self.run_tabs({"Model": rows}, {"tab_to_package": {"Model": "Sales"}})
        self.assertEqual(fields, {("Model", "orders", "Order Id"), ("Model", "orders", "Net Amount")})
        self.assertEqual(issues, [])


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class ColumnTracingTest(unittest.TestCase):
    def test_simple_queries_keep_their_refs(self):
        self.assertEqual(refs("select o.id, sum(o.amt) as t from acme.orders o"),
                         {"id": "acme.orders.id", "t": "acme.orders.amt"})
        self.assertEqual(refs("select id, amt from acme.orders"), {"id": "acme.orders.id", "amt": "acme.orders.amt"})
        self.assertEqual(refs("select x.a from (select o.id as a from acme.orders o) x"), {"a": "acme.orders.id"})
        self.assertEqual(refs("with t as (select id as k from acme.orders) select k from t"), {"k": "acme.orders.id"})

    def test_scalar_subquery_resolves_in_its_own_scope(self):
        got = refs("select o.id, (select max(x.amount) from acme.payments x where x.oid = o.id) as m "
                   "from acme.orders o")
        self.assertEqual(got, {"id": "acme.orders.id",
                               "m": "acme.payments.amount; acme.payments.oid; acme.orders.id"})

    def test_unqualified_column_in_subquery_is_unknown_when_outer_has_sources(self):
        got = refs("select o.id, (select max(amount) from acme.payments) as m from acme.orders o")
        self.assertEqual(got["m"], "?amount")

    def test_inner_alias_shadows_outer_alias(self):
        got = refs("select a.id, (select max(a.amount) from acme.payments a) as m from acme.orders a")
        self.assertEqual(got, {"id": "acme.orders.id", "m": "acme.payments.amount"})

    def test_subquery_inside_a_derived_table(self):
        got = refs("select x.m from (select (select max(p.amount) from acme.payments p where p.oid = o.id) as m "
                   "from acme.orders o) x")
        self.assertEqual(got, {"m": "acme.payments.amount; acme.payments.oid; acme.orders.id"})

    def test_exists_in_projection_reads_both_scopes(self):
        got = refs("select case when exists (select 1 from acme.flags f where f.oid = o.id and active) "
                   "then 'Y' end as flag from acme.orders o")
        self.assertEqual(got, {"flag": "?active; acme.flags.oid; acme.orders.id"})

    def test_select_list_alias_reuse_is_unknown(self):
        got = refs("select amount * 2 as dbl, dbl + 1 as x from acme.orders")
        self.assertEqual(got, {"dbl": "acme.orders.amount", "x": "?dbl"})

    def test_alias_equal_to_its_own_column_is_not_reuse(self):
        self.assertEqual(refs("select amount as amount, amount + 1 as y from acme.orders"),
                         {"amount": "acme.orders.amount", "y": "acme.orders.amount"})

    def test_same_table_name_in_two_schemas(self):
        sql = "from acme.orders join arc.orders on acme.orders.id = arc.orders.id"
        self.assertEqual(refs("select acme.orders.id as i, arc.orders.id as j " + sql),
                         {"i": "acme.orders.id", "j": "arc.orders.id"})
        self.assertEqual(refs("select orders.id as i " + sql), {"i": "?orders.id"})

    def test_dotted_identifier_is_never_a_plain_ref(self):
        self.assertEqual(refs('select o."net.amt" as n from acme.orders o'), {"n": "?acme.orders.net.amt"})

    def test_missing_name_in_derived_table_without_star_is_unknown(self):
        self.assertEqual(refs("select x.nope from (select id from acme.orders) x"), {"nope": "?x.nope"})
        self.assertEqual(refs("select x.id from (select * from acme.orders) x"), {"id": "acme.orders.id"})

    def test_untraceable_source_is_unknown_not_empty(self):
        got = refs("select u.v, v2 from acme.orders o, lateral (select z as v2 from acme.items) u")
        self.assertEqual(got, {"v": "?u.v", "v2": "?v2"})
        self.assertEqual(refs("select id from (acme.orders o join acme.items i on o.id = i.oid)"), {"id": "?id"})

    def test_union_inside_a_derived_table_lines_up_by_position(self):
        got = refs("select u.id from (select id from acme.a union all select bid from acme.b) u")
        self.assertEqual(got, {"id": "acme.a.id; acme.b.bid"})

    def test_cte_column_list_is_positional(self):
        got = refs("with t(a, b) as (select id, amt from acme.orders) "
                   "select t.a, t.b + o.q as z from t join acme.other o on o.i = t.a")
        self.assertEqual(got, {"a": "acme.orders.id", "z": "acme.orders.amt; acme.other.q"})
        self.assertEqual(refs("with t(a) as (select id from acme.orders) select t.zz from t"), {"zz": "?t.zz"})

    def test_unaliased_outputs_get_unique_labels(self):
        got = refs("select sum(p.amount), avg(p.amount), count(*) from acme.payments p")
        self.assertEqual(got, {"column_1": "acme.payments.amount", "column_2": "acme.payments.amount",
                               "column_3": ""})

    def test_except_uses_the_first_branch(self):
        self.assertEqual(refs("select id from acme.a except select id from acme.b"), {"id": "acme.a.id"})
        self.assertEqual(refs("select id from acme.a intersect select id from acme.b"), {"id": "acme.a.id"})


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class SimpleSqlTest(unittest.TestCase):
    """Ordinary report SQL must resolve in full."""

    CASES = [
        ("select id, region from acme.orders", {"id": "acme.orders.id", "region": "acme.orders.region"}),
        ("select sum(amount) as amount from acme.orders", {"amount": "acme.orders.amount"}),
        ("select upper(name) as name, region from acme.customers",
         {"name": "acme.customers.name", "region": "acme.customers.region"}),
        ("select coalesce(region,'none') as region, count(*) as n from acme.orders group by 1",
         {"region": "acme.orders.region", "n": ""}),
        ("select cast(order_dt as date) as order_dt, trim(status) status from acme.orders",
         {"order_dt": "acme.orders.order_dt", "status": "acme.orders.status"}),
        ("select o.id, sum(p.amount) as amount from acme.orders o join acme.payments p on p.oid=o.id group by 1",
         {"id": "acme.orders.id", "amount": "acme.payments.amount"}),
        ("select x.name from (select upper(name) as name from acme.c) x", {"name": "acme.c.name"}),
        ("with a as (select trim(code) as code, id from acme.c) select a.code, id from a",
         {"code": "acme.c.code", "id": "acme.c.id"}),
        ("select case when status='A' then 'Y' else 'N' end as status from acme.orders", {"status": "acme.orders.status"}),
        ("select date_trunc('month', dt) as m, extract(year from dt) y, dateadd(month,1,dt) z from acme.o",
         {"m": "acme.o.dt", "y": "acme.o.dt", "z": "acme.o.dt"}),
        ("select row_number() over (partition by region order by dt desc) rn, lag(amt) over (order by dt) p from acme.o",
         {"rn": "acme.o.region; acme.o.dt", "p": "acme.o.amt; acme.o.dt"}),
        ("select region as r, region from acme.o", {"r": "acme.o.region", "region": "acme.o.region"}),
        ("select listagg(name, ',') within group (order by seq) as names from acme.o",
         {"names": "acme.o.name; acme.o.seq"}),
        ("select distinct region from acme.o where amt > (select avg(amt) from acme.o)", {"region": "acme.o.region"}),
        ("select convert(varchar, dt) as dt2, getdate() as g, current_date as cd from acme.o",
         {"dt2": "acme.o.dt", "g": "", "cd": ""}),
        ("select a.id, b.nm from acme.a a left join (select id, name as nm from acme.b) b on a.id=b.id",
         {"id": "acme.a.id", "nm": "acme.b.name"}),
        ("select orders.id, customers.name from acme.orders, acme.customers where 1=1",
         {"id": "acme.orders.id", "name": "acme.customers.name"}),
    ]

    def test_refs(self):
        for sql, want in self.CASES:
            with self.subTest(sql):
                self.assertEqual(refs(sql), want)

    def test_named_window_counts_its_columns(self):
        got = refs("select sum(a) over w as s, rank() over (w2 order by z) as r from acme.t "
                   "window w as (partition by g), w2 as (w order by h)", "postgres")
        self.assertEqual({k: set(v.split("; ")) for k, v in got.items()},
                         {"s": {"acme.t.a", "acme.t.g"}, "r": {"acme.t.g", "acme.t.h", "acme.t.z"}})

    def test_datediff_reads_both_dates_and_not_the_unit(self):
        sql = "select datediff(day, start_dt, end_dt) as d from acme.o"
        self.assertEqual(set(refs(sql)["d"].split("; ")), {"acme.o.start_dt", "acme.o.end_dt"})
        self.assertNotIn("acme.o.day", refs(sql, "postgres")["d"])

    def test_only_another_projection_makes_an_alias(self):
        self.assertEqual(refs("select amount*2 as dbl, dbl+1 as x from acme.o"), {"dbl": "acme.o.amount", "x": "?dbl"})
        # the alias's own expression shows that amount is a column, and a column wins over an alias
        self.assertEqual(refs("select amount*2 as amount, amount+1 as y from acme.o"),
                         {"amount": "acme.o.amount", "y": "acme.o.amount"})
        self.assertEqual(refs("select o.region as amount, amount as y from acme.orders o"),
                         {"amount": "acme.orders.region", "y": "?amount"})


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class RecursionTest(unittest.TestCase):
    PATH_SQL = ("with recursive t as (select id, name as path from acme.n union all select c.id, case when t.path is null "
                "then c.name else t.path || '/' || c.name end from acme.n c join t on c.parent_id=t.id) "
                "select id, path from t")

    def test_recursive_cte_finishes(self):
        import openpyxl
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wb = openpyxl.Workbook()
            wb.active.append(["Report Name", "SQL"])
            wb.active.append(["r", self.PATH_SQL])
            wb.save(root / "b.xlsx")
            # a separate process, because a hang cannot be interrupted from inside this one
            subprocess.run([sys.executable, str(SCRIPT), "--workbook", str(root / "b.xlsx"), "--out-dir", str(root / "out")],
                           check=True, capture_output=True, timeout=30)
            cols = read(root / "out", "sttm_report_columns.csv")
        self.assertEqual({c["report_label"]: c["source_columns"] for c in cols}, {"id": "acme.n.id", "path": "acme.n.name"})

    def test_self_reference_is_not_a_table(self):
        self.assertEqual(tables(self.PATH_SQL), (["acme.n"], ""))

    def test_columns_that_swap_places_collect_both_sources(self):
        got = refs("with recursive s(a,b) as (select x, y from acme.t union all select s.b, s.a from s join acme.u on 1=1) "
                   "select a, b from s")
        self.assertEqual(got, {"a": "acme.t.x; acme.t.y", "b": "acme.t.y; acme.t.x"})

    def test_recursion_without_the_keyword(self):
        sql = ("with t (id, path) as (select id, name from hr.n union all select c.id, t.path||c.name from hr.n c "
               "join t on c.pid=t.id) select id, path from t")
        for dialect in ("oracle", "tsql"):
            self.assertEqual(refs(sql.replace("||", "+"), dialect), {"id": "hr.n.id", "path": "hr.n.name"}, dialect)
            self.assertEqual(tables(sql.replace("||", "+"), dialect)[0], ["hr.n"], dialect)

    def test_first_branch_reads_the_base_table_of_the_same_name(self):
        sql = ("with recursive emp as (select id from emp where mgr is null union all select e.id from hr.emp e "
               "join emp on e.mgr=emp.id) select id from emp")
        self.assertEqual(refs(sql), {"id": "emp.id; hr.emp.id"})
        self.assertEqual(tables(sql)[0], ["emp", "hr.emp"])

    def test_wide_nesting_is_expanded_once(self):
        sql = "with c0 as (select a, b from acme.t)" + "".join(
            f", c{i} as (select a+b+a as a, a-b-b as b from c{i - 1})" for i in range(1, 120)) + " select a, b from c119"
        self.assertEqual({k: set(v.split("; ")) for k, v in refs(sql).items()},
                         {"a": {"acme.t.a", "acme.t.b"}, "b": {"acme.t.a", "acme.t.b"}})

    def test_sql_too_deep_to_analyse_does_not_stop_the_run(self):
        deep = "select a from acme.t"
        for _ in range(400):
            deep = f"select a from ({deep}) x"
        reports, cols = extract([("deep", deep), ("next", "select id from acme.o")], files=("reports", "report_columns"))
        self.assertEqual([r["sql_status"] for r in reports], ["parse_error", "ok"])
        self.assertEqual(cols[-1]["source_columns"], "acme.o.id")


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class ScopeTest(unittest.TestCase):
    def test_cte_names_are_scoped(self):
        got = refs("with x as (select id from acme.a) select d.id, x.id as xid "
                   "from (with x as (select id from acme.b) select id from x) d join x on 1=1")
        self.assertEqual(got, {"id": "acme.b.id", "xid": "acme.a.id"})

    def test_cte_inside_a_scalar_subquery_does_not_leak(self):
        got = refs("with t as (select id, amt from acme.a) select (with t as (select max(v) as amt from acme.q) "
                   "select t.amt from t) m, t.amt from t")
        self.assertEqual(got, {"m": "acme.q.v", "amt": "acme.a.amt"})

    def test_a_cte_reads_only_the_ones_before_it(self):
        sql = "with a as (select id from b), b as (select k as id from acme.k) select a.id, b.id as bid from a, b"
        self.assertEqual(refs(sql), {"id": "b.id", "bid": "acme.k.k"})
        self.assertEqual(tables(sql)[0], ["acme.k", "b"])

    def test_cte_named_after_its_base_table(self):
        sql = "with orders as (select id from orders) select o.id, c.n from orders o join acme.c c on c.i=o.id"
        self.assertEqual(refs(sql), {"id": "orders.id", "n": "acme.c.n"})
        self.assertEqual(tables(sql), (["acme.c", "orders"], ""))
        sql = "with orders as (select id from acme.new union all select id from orders) select id from orders"
        self.assertEqual(refs(sql), {"id": "acme.new.id; orders.id"})

    def test_lateral_and_apply_see_their_neighbours(self):
        self.assertEqual(refs("select x.a from acme.t t cross apply (select t.a as a) x", "tsql"), {"a": "acme.t.a"})
        self.assertEqual(refs("select l.m from acme.o o left join lateral (select max(p.amt) m from acme.p p "
                              "where p.oid=o.id) l on true"), {"m": "acme.p.amt"})

    def test_unused_column_of_a_nested_derived_table_is_not_a_source(self):
        got = refs("select (select max(z.v) from (select p.amt as v, p.junk from acme.pay p where p.oid=o.id) z) as m "
                   "from acme.orders o")
        self.assertEqual(set(got["m"].split("; ")), {"acme.pay.amt", "acme.pay.oid", "acme.orders.id"})

    def test_except_inside_a_derived_table_keeps_the_left_side(self):
        self.assertEqual(refs("select x.id from (select id from acme.a except select k from acme.b) x"), {"id": "acme.a.id"})

    def test_parenthesised_joins(self):
        self.assertEqual(refs("select a.id, c.v from ((acme.a a join acme.b b on a.i=b.i) left join acme.c c on c.i=a.i)"),
                         {"id": "acme.a.id", "v": "acme.c.v"})


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class UnsureSourcesTest(unittest.TestCase):
    """What would be a wrong source shown as fact is '?'; what is provably the table's own stays."""

    def check(self, sql, want, dialect=None):
        with self.subTest(sql):
            self.assertEqual(refs(sql, dialect), want)

    def test_pivot(self):
        self.check("select region, q1 from acme.sales pivot (sum(amt) for q in ('Q1' as q1))",
                   {"region": "acme.sales.region", "q1": "?q1"})
        self.check("select p.region, p.q1 from acme.sales pivot (sum(amt) for q in ('Q1' as q1)) p",
                   {"region": "acme.sales.region", "q1": "?p.q1"})
        self.check("select region, jan from (select region, m, amt from br.s) pivot (sum(amt) for m in ('jan','feb'))",
                   {"region": "br.s.region", "jan": "?jan"}, "databricks")
        self.check("select region, x from raw.s pivot (sum(amt) for q in (any order by q))",
                   {"region": "?region", "x": "?x"}, "snowflake")

    def test_unpivot(self):
        self.check("select region, quarter, amt from acme.sales unpivot (amt for quarter in (q1, q2))",
                   {"region": "acme.sales.region", "quarter": "?quarter", "amt": "?amt"})

    def test_lateral_view(self):
        self.check("select id, item from acme.orders lateral view explode(items) e as item",
                   {"id": "acme.orders.id", "item": "?item"}, "spark")
        self.check("select o.id, e.item from acme.orders o lateral view explode(items) e as item",
                   {"id": "acme.orders.id", "item": "?e.item"}, "databricks")
        self.check("select id, col from acme.orders lateral view explode(items) e", {"id": "?id", "col": "?col"}, "spark")
        self.check("select id, value from acme.orders, lateral flatten(input => items)",
                   {"id": "acme.orders.id", "value": "?value"}, "snowflake")

    def test_star_in_a_set_operation(self):
        self.check("select id from (select * from acme.a union all select x as other, y as id from acme.b) u", {"id": "?id"})
        self.check("select u.a from (select a, b from acme.x union all select * from acme.z) u", {"a": "?u.a"})
        self.check("select u.id from (select id, x from raw.a union all by name select x, id from raw.b) u",
                   {"id": "?u.id"}, "snowflake")

    def test_star_exclude_and_replace(self):
        self.check("select * exclude (x), y from acme.a", {"*": "", "y": "acme.a.y"}, "snowflake")
        self.check("select * except (x) from acme.a", {"*": ""}, "databricks")
        self.check("select * replace (x + 1 as a) from acme.a", {"*": ""}, "databricks")
        self.check("select d.x, d.y from (select * except (x) from acme.a) d", {"x": "?x", "y": "acme.a.y"}, "databricks")
        self.check("select d.x from (select * exclude (x), y as x from acme.a) d", {"x": "acme.a.y"}, "snowflake")

    def test_name_the_database_makes_up_beside_a_star(self):
        self.check("select max from (select *, max(amt) over () from acme.o) x", {"max": "?max"})
        self.check("select q.n, q.city from (select *, payload:city from br.ev) q",
                   {"n": "br.ev.n", "city": "?city"}, "databricks")

    def test_nested_column_in_from_is_not_a_table(self):
        self.check("select o.id, i.sku from acme.orders o, o.items i", {"id": "acme.orders.id", "sku": "?i.sku"})
        sql = "select o.id, i.sku from acme.orders o left join o.items i on true"
        self.check(sql, {"id": "acme.orders.id", "sku": "?i.sku"})
        listed, why = tables(sql)
        self.assertEqual(listed, ["acme.orders"])
        self.assertIn("o.items read as a nested column", why)

    def test_renamed_table_columns(self):
        self.check("select x.a from acme.t as x(a, b)", {"a": "?x.a"}, "postgres")

    def test_quoted_names_are_columns_not_pseudo_columns(self):
        self.check("select [user], [level] from dbo.acl", {"user": "dbo.acl.user", "level": "dbo.acl.level"}, "tsql")

    def test_column_by_position(self):
        self.check("select $1 as a from (select x, y from raw.t)", {"a": "?$1"}, "snowflake")

    def test_semicolon_in_a_name_cannot_split_into_another_ref(self):
        self.check('select o."x; acme.z.y" as z from acme.o o', {"z": "?acme.o.x, acme.z.y"})


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class TablesReadTest(unittest.TestCase):
    def test_write_targets_are_not_read(self):
        for sql, target in (("insert into acme.rpt select id from acme.a", "acme.rpt"),
                            ("create table acme.rpt as select id from acme.a", "acme.rpt"),
                            ("select id into acme.newtab from acme.a", "acme.newtab")):
            with self.subTest(sql):
                listed, why = tables(sql)
                self.assertEqual(listed, ["acme.a"])
                self.assertIn(f"the statement writes to {target}", why)

    def test_target_that_is_also_read_stays(self):
        self.assertEqual(tables("insert into acme.a select id from acme.a where id > 5")[0], ["acme.a"])

    def test_table_created_by_an_earlier_statement(self):
        sql = "create temp table tmp as select id from acme.a; select tmp.id, b.v from tmp join acme.b b on b.id = tmp.id"
        listed, why = tables(sql)
        self.assertEqual(listed, ["acme.b"])
        self.assertIn("analysed statement 2 of 2", why)
        self.assertIn("reads tmp, created by an earlier statement", why)
        self.assertEqual(refs(sql), {"id": "?tmp.id", "v": "acme.b.v"})

    def test_select_into_then_select(self):
        sql = "select id into #w from dbo.o; select id from #w"
        listed, why = tables(sql, "tsql")
        self.assertEqual(listed, [])
        self.assertIn("reads #w, created by an earlier statement", why)
        self.assertEqual(refs(sql, "tsql"), {"id": "?id"})

    def test_files_read_by_path_are_not_tables(self):
        listed, why = tables("select id from delta.`/mnt/x/y`", "databricks")
        self.assertEqual(listed, [])
        self.assertIn("reads files by path", why)

    def test_cached_table(self):
        listed, why = tables("cache table c as select id from dl.a; select id from c", "spark")
        self.assertEqual(listed, [])
        self.assertIn("reads c, created by an earlier statement", why)

    def test_join_hint_names_no_table(self):
        sql = "select /*+ broadcast(b) */ a.id, b.nm from dl.a a join dl.b b on a.id=b.id"
        self.assertEqual(tables(sql, "spark"), (["dl.a", "dl.b"], ""))

    def test_function_and_four_part_names(self):
        self.assertEqual(tables("select o.id from acme.o o cross apply dbo.fn(o.id) f", "tsql")[0], ["acme.o"])
        self.assertEqual(tables("select x.id from srv1.sales.dbo.orders x", "tsql")[0], ["dbo.orders"])

    def test_table_name_with_a_dot_is_not_listed(self):
        listed, why = tables("select id from [acme.orders]", "tsql")
        self.assertEqual(listed, [])
        self.assertIn("table name with a dot", why)

    def test_comment_after_the_statement_is_not_a_statement(self):
        self.assertEqual(tables("select id from acme.a; -- done"), (["acme.a"], ""))

    def test_prose_that_parses_as_a_select(self):
        reports, rows = extract([("r", "Select region from the dropdown")], files=("reports", "report_tables"))
        self.assertEqual((reports[0]["sql_status"], rows), ("no_sql", []))


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class CutOffSqlTest(unittest.TestCase):
    NOTE = "tables named without a schema were not collected"

    def test_bare_names_are_reported_as_not_collected(self):
        listed, why = tables("select o.id from orders o where (")
        self.assertEqual(listed, [])
        self.assertIn(self.NOTE, why)

    def test_a_cte_name_is_not_a_bare_table(self):
        listed, why = tables("with big as (select id from acme.x) select o.id from big o join acme.y y on (o.id = ")
        self.assertEqual(listed, ["acme.x", "acme.y"])
        self.assertNotIn(self.NOTE, why)

    def test_from_that_names_no_table(self):
        listed, why = tables("select extract(year from o.dt) as y -- from acme.old\n from acme.o o where o.c = 'from acme.s' "
                             "and o.a is distinct from o.b and (")
        self.assertEqual(listed, ["acme.o"])
        self.assertNotIn(self.NOTE, why)

    def test_bracketed_names(self):
        self.assertEqual(tables("select a.id from [dbo].[Orders] a where (", "tsql")[0], ["dbo.Orders"])


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class NotAnalysedTest(unittest.TestCase):
    def check(self, sql, reason, status="ok"):
        reports, _, issues = extract([("r", sql)])
        self.assertEqual(reports[0]["sql_status"], status)
        self.assertIn(reason, reports[0]["not_analysed"])
        if status == "ok":
            self.assertEqual([i["detail"] for i in issues if i["issue"] == "not_fully_analysed"],
                             [reports[0]["not_analysed"]])

    def test_clean_query_is_empty_and_has_no_issue(self):
        reports, _, issues = extract([("r", "select id from acme.orders")])
        self.assertEqual(reports[0]["not_analysed"], "")
        self.assertEqual(issues, [])

    def test_column_is_last(self):
        reports, _, _ = extract([("r", "select id from acme.orders")])
        self.assertEqual(list(reports[0])[-1], "not_analysed")

    def test_extra_statements(self):
        self.check("select a.id from acme.a a;\nselect b.id from acme.b b", "1 further statement(s) ignored")

    def test_leading_set_statement_is_skipped(self):
        reports, cols, _ = extract([("r", "set search_path to acme; select id from acme.orders")])
        self.assertEqual([c["source_columns"] for c in cols], ["acme.orders.id"])
        self.assertEqual(reports[0]["not_analysed"], "analysed statement 2 of 2, the other 1 ignored")

    def test_set_operation(self):
        self.check("select id from acme.a union all select id from acme.b", "set operation")

    def test_select_star(self):
        self.check("select * from acme.orders", "SELECT * not expanded")

    def test_no_tables(self):
        self.check("select 1 as one", "no tables found")

    def test_not_a_select(self):
        self.check("create table acme.x as select id from acme.orders", "not a SELECT statement")

    def test_prose_that_parses_is_no_sql(self):
        self.check("Show orders with region", "no SQL to analyse", status="no_sql")

    def test_parse_error_is_not_fully_analysed(self):
        self.check("select a.id from acme.a a join acme.b b on (a.id = ", "could not be parsed", status="parse_error")


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class MissingReportNameTest(unittest.TestCase):
    def test_sql_without_a_name_is_reported_and_numbering_is_unchanged(self):
        reports, _, issues = extract([("First", "select id from acme.a")],
                                     extra_rows=[("", "select id from acme.b"), ("Second", "select id from acme.c")])
        self.assertEqual([(r["report_seq"], r["report_name"]) for r in reports], [("1", "First"), ("2", "Second")])
        self.assertEqual([(i["issue"], i["detail"]) for i in issues],
                         [("missing_report_name", "Excel row 3 has SQL but no report name")])


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class WorkbookOutputTest(unittest.TestCase):
    def run_workbook(self, tabs, *extra):
        import openpyxl
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for title, rows in tabs.items():
            ws = wb.create_sheet(title)
            for row in rows:
                ws.append(row)
        wb.save(root / "acme.xlsx")
        with redirect_stdout(io.StringIO()):
            load_module().main(["--workbook", str(root / "acme.xlsx"), "--out-dir", str(root / "out"), *extra])
        return root / "out"

    def test_blank_transformation_is_not_a_direct_mapping(self):
        out = self.run_workbook({"Map": [["Field Name", "Source Field", "Transformation"],
                                         ["Order Id", "acme.orders.id", "Direct"],
                                         ["Net", "acme.orders.amount", "amount - tax"],
                                         ["Region", "acme.orders.region", None]]}, "--no-sql-files")
        got = {r["business_name"]: r["is_direct_mapping"] for r in read(out, "sttm_field_mappings.csv")}
        self.assertEqual(got, {"Order Id": "True", "Net": "False", "Region": ""})

    def test_tabs_with_the_same_first_word_keep_their_own_sql_files(self):
        out = self.run_workbook({"Sales daily": [["Report Name", "SQL"], ["Totals", "select id from acme.a"]],
                                 "Sales monthly": [["Report Name", "SQL"], ["Totals", "select id from acme.b"]]})
        files = sorted((out / "report_sql").glob("*/*.sql"))
        self.assertEqual(len(files), 2, files)
        self.assertEqual(sorted(f.read_text(encoding="utf-8") for f in files),
                         ["select id from acme.a", "select id from acme.b"])


if __name__ == "__main__":
    unittest.main()
