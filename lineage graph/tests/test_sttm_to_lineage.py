"""sttm_to_lineage: extract folders in, builder input folders out, and the whole chain on an invented workbook."""
from __future__ import annotations

import contextlib
import csv
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HAVE_DEPS = all(importlib.util.find_spec(m) for m in ("openpyxl", "sqlglot"))


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


conv = load("sttm_to_lineage_under_test", "sttm-extract/sttm_to_lineage.py")
bl = load("build_lineage_for_sttm_test", "build_lineage.py")

REPORT_HEAD = ["tab", "report_seq", "report_name", "sql_status"]
TABLE_HEAD = ["tab", "report_seq", "report_name", "table", "alias"]
COL_HEAD = ["tab", "report_seq", "report_name", "ordinal", "report_label", "expression", "is_passthrough",
            "source_columns", "source_tables", "aggregations", "unresolved"]
MAP_HEAD = ["tab", "package", "excel_row", "business_name", "source_field", "transformation",
            "is_direct_mapping", "data_type", "table_name"]
WIDE_HEAD = ["tab", "package", "table_name", "field_name", "ordinal"]


def put(folder, name, head, rows):
    with open(os.path.join(folder, name), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f); w.writerow(head); w.writerows(rows)


def get(folder, name):
    with open(os.path.join(folder, name), encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def col(tab, seq, name, n, label, refs, expr="x"):
    return [tab, seq, name, n, label, expr, "False", refs, "", "", "False"]


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name
        self.src = os.path.join(self.tmp, "extract")
        self.out = os.path.join(self.tmp, "lineage")
        os.makedirs(self.src)

    def run_conv(self, *extra, src=None):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            conv.main(["--sttm", src or self.src, "--out", self.out, *extra])
        return buf.getvalue()

    def nodes(self):
        return {r["id"]: r for r in get(self.out, "nodes.csv")}

    def edges(self):
        return {(r["source"], r["target"], r["type"]): r for r in get(self.out, "edges.csv")}


class ReportTest(Case):
    def reports(self, rows):
        put(self.src, "sttm_reports.csv", REPORT_HEAD, rows)

    def test_repeated_names_on_a_tab_get_their_seq_and_stay_apart(self):
        self.reports([["Sales", 1, "Orders", "ok"], ["Sales", 2, "orders", "ok"], ["Sales", 3, "Totals", "ok"],
                      ["Ops", 1, "Orders", "ok"]])
        put(self.src, "sttm_report_tables.csv", TABLE_HEAD,
            [["Sales", 1, "Orders", "acme.a", "a"], ["Sales", 2, "orders", "acme.b", "b"]])
        self.run_conv()
        self.assertEqual(sorted(self.nodes()), sorted(
            ["report:Sales:Orders #1", "report:Sales:orders #2", "report:Sales:Totals", "report:Ops:Orders",
             "acme.a", "acme.b"]))
        self.assertIn(("acme.a", "report:Sales:Orders #1", "report_uses"), self.edges())
        self.assertIn(("acme.b", "report:Sales:orders #2", "report_uses"), self.edges())
        n = self.nodes()["report:Sales:orders #2"]
        self.assertEqual((n["type"], n["tab"], n["sql_status"], n["report_seq"]), ("report", "Sales", "ok", "2"))

    def test_one_edge_per_table_and_report_even_with_several_aliases(self):
        self.reports([["Sales", 1, "R", "ok"]])
        put(self.src, "sttm_report_tables.csv", TABLE_HEAD,
            [["Sales", 1, "R", '"Acme"."Orders"', "o1"], ["Sales", 1, "R", "acme.orders", "o2"]])
        self.run_conv()
        self.assertEqual(len(self.edges()), 1)
        self.assertEqual(self.edges()[("acme.orders", "report:Sales:R", "report_uses")]["certainty"], "report SQL")

    def test_partial_report_is_a_lead_and_has_no_column_rows(self):
        self.reports([["Sales", 1, "Cut", "truncated"], ["Sales", 2, "Bad", "parse_error"]])
        put(self.src, "sttm_report_tables.csv", TABLE_HEAD, [["Sales", 1, "Cut", "acme.c", ""]])
        put(self.src, "sttm_report_columns.csv", COL_HEAD,
            [col("Sales", 1, "Cut", 1, "cust", "acme.c.cust_id"), col("Sales", 2, "Bad", 1, "r", "acme.c.region")])
        out = self.run_conv()
        self.assertEqual(self.edges()[("acme.c", "report:Sales:Cut", "report_uses")]["certainty"],
                         "report SQL (partial, not verified)")
        self.assertEqual(get(self.out, "column_lineage.csv"), [])
        self.assertIn("skipped: 2 report columns skipped: report SQL not fully parsed", out)

    def test_unresolved_refs_are_dropped_and_counted(self):
        self.reports([["Sales", 1, "R", "ok"]])
        put(self.src, "sttm_report_columns.csv", COL_HEAD, [
            col("Sales", 1, "R", 1, "a", "Acme.Orders.ID; ?x.y; (pseudo-column) ROWNUM; lonely"),
            col("Sales", 1, "R", 2, "b", "?z"),
            col("Sales", 1, "R", 3, "c", "acme.orders.ID; acme.orders.id; acme.pay.amt"),
        ])
        out = self.run_conv()
        rows = get(self.out, "column_lineage.csv")
        self.assertEqual([(r["target_column"], r["source_refs"], r["via"]) for r in rows],
                         [("a", "acme.orders.id", "report SQL"), ("c", "acme.orders.id;acme.pay.amt", "report SQL")])
        self.assertIn("skipped: 3 unresolved or pseudo-column refs dropped", out)
        self.assertIn("skipped: 1 refs with no table dropped", out)
        self.assertIn("skipped: 1 report columns skipped: no resolved refs left", out)

    def test_three_part_names_keep_two_parts_and_bare_names_are_counted(self):
        self.reports([["Sales", 1, "R", "ok"]])
        put(self.src, "sttm_report_tables.csv", TABLE_HEAD,
            [["Sales", 1, "R", "dw.Acme.Orders", ""], ["Sales", 1, "R", "Items", ""]])
        out = self.run_conv()
        self.assertIn("acme.orders", self.nodes())
        self.assertIn("items", self.nodes())
        self.assertIn("1 bare table name(s)", out)

    def test_default_schema_goes_on_bare_names_only(self):
        self.reports([["Sales", 1, "R", "ok"]])
        put(self.src, "sttm_report_tables.csv", TABLE_HEAD,
            [["Sales", 1, "R", "Items", ""], ["Sales", 1, "R", "acme.orders", ""]])
        put(self.src, "sttm_report_columns.csv", COL_HEAD, [col("Sales", 1, "R", 1, "n", "Items.name")])
        out = self.run_conv("--default-schema", "Warehouse.")
        self.assertEqual(sorted(k for k in self.nodes() if "." in k), ["acme.orders", "warehouse.items"])
        self.assertEqual(get(self.out, "column_lineage.csv")[0]["source_refs"], "warehouse.items.name")
        self.assertNotIn("bare", out)

    def test_evidence_names_the_file_only_and_never_holds_the_separator(self):
        self.reports([["Sales | North", 1, "R", "ok"]])
        put(self.src, "sttm_report_tables.csv", TABLE_HEAD, [["Sales | North", 1, "R", "acme.a", ""]])
        with open(os.path.join(self.src, "sttm_extract_summary.json"), "w") as f:
            json.dump({"workbook": "C:\\secret\\folder\\acme sttm.xlsx"}, f)
        self.run_conv()
        ev = get(self.out, "edges.csv")[0]["evidence"]
        self.assertEqual(ev, "acme sttm.xlsx, tab Sales / North, report 1")
        self.assertNotIn("secret", ev)

    def test_stale_extract_and_wrong_folders_exit_with_a_message(self):
        put(self.src, "sttm_reports.csv", ["tab", "report_name", "sql_status"], [["Sales", "R", "ok"]])
        with self.assertRaises(SystemExit) as cm:
            self.run_conv()
        self.assertIn("re-run the extractor", str(cm.exception))
        empty = os.path.join(self.tmp, "empty"); os.makedirs(empty)
        with self.assertRaises(SystemExit) as cm:
            self.run_conv(src=empty)
        self.assertIn("none of", str(cm.exception))

    def test_stale_per_report_rows_that_name_another_report_are_skipped(self):
        self.reports([["Sales", 1, "R", "ok"]])
        put(self.src, "sttm_report_tables.csv", TABLE_HEAD, [["Sales", 1, "Other", "acme.a", ""]])
        out = self.run_conv()
        self.assertEqual(self.edges(), {})
        self.assertIn("stale extract", out)


class MappingTest(Case):
    def test_messy_cells_are_skipped_not_guessed(self):
        put(self.src, "sttm_field_mappings.csv", MAP_HEAD, [
            ["Sales", "Pkg", 2, "Order id", "order_id", "Direct mapping", "True", "int", "acme.Orders"],
            ["Sales", "Pkg", 3, "Amount", "amt, tax;\n fee", "a+b", "False", "", '"acme"."pay"'],
            ["Sales", "Pkg", 4, "Name", "Cust Name (see note)", "", "True", "", "acme.cust"],
            ["Sales", "Pkg", 5, "Region", "region", "", "True", "", "see the CRM team"],
            ["Sales", "Pkg", 6, "Notes", "n", "", "True", "", ""],
            ["Sales", "", 7, "Plain", "x.y", "", "True", "", "acme.zed"],
            ["Sales", "Pkg", 8, "", "id", "", "True", "", "acme.nobiz"],
        ])
        out = self.run_conv()
        n = self.nodes()
        self.assertEqual(n["pkg:Pkg"]["type"], "report_package")
        self.assertEqual(n["pkg:Sales"]["type"], "report_package")
        self.assertNotIn("see the CRM team", "".join(n))
        e = self.edges()
        self.assertEqual(e[("acme.orders", "pkg:Pkg", "package_uses")]["certainty"], "mapping workbook (not verified)")
        self.assertEqual(e[("acme.orders", "pkg:Pkg", "package_uses")]["evidence"], "extract extract, tab Sales, row 2")
        self.assertIn(("acme.cust", "pkg:Pkg", "package_uses"), e)    # valid table, no valid field: edge only
        self.assertIn(("acme.zed", "pkg:Sales", "package_uses"), e)   # empty package -> tab name
        rows = {r["target_column"]: r for r in get(self.out, "column_lineage.csv")}
        self.assertEqual(sorted(rows), ["Amount", "Order id"])
        self.assertEqual(rows["Amount"]["source_refs"], "acme.pay.amt;acme.pay.tax;acme.pay.fee")
        self.assertEqual(rows["Amount"]["expression"], "a+b")
        self.assertEqual(rows["Order id"]["via"], "mapping workbook (not verified)")
        self.assertIn("skipped: 1 mapping rows with no table name", out)
        self.assertIn("skipped: 1 mapping rows whose table name is not a plain identifier", out)
        self.assertIn("skipped: 2 source_field cells with a piece that is not a plain identifier (no refs, edge kept)", out)
        self.assertIn("skipped: 1 mapping rows with no business name (edge kept)", out)

    def test_wide_tab_gives_inventory_nodes_and_package_edges(self):
        put(self.src, "sttm_table_fields.csv", WIDE_HEAD, [
            ["Inv", "", "acme.orders", "Order_ID", 1], ["Inv", "", "acme.orders", "order_id", 2],
            ["Inv", "", "acme.orders", "amount", 3], ["Inv", "Pkg", "acme.pay", "amt", 1],
            ["Inv", "", "Notes about things", "x", 1],
        ])
        out = self.run_conv()
        cols = get(self.out, "columns.csv")
        label = "mapping workbook (not verified)"
        self.assertEqual([(c["table_id"], c["name"], c["known_from"]) for c in cols],
                         [("acme.orders", "Order_ID", label), ("acme.orders", "amount", label), ("acme.pay", "amt", label)])
        self.assertEqual(sorted(self.edges()), [("acme.pay", "pkg:Pkg", "package_uses")])
        self.assertEqual(self.nodes()["acme.orders"]["type"], "table")
        self.assertIn("skipped: 1 wide-tab cells whose table name is not a plain identifier", out)


class NamesTest(Case):
    def test_whitespace_in_names_is_collapsed_everywhere_and_ids_match(self):
        put(self.src, "sttm_reports.csv", REPORT_HEAD, [["Sales  Reports ", 1, " Q1   Sales ", "ok"]])
        put(self.src, "sttm_report_tables.csv", TABLE_HEAD, [["Sales  Reports ", 1, " Q1   Sales ", "acme.a", ""]])
        put(self.src, "sttm_report_columns.csv", COL_HEAD, [col("Sales  Reports ", 1, " Q1   Sales ", 1, "x", "acme.a.c")])
        put(self.src, "sttm_field_mappings.csv", MAP_HEAD,
            [["Tab  One", " My   Pkg ", 2, "Biz  name", "f", "", "True", "", "acme.a"],
             ["Tab  One", "", 3, "Other", "g", "", "True", "", "acme.a"]])
        self.run_conv()
        ids = set(self.nodes())
        self.assertIn("report:Sales Reports:Q1 Sales", ids)
        self.assertIn("pkg:My Pkg", ids)
        self.assertIn("pkg:Tab One", ids)
        ends = {x for k in self.edges() for x in k[:2]} | {r["target_table"] for r in get(self.out, "column_lineage.csv")}
        self.assertLessEqual(ends - {"acme.a"}, ids)
        self.assertEqual(self.nodes()["pkg:My Pkg"]["tab"], "Tab One")

    def test_every_pipe_in_evidence_is_replaced(self):
        put(self.src, "sttm_reports.csv", REPORT_HEAD, [["A|B", 1, "R", "ok"], ["A |B", 2, "S", "ok"]])
        put(self.src, "sttm_report_tables.csv", TABLE_HEAD, [["A|B", 1, "R", "acme.a", ""], ["A |B", 2, "S", "acme.a", ""]])
        self.run_conv()
        for r in get(self.out, "edges.csv"):
            for item in r["evidence"].split(" | "):
                self.assertNotIn("|", item)
        self.assertEqual(len(get(self.out, "edges.csv")), 2)

    def test_report_ids_stay_unique_when_a_name_ends_in_a_seq_suffix(self):
        put(self.src, "sttm_reports.csv", REPORT_HEAD,
            [["T", 1, "Orders", "ok"], ["T", 2, "Orders", "ok"], ["T", 3, "Orders #2", "ok"]])
        self.run_conv()
        reports = [r for r in get(self.out, "nodes.csv") if r["type"] == "report"]
        self.assertEqual(len(reports), 3)
        self.assertEqual(len({r["id"] for r in reports}), 3)

    def test_same_tab_and_name_from_two_folders_is_skipped_and_the_message_is_accurate(self):
        other = os.path.join(self.tmp, "extract2"); os.makedirs(other)
        for d in (self.src, other):
            put(d, "sttm_reports.csv", REPORT_HEAD, [["T", 1, "Orders", "ok"]])
            put(d, "sttm_report_tables.csv", TABLE_HEAD, [["T", 1, "Orders", "acme.a", ""]])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            conv.main(["--sttm", self.src, "--sttm", other, "--out", self.out])
        self.assertIn("1 reports skipped: the same tab and report name came from another --sttm folder", buf.getvalue())
        self.assertNotIn("missing from sttm_reports", buf.getvalue())
        self.assertIn("skipped reports (same tab and name in two --sttm folders; the first folder wins): report:T:Orders", buf.getvalue())
        self.assertEqual(len(self.edges()), 1)

    def test_many_duplicate_reports_are_named_by_the_first_few_plus_a_count(self):
        other = os.path.join(self.tmp, "extract2"); os.makedirs(other)
        rows = [["T", i, f"R{i}", "ok"] for i in range(1, 6)]
        for d in (self.src, other):
            put(d, "sttm_reports.csv", REPORT_HEAD, rows)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            conv.main(["--sttm", self.src, "--sttm", other, "--out", self.out])
        self.assertIn("report:T:R1, report:T:R2, report:T:R3 and 2 more", buf.getvalue())

    def test_inventory_is_not_repeated_across_folders(self):
        other = os.path.join(self.tmp, "extract2"); os.makedirs(other)
        for d in (self.src, other):
            put(d, "sttm_table_fields.csv", WIDE_HEAD, [["Inv", "", "acme.orders", "Order_ID", 1]])
        with contextlib.redirect_stdout(io.StringIO()):
            conv.main(["--sttm", self.src, "--sttm", other, "--out", self.out])
        self.assertEqual(len(get(self.out, "columns.csv")), 1)


class NotAnalysedTest(Case):
    def test_reasons_are_counted_and_stored_on_the_report(self):
        put(self.src, "sttm_reports.csv", REPORT_HEAD + ["not_analysed"],
            [["T", 1, "A", "ok", ""], ["T", 2, "B", "ok", "2 statements, 1 ignored; SELECT *"], ["T", 3, "C", "ok", "SELECT *"]])
        out = self.run_conv()
        self.assertEqual(self.nodes()["report:T:B"]["not_analysed"], "2 statements, 1 ignored; SELECT *")
        self.assertEqual(self.nodes()["report:T:A"]["not_analysed"], "")
        self.assertIn("reports not fully analysed, by reason: 2 statements, 1 ignored: 1, SELECT *: 2", out)
        self.assertNotIn("no not_analysed column", out)

    def test_older_extract_without_the_column_still_works_and_says_so_once(self):
        put(self.src, "sttm_reports.csv", REPORT_HEAD, [["T", 1, "A", "ok"], ["T", 2, "B", "ok"]])
        out = self.run_conv()
        self.assertEqual(out.count("has no not_analysed column"), 1)
        self.assertNotIn("reports not fully analysed", out)


class WorkbookCellsTest(Case):
    def test_function_call_in_source_field_gives_no_refs_but_keeps_the_edge(self):
        put(self.src, "sttm_field_mappings.csv", MAP_HEAD, [
            ["T", "P", 2, "Full name", "concat(a, b, c)", "concat", "False", "", "acme.cust"],
            ["T", "P", 3, "Mixed", "a, b c", "", "False", "", "acme.cust"],
            ["T", "P", 4, "Good", "a, b", "", "False", "", "acme.cust"]])
        out = self.run_conv()
        self.assertEqual([r["target_column"] for r in get(self.out, "column_lineage.csv")], ["Good"])
        self.assertIn(("acme.cust", "pkg:P", "package_uses"), self.edges())
        self.assertIn("skipped: 2 source_field cells with a piece", out)

    def test_placeholder_source_field_gives_no_ref_but_keeps_the_edge(self):
        put(self.src, "sttm_field_mappings.csv", MAP_HEAD, [
            ["T", "P", 2, "a", "TBD", "", "False", "", "acme.cust"], ["T", "P", 3, "b", "n/a", "", "False", "", "acme.cust"],
            ["T", "P", 4, "c", "id, None", "", "False", "", "acme.cust"], ["T", "P", 5, "d", "id", "", "False", "", "acme.cust"]])
        out = self.run_conv()
        self.assertEqual([r["target_column"] for r in get(self.out, "column_lineage.csv")], ["d"])
        self.assertIn(("acme.cust", "pkg:P", "package_uses"), self.edges())
        self.assertIn("skipped: 3 source_field cells that are placeholders (no refs, edge kept)", out)

    def test_wide_field_names_must_be_plain_identifiers(self):
        put(self.src, "sttm_table_fields.csv", WIDE_HEAD, [
            ["W", "", "acme.a", "id", 1], ["W", "", "acme.a", "tax#", 2], ["W", "", "acme.a", "amt$", 3],
            ["W", "", "acme.a", "Order ID", 4]])
        out = self.run_conv()
        self.assertEqual([c["name"] for c in get(self.out, "columns.csv")], ["id", "tax#", "amt$"])
        self.assertIn("skipped: 1 wide-tab field names that are not plain identifiers", out)

    def test_a_wide_tab_that_is_mostly_prose_is_skipped_and_named(self):
        put(self.src, "sttm_table_fields.csv", WIDE_HEAD, [
            ["Notes", "", "acme.a", "see the finance team", 1], ["Notes", "", "acme.a", "to be confirmed", 2],
            ["Notes", "", "acme.a", "ok", 3], ["Real", "", "acme.b", "id", 1]])
        out = self.run_conv()
        self.assertEqual(sorted(self.nodes()), ["acme.b"])
        self.assertIn('wide tabs skipped as not a table list ("Notes": 2 of 3 cells are not identifiers)', out)

    def test_placeholder_table_names_are_skipped_in_both_layouts(self):
        put(self.src, "sttm_table_fields.csv", WIDE_HEAD, [["W", "", "TBD", "id", 1], ["W", "", "n/a", "id", 1]])
        put(self.src, "sttm_field_mappings.csv", MAP_HEAD, [["T", "P", 2, "x", "f", "", "True", "", "Unknown"]])
        out = self.run_conv()
        self.assertEqual([k for k in self.nodes() if k != "pkg:P"], [])
        self.assertIn("skipped: 2 wide-tab cells whose table name is a placeholder", out)
        self.assertIn("skipped: 1 mapping rows whose table name is a placeholder", out)

    def test_tables_only_the_workbook_vouches_for_are_marked(self):
        put(self.src, "sttm_reports.csv", REPORT_HEAD, [["T", 1, "R", "ok"]])
        put(self.src, "sttm_report_tables.csv", TABLE_HEAD, [["T", 1, "R", "acme.both", ""]])
        put(self.src, "sttm_field_mappings.csv", MAP_HEAD, [["T", "P", 2, "x", "f", "", "True", "", "acme.both"],
                                                           ["T", "P", 3, "y", "g", "", "True", "", "acme.only"]])
        self.run_conv()
        n = self.nodes()
        self.assertEqual(n["acme.only"]["known_from"], "mapping workbook (not verified)")
        self.assertEqual(n["acme.both"]["known_from"], "")


@unittest.skipUnless(HAVE_DEPS, "needs openpyxl and sqlglot")
class EndToEndTest(Case):
    def test_workbook_to_graph_with_a_catalog_folder_first(self):
        import openpyxl
        wb = openpyxl.Workbook()
        q = wb.active; q.title = "Sales Reports"
        q.append(["Report Name", "Backend SQL"])
        q.append(["Orders", "select o.order_id, p.amount as total from acme.orders o join acme.payments p on p.order_id = o.order_id"])
        q.append(["Orders", "select c.customer_id as cust, c.region from acme.customers c join acme.regions r on (c.region = "])
        m = wb.create_sheet("Sales Package")
        m.append(["Field Name (Business)", "Source Field", "Transformation Logic", "Data Type", "Table Name"])
        m.append(["Order id", "order_id", "Direct mapping", "int", "acme.orders"])
        wbpath = os.path.join(self.tmp, "acme_sttm.xlsx")
        wb.save(wbpath)

        ext = load("extract_sttm_for_e2e", "sttm-extract/extract_sttm.py")
        cfgp = os.path.join(self.tmp, "sttm.json")
        with open(cfgp, "w") as f:
            json.dump({"tab_to_package": {"Sales Package": "Sales"}}, f)
        with contextlib.redirect_stdout(io.StringIO()):
            ext.main(["--workbook", wbpath, "--out-dir", self.src, "--config", cfgp, "--no-sql-files"])
        out = self.run_conv()
        self.assertIn("skipped:", out)

        cat = os.path.join(self.tmp, "catalog"); os.makedirs(cat)
        put(cat, "nodes.csv", ["id", "type", "label"], [["acme.orders", "view", "orders"]])
        put(cat, "edges.csv", ["source", "target", "type", "certainty", "evidence"], [])
        graph = os.path.join(self.tmp, "graph")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            bl.main(["build", "--in", cat, "--in", self.out, "--out", graph, "--config", str(ROOT / "lineage.json")])
        self.assertNotIn("edge endpoints have no node row", err.getvalue())
        # the converter calls acme.orders a table; the catalog folder, listed first, wins and the builder says so
        self.assertIn("acme.orders (view kept, table ignored)", err.getvalue())
        with open(os.path.join(graph, "lineage_graph.json"), encoding="utf-8") as f:
            doc = json.load(f)
        nodes = {n["id"]: n for n in doc["nodes"]}
        self.assertEqual(nodes["acme.orders"]["type"], "view")
        self.assertEqual(len([n for n in doc["nodes"] if n["id"] == "acme.orders"]), 1)
        self.assertIn("report:Sales Reports:Orders #1", nodes)
        rows = [r for r in doc["column_lineage"] if r["target_table"] == "report:Sales Reports:Orders #1"]
        self.assertEqual(sorted((r["target_column"], r["source_refs"], r["via"]) for r in rows),
                         [("order_id", "acme.orders.order_id", "report SQL"),
                          ("total", "acme.payments.amount", "report SQL")])
        cut = [e for e in doc["edges"] if e["target"] == "report:Sales Reports:Orders #2"]
        self.assertEqual({e["certainty"] for e in cut}, {"report SQL (partial, not verified)"})
        self.assertEqual([r for r in doc["column_lineage"] if r["target_table"].endswith("#2")], [])
        pk = [e for e in doc["edges"] if e["type"] == "package_uses"]
        self.assertEqual([(e["source"], e["target"], e["certainty"]) for e in pk],
                         [("acme.orders", "pkg:Sales", "mapping workbook (not verified)")])


if __name__ == "__main__":
    unittest.main()
