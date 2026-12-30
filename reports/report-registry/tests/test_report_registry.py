"""report-registry: polling deadline, boolean filters, typed Excel export, export names, lazy registry.

Databricks, mcp and anyio are replaced by fakes; nothing here touches the network.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import enum
import importlib
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(SERVER_DIR))
import report_core as rc  # noqa: E402

HAVE_OPENPYXL = importlib.util.find_spec("openpyxl") is not None


class StatementState(enum.Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELED = "CANCELED"


@dataclass
class StatementParameterListItem:
    name: str
    value: str | None = None
    type: str | None = None


def fake_sdk_modules() -> dict:
    sql = types.ModuleType("databricks.sdk.service.sql")
    sql.StatementState = StatementState
    sql.StatementParameterListItem = StatementParameterListItem
    sql.Disposition = NS(INLINE="INLINE")
    sql.Format = NS(JSON_ARRAY="JSON_ARRAY")
    mods = {name: types.ModuleType(name) for name in ("databricks", "databricks.sdk", "databricks.sdk.service")}
    mods["databricks.sdk.service.sql"] = sql
    return mods


class FakeStatements:
    """statement_execution: answers with `states` in turn, then the result."""

    def __init__(self, columns: list[tuple[str, str]], rows: list[list], states=("SUCCEEDED",), max_polls=50):
        self.columns, self.rows, self.states = columns, rows, list(states)
        self.calls, self.cancelled, self.polls, self.max_polls = [], [], 0, max_polls

    def _resp(self):
        state = StatementState[self.states[min(self.polls, len(self.states) - 1)]]
        return NS(statement_id="stmt-1", status=NS(state=state, error=None),
                  manifest=NS(schema=NS(columns=[NS(name=n, type_name=NS(value=t)) for n, t in self.columns]),
                              total_row_count=len(self.rows)),
                  result=NS(data_array=self.rows, next_chunk_index=None))

    def execute_statement(self, **kw):
        self.calls.append(kw)
        return self._resp()

    def get_statement(self, statement_id):
        self.polls += 1
        if self.polls > self.max_polls:
            raise AssertionError(f"polled {self.max_polls} times with no deadline")
        return self._resp()

    def cancel_execution(self, statement_id):
        self.cancelled.append(statement_id)


DECLARED = [("id", "INT"), ("active", "BOOLEAN"), ("country", "STRING"), ("qty", "INT")]
ROW = ["1", "true", "JP", "2"]


class Case(unittest.TestCase):
    declared = DECLARED

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.registry = self.dir / "reports.json"
        self.registry.write_text(json.dumps({
            "output_catalog": "cat", "output_schema": "sch", "output_prefix": "", "access_contact": "the data team",
            "reports": [{
                "id": "RPT-001", "name": "Orders", "output": "orders", "source_views": [], "notes": "",
                "status": "certified", "runnable": True, "missing_columns": [], "parameters": [],
                "columns": [{"name": n, "type": t, "label": n} for n, t in self.declared],
                "approved_filters": [{"filter_id": f"RPT-001.{n}", "column": n, "operators": ["=", "IN"],
                                      "data_type": t, "allowed": [], "source": "test"}
                                     for n, t in (("active", "BOOLEAN"), ("country", "STRING"), ("qty", "INT"))],
            }],
        }), encoding="utf-8")
        patcher = mock.patch.dict(sys.modules, fake_sdk_modules())
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def service(self, sx: FakeStatements, **settings) -> rc.ReportRegistry:
        s = rc.Settings(registry=str(self.registry), warehouse_id="wh", export_dir=str(self.dir / "exports"),
                        **settings)
        return rc.ReportRegistry(s, client=NS(statement_execution=sx))


class PollingDeadlineTest(Case):
    def test_running_statement_is_cancelled_at_the_deadline(self):
        sx = FakeStatements(DECLARED, [], states=("RUNNING",))
        svc = self.service(sx, query_timeout=30)
        clock = [1000.0]
        with mock.patch.object(rc.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(rc.time, "sleep", side_effect=lambda s: clock.__setitem__(0, clock[0] + s)):
            with self.assertRaises(rc.ReportError) as ctx:
                svc.run_report("RPT-001")
        self.assertIn("cancelled", str(ctx.exception))
        self.assertEqual(sx.cancelled, ["stmt-1"])
        self.assertLessEqual(sx.polls, 30 // rc.POLL_SECONDS + 1)

    def test_statement_that_finishes_in_time_returns_rows(self):
        sx = FakeStatements(DECLARED, [ROW], states=("RUNNING", "RUNNING", "SUCCEEDED"))
        with mock.patch.object(rc.time, "sleep"):
            r = self.service(sx).run_report("RPT-001")
        self.assertEqual(r.rows, [ROW])
        self.assertEqual(sx.cancelled, [])


class BooleanFilterTest(Case):
    def params(self, filters: dict) -> dict:
        sx = FakeStatements(DECLARED, [])
        self.service(sx).run_report("RPT-001", filters)
        return {p.name: p.value for p in sx.calls[0]["parameters"]}

    def test_boolean_is_sent_as_spark_writes_it(self):
        self.assertEqual(self.params({"active": True}), {"p0": "true"})
        self.assertEqual(self.params({"active": [True, False]}), {"p0_0": "true", "p0_1": "false"})

    def test_other_values_are_unchanged(self):
        self.assertEqual(self.params({"country": "Japan", "qty": 3}), {"p0": "Japan", "p1": "3"})


@unittest.skipUnless(HAVE_OPENPYXL, "needs openpyxl")
class ExcelTypesTest(Case):
    declared = [("id", "LONG"), ("amount", "DECIMAL"), ("ratio", "DOUBLE"), ("code", "STRING")]

    def test_numbers_are_written_as_numbers(self):
        import openpyxl
        sx = FakeStatements([("id", "LONG"), ("amount", "DECIMAL"), ("ratio", "DOUBLE"), ("code", "STRING")],
                            [["1", "12.50", "0.25", "007"], [None, None, "NaN", None]])
        out = self.service(sx).export_report("RPT-001", fmt="xlsx")
        ws = openpyxl.load_workbook(out["path"]).worksheets[0]
        row = [c.value for c in ws[2]]
        self.assertEqual(row[:3], [1, 12.5, 0.25])
        self.assertEqual([ws.cell(2, i).data_type for i in (1, 2, 3)], ["n", "n", "n"])
        self.assertEqual(row[3], "007")
        self.assertEqual(ws.cell(3, 3).value, "NaN")


class ExportNameTest(Case):
    def test_two_exports_in_the_same_second_do_not_overwrite(self):
        fixed = dt.datetime(2026, 12, 15, 9, 30, 0)
        sx = FakeStatements(DECLARED, [ROW])
        svc = self.service(sx)
        with mock.patch.object(rc, "dt", NS(datetime=NS(now=lambda: fixed))):
            first = svc.export_report("RPT-001", fmt="csv")["path"]
            second = svc.export_report("RPT-001", fmt="csv")["path"]
        self.assertNotEqual(first, second)
        self.assertTrue(Path(first).is_file() and Path(second).is_file())


class DeclaredColumnsTest(Case):
    """A certified report returns its declared columns, in order, or it is refused."""

    def run_all(self, sx, **kw):
        return self.service(sx).run_report("RPT-001", **kw)

    def test_omitted_columns_select_declared_set(self):
        sx = FakeStatements(DECLARED, [])
        self.run_all(sx, columns=None)
        sql = sx.calls[0]["statement"]
        self.assertNotIn("SELECT *", sql)
        for name, _t in DECLARED:
            self.assertIn(f"`{name}`", sql)

    def test_extra_returned_column_refused(self):
        sx = FakeStatements(DECLARED + [("extra_col", "STRING")], [["1", "true", "JP", "2", "x"]])
        with self.assertRaises(rc.ReportError) as ctx:
            self.run_all(sx)
        self.assertIn("extra_col", str(ctx.exception))
        with self.assertRaises(rc.ReportError) as ctx:
            self.service(sx).export_report("RPT-001", fmt="csv")
        self.assertIn("extra_col", str(ctx.exception))
        exports = self.dir / "exports"
        self.assertEqual(list(exports.iterdir()) if exports.exists() else [], [])

    def test_reordered_columns_refused(self):
        sx = FakeStatements([DECLARED[1], DECLARED[0]] + DECLARED[2:], [])
        with self.assertRaises(rc.ReportError):
            self.run_all(sx)
        sx = FakeStatements([("ID", "INT")] + DECLARED[1:], [])
        self.assertEqual(self.run_all(sx).columns[0], "ID")

    def test_declared_type_mismatch_refused(self):
        sx = FakeStatements([("id", "STRING")] + DECLARED[1:], [])
        with self.assertRaises(rc.ReportError) as ctx:
            self.run_all(sx)
        self.assertIn("STRING", str(ctx.exception))
        sx = FakeStatements(DECLARED, [])
        with mock.patch.object(rc.ReportRegistry, "_execute",
                               return_value=([n for n, _t in DECLARED], [], 0, [])):
            self.assertEqual(self.run_all(sx).rows, [])

    def test_type_synonyms_accepted(self):
        for decl, got in (("BIGINT", "LONG"), ("INTEGER", "INT"), ("BOOL", "BOOLEAN"),
                          ("NUMERIC(10,2)", "DECIMAL"), ("REAL", "FLOAT")):
            with self.subTest(decl=decl, got=got):
                self.registry.write_text(json.dumps({
                    "output_catalog": "cat", "output_schema": "sch", "output_prefix": "", "reports": [{
                        "id": "RPT-001", "name": "Orders", "output": "orders", "source_views": [], "notes": "",
                        "status": "certified", "runnable": True, "missing_columns": [], "parameters": [],
                        "columns": [{"name": "c", "type": decl, "label": "c"}], "approved_filters": []}]}),
                    encoding="utf-8")
                sx = FakeStatements([("c", got)], [])
                self.assertEqual(self.run_all(sx).columns, ["c"])

    def declare(self, columns):
        self.registry.write_text(json.dumps({
            "output_catalog": "cat", "output_schema": "sch", "output_prefix": "", "reports": [{
                "id": "RPT-001", "name": "Orders", "output": "orders", "source_views": [], "notes": "",
                "status": "certified", "runnable": True, "missing_columns": [], "parameters": [],
                "columns": columns, "approved_filters": []}]}), encoding="utf-8")

    def test_neighbouring_types_are_not_aliases(self):
        for decl, got in (("DECIMAL(18,2)", "DOUBLE"), ("INT", "BIGINT"), ("DOUBLE", "FLOAT"),
                          ("TIMESTAMP", "TIMESTAMP_NTZ"), ("DATE", "TIMESTAMP"),
                          ("VARCHAR(20)", "STRING"), ("CHAR(2)", "STRING"), ("TIMESTAMP", "DATETIME")):
            with self.subTest(decl=decl, got=got):
                self.declare([{"name": "c", "type": decl, "label": "c"}])
                with self.assertRaises(rc.ReportError):
                    self.run_all(FakeStatements([("c", got)], []))

    def test_columns_differing_only_by_case_are_each_checked(self):
        self.declare([{"name": "id", "type": "INT", "label": "A"}, {"name": "ID", "type": "STRING", "label": "B"}])
        with self.assertRaises(rc.ReportError):
            self.run_all(FakeStatements([("id", "STRING"), ("ID", "STRING")], []))
        self.assertEqual(self.run_all(FakeStatements([("id", "INT"), ("ID", "STRING")], [])).columns, ["id", "ID"])

    def test_no_named_declared_column_is_refused_before_any_sql(self):
        """No named column leaves nothing to select: refused before any SQL."""
        self.declare([{"type": "INT"}])
        sx = FakeStatements([], [])
        with self.assertRaisesRegex(rc.ReportError, "resolves to no columns"):
            self.run_all(sx)
        self.assertEqual(sx.calls, [])

    def test_nameless_declared_column_beside_a_named_one_is_skipped(self):
        """Regression: at 15a6e0f a nameless entry beside a named one was skipped and the named column ran."""
        self.declare([{"name": "a", "type": "INT"}, {"type": "INT"}])
        r = self.run_all(FakeStatements([("a", "INT")], [["1"]]))
        self.assertEqual((r.columns, r.rows, r.basis), (["a"], [["1"]], "certified"))

    def test_row_width_must_match_declared_columns(self):
        for rows in ([["1", "x", "JP", "2", "extra"]], [["1", "true"]], [ROW, ROW + ["extra"]]):
            with self.subTest(rows=rows):
                sx = FakeStatements(DECLARED, rows)
                with self.assertRaises(rc.ReportError):
                    self.run_all(sx)
                with self.assertRaises(rc.ReportError):
                    self.service(sx).export_report("RPT-001", fmt="csv")
        exports = self.dir / "exports"
        self.assertEqual(list(exports.iterdir()) if exports.exists() else [], [])

    def execute_returning(self, cols, rows, types=None):
        return mock.patch.object(rc.ReportRegistry, "_execute", return_value=(cols, rows, len(rows), types or []))

    def test_rows_must_be_positional_sequences(self):
        names = [n for n, _t in DECLARED]
        for bad in ({"extra_col": "7", "b": 1, "c": 2, "d": 3}, "abcd", b"abcd", None, 5):
            with self.subTest(row=bad), self.execute_returning(names, [bad]):
                with self.assertRaises(rc.ReportError):
                    self.run_all(FakeStatements(DECLARED, []))
                with self.assertRaises(rc.ReportError):
                    self.service(FakeStatements(DECLARED, [])).export_report("RPT-001", fmt="csv")
        with self.execute_returning(names, [tuple(ROW)]):
            self.assertEqual(len(self.run_all(FakeStatements(DECLARED, [])).rows), 1)

    def test_returned_column_without_a_name_is_a_report_error(self):
        for bad in (None, "", 7):
            with self.subTest(name=bad), self.execute_returning(["id", "active", "country", "qty", bad], []):
                with self.assertRaises(rc.ReportError) as ctx:
                    self.run_all(FakeStatements(DECLARED, []))
                self.assertIn("column 5 has no name", str(ctx.exception))
        with self.execute_returning(["id", "active", "country", "qty", "extra_col", None], []):
            with self.assertRaises(rc.ReportError) as ctx:
                self.run_all(FakeStatements(DECLARED, []))
            self.assertIn("extra_col", str(ctx.exception))
            self.assertIn("column 6 has no name", str(ctx.exception))
        with self.execute_returning(["id", None, "country", "qty"], []):
            with self.assertRaises(rc.ReportError) as ctx:
                self.run_all(FakeStatements(DECLARED, []))
            self.assertIn("column 2 has no name", str(ctx.exception))

    def test_check_returned_works_with_the_four_argument_form(self):
        svc = self.service(FakeStatements(DECLARED, []))
        r = svc.reg["reports"][0]
        b = rc.report_contract.Report(r).resolve()
        self.assertIsNone(svc._check_returned(r, b, list(b.columns), None))
        with self.assertRaises(rc.ReportError):
            svc._check_returned(r, b, list(b.columns) + ["extra_col"], None)

    def declare_with(self, **fields):
        report = {"id": "RPT-001", "name": "Orders", "output": "orders", "source_views": [], "notes": "",
                  "status": "certified", "runnable": True, "missing_columns": [], "parameters": [],
                  "columns": [{"name": "id", "type": "INT", "label": "id"}], "approved_filters": []}
        report.update(fields)
        self.registry.write_text(json.dumps({"output_catalog": "cat", "output_schema": "sch",
                                             "output_prefix": "", "reports": [report]}), encoding="utf-8")

    def test_empty_parameters_object_runs_as_no_parameters(self):
        """Regression: at 15a6e0f a report with `parameters: {}` passed validation and ran; it must still run."""
        self.declare_with(parameters={})
        r = self.run_all(FakeStatements([("id", "INT")], [["101"]]))
        self.assertEqual((r.columns, r.rows, r.basis), (["id"], [["101"]], "certified"))

    def test_false_like_fields_run_as_none(self):
        """Regression: at 15a6e0f a false-like parameters, approved_filters or template meant none and the report
        ran (adversary pass db1d321 F2: approved_filters {}, F3: template false)."""
        for field_, values in (("parameters", ("", False, 0)), ("approved_filters", ({}, "", False, 0)),
                               ("template", (False, 0, "", {}, []))):
            for value in values:
                with self.subTest(field=field_, value=value):
                    self.declare_with(**{field_: value})
                    sx = FakeStatements([("id", "INT")], [["101"]])
                    r = self.run_all(sx)
                    self.assertEqual((r.columns, r.rows, r.basis), (["id"], [["101"]], "certified"))
                    self.assertEqual(r.sql, "SELECT `id` FROM cat.sch.orders")

    def test_malformed_approved_filters_are_not_read_without_a_filter(self):
        """Regression: at 15a6e0f approved_filters was read only when a filter was given, so a report with
        malformed approved_filters ran unfiltered, and a filter matching a listed object ran even when a later
        entry was not an object."""
        for value in ([1], "x", 5, {"a": 1}):
            with self.subTest(approved_filters=value):
                self.declare_with(approved_filters=value)
                r = self.run_all(FakeStatements([("id", "INT")], [["101"]]))
                self.assertEqual((r.rows, r.basis), ([["101"]], "certified"))
        self.declare_with(approved_filters=[{"filter_id": "f", "column": "id", "operators": ["="]}, 1])
        sx = FakeStatements([("id", "INT")], [["101"]])
        r = self.run_all(sx, filters={"id": 101})
        self.assertEqual((r.rows, r.basis), ([["101"]], "certified"))
        self.assertIn("WHERE CAST(`id` AS STRING) = :p0", r.sql)

    def test_omitted_columns_run_a_declared_name_with_a_space(self):
        """Regression: at 15a6e0f columns=None ran a report declaring the warehouse column `Order ID`."""
        self.declare_with(columns=[{"name": "Order ID", "type": "INT", "label": "Order ID"}])
        sx = FakeStatements([("Order ID", "INT")], [["101"]])
        r = self.service(sx).run_report("RPT-001", columns=None)
        self.assertEqual((r.columns, r.rows, r.basis), (["Order ID"], [["101"]], "certified"))
        self.assertIn("`Order ID`", r.sql)

    @unittest.expectedFailure
    def test_swapped_columns_differing_only_by_case_are_refused(self):
        """PRE-EXISTING (same at 15a6e0f): declared `id`,`ID` and a warehouse answering `ID`,`id` is certified,
        because _check_returned lowercases both sides. Brief: "the same names in a different order raise
        ReportError"; a lone `ID` for a declared `id` stays accepted."""
        self.declare_with(columns=[{"name": "id", "type": "INT", "label": "Order"},
                                   {"name": "ID", "type": "INT", "label": "Customer"}])
        with self.assertRaises(rc.ReportError):
            self.service(FakeStatements([("ID", "INT"), ("id", "INT")], [["82", "101"]])).run_report("RPT-001")

    @unittest.expectedFailure
    def test_decimal_declaration_with_inner_space_runs(self):
        """Third pass at a01e308, Task 1 F2, REGRESSION against 15a6e0f. Wanted: a column declared "DECIMAL (18,2)"
        matches a warehouse answering DECIMAL and the report runs as certified. Now: ReportError, because the
        whitespace in the declared type is not normalised before the comparison."""
        self.declare_with(columns=[{"name": "total", "type": "DECIMAL (18,2)", "label": "Total"}])
        r = self.service(FakeStatements([("total", "DECIMAL")], [["12.50"]])).run_report("RPT-001")
        self.assertEqual((r.basis, r.rows), ("certified", [["12.50"]]))

    @unittest.expectedFailure
    def test_returned_name_folding_a_german_sharp_s_is_accepted(self):
        """Third pass at a01e308, Task 1 F3, REGRESSION against 15a6e0f. Wanted: a declared STRASSE and a warehouse
        answering Straße (which upper-cases to STRASSE) is the same column and runs as certified. Now: ReportError,
        because the check compares with lower() on one side and upper() on the other."""
        self.declare_with(columns=[{"name": "STRASSE", "type": "STRING", "label": "Street"}])
        r = self.service(FakeStatements([("Straße", "STRING")], [["Hauptstraße"]])).run_report("RPT-001")
        self.assertEqual((r.basis, r.rows), ("certified", [["Hauptstraße"]]))

    def test_malformed_definition_shape_is_a_report_error(self):
        cases = ({"columns": 5}, {"columns": "id"}, {"parameters": ["x"]}, {"parameters": {"x": 1}})
        for fields in cases:
            with self.subTest(fields=fields):
                self.declare_with(**fields)
                sx = FakeStatements([("id", "INT")], [])
                with self.assertRaises(rc.ReportError) as ctx:
                    self.run_all(sx)
                with self.assertRaises(rc.ReportError):
                    self.service(sx).export_report("RPT-001", fmt="csv")
                self.assertIn("RPT-001", str(ctx.exception))
                self.assertEqual(sx.calls, [])
                self.assertFalse((self.dir / "exports").exists())
        self.declare_with(parameters=["x"])
        with self.assertRaises(rc.ReportError) as ctx:
            self.run_all(FakeStatements([("id", "INT")], []))
        self.assertIn("parameters[0] is not an object", str(ctx.exception))

    def test_malformed_approved_filters_with_a_filter_argument_is_a_report_error(self):
        """_by_column read the raw definition before the shape check ran."""
        for bad in ([1], "x", 5):
            for fmt in ("csv", "xlsx"):
                if fmt == "xlsx" and not HAVE_OPENPYXL:
                    continue
                with self.subTest(approved_filters=bad, fmt=fmt):
                    self.declare_with(approved_filters=bad)
                    sx = FakeStatements([("id", "INT")], [])
                    with self.assertRaises(rc.ReportError):
                        self.run_all(sx, filters={"id": 1})
                    with self.assertRaises(rc.ReportError):
                        self.service(sx).export_report("RPT-001", filters={"id": 1}, fmt=fmt)
                    self.assertEqual(sx.calls, [])
                    self.assertFalse((self.dir / "exports").exists())

    def test_blocked_reason_comes_first_with_a_malformed_field_and_a_filter(self):
        self.declare_with(status="blocked", runnable=False, blocked_reason="No approved source",
                          approved_filters=[1])
        with self.assertRaisesRegex(rc.ReportError, "No approved source"):
            self.run_all(FakeStatements([("id", "INT")], []), filters={"id": 1})

    def test_non_string_declared_names_run_and_empty_names_are_skipped(self):
        """Regression: at 15a6e0f a non-string name ran as its text and an empty or missing name was skipped. A
        definition with no name left is refused before any SQL."""
        for name, text in ((5, "5"), (["id"], "['id']")):
            with self.subTest(name=name):
                self.declare_with(columns=[{"name": name, "type": "INT"}])
                r = self.run_all(FakeStatements([(text, "INT")], [["1"]]))
                self.assertEqual((r.columns, r.basis), ([text], "certified"))
        for bad in ("", None):
            with self.subTest(name=bad):
                self.declare_with(columns=[{"name": bad, "type": "INT"}])
                sx = FakeStatements([("id", "INT")], [])
                with self.assertRaisesRegex(rc.ReportError, "resolves to no columns"):
                    self.run_all(sx)
                self.assertEqual(sx.calls, [])

    def test_admit_does_not_convert_a_genuine_bug_into_a_refusal(self):
        """Pins the removal of the broad except: an AttributeError out of the contract is a bug and must show."""
        sx = FakeStatements(DECLARED, [])
        with mock.patch.object(rc.report_contract.Report, "resolve", side_effect=AttributeError("bug")):
            with self.assertRaises(AttributeError):
                self.run_all(sx)
        self.assertEqual(sx.calls, [])

    def test_picked_subset_types_are_looked_up_by_exact_name(self):
        for picked, got in ((["qty", "id"], [("qty", "STRING"), ("id", "INT")]),
                            (["qty", "id"], [("qty", "INT"), ("id", "STRING")])):
            with self.subTest(got=got):
                with self.assertRaises(rc.ReportError):
                    self.run_all(FakeStatements(got, []), columns=picked)
        self.declare([{"name": "id", "type": "INT", "label": "A"}, {"name": "ID", "type": "STRING", "label": "B"}])
        self.assertEqual(self.run_all(FakeStatements([("ID", "STRING")], []), columns=["ID"]).columns, ["ID"])
        with self.assertRaises(rc.ReportError):
            self.run_all(FakeStatements([("ID", "INT")], []), columns=["ID"])
        with self.assertRaises(rc.ReportError):
            self.run_all(FakeStatements([("id", "STRING")], []), columns=["id"])

    def test_blocked_reason_still_comes_first_with_a_malformed_field(self):
        self.declare_with(status="blocked", runnable=False, blocked_reason="No approved source",
                          parameters=["x"], approved_filters=[1])
        with self.assertRaisesRegex(rc.ReportError, "No approved source"):
            self.run_all(FakeStatements([("id", "INT")], []))

    def test_returned_name_differing_only_in_case_is_accepted(self):
        """Brief, Review Focus: the warehouse may fold case; positions and types still decide."""
        r = self.run_all(FakeStatements([("ID", "INT"), ("ACTIVE", "BOOLEAN"), ("Country", "STRING"),
                                         ("QTY", "INT")], []))
        self.assertEqual(r.columns, ["ID", "ACTIVE", "Country", "QTY"])
        self.assertEqual(r.basis, "certified")

    @unittest.expectedFailure
    def test_fewer_driver_types_than_columns_are_refused(self):
        """Open gap: zip() stops at the shorter list, so columns the driver sent no type for are never type-checked.
        A user would want a partial type list refused (or the rest checked); left open because the brief only
        checks types 'where the driver returned one'."""
        names = [n for n, _t in DECLARED]
        with self.execute_returning(names, [], types=["INT", "BOOLEAN"]):
            with self.assertRaises(rc.ReportError):
                self.run_all(FakeStatements(DECLARED, []))

    def test_alias_table_fails_closed_on_a_real_driver_synonym(self):
        """Pins the ruling (aliases only for identical engine types, fail closed): Spark's TIMESTAMP_LTZ is a
        synonym of TIMESTAMP but is not in the table, so a certified report declaring TIMESTAMP is refused
        until the table gains it."""
        self.declare([{"name": "at", "type": "TIMESTAMP", "label": "at"}])
        with self.assertRaises(rc.ReportError):
            self.run_all(FakeStatements([("at", "TIMESTAMP_LTZ")], []))

    def test_every_alias_pair_sits_in_one_value_check_family(self):
        """The alias table and the value-check families are two vocabularies; an alias across families would
        let a changed type through."""
        c = rc.report_contract
        families = (c.STRING_TYPES, c.INT_TYPES, c.NUM_TYPES, c.DATE_TYPES, c.TS_TYPES, c.BOOL_TYPES)
        for alias, canonical in c.TYPE_ALIASES.items():
            known = [any(t in f for f in families) for t in (alias, canonical)]
            if all(known):
                with self.subTest(alias=alias):
                    self.assertTrue(any(alias in f and canonical in f for f in families))

    @unittest.expectedFailure
    def test_every_alias_name_is_a_known_type(self):
        """Open gap: SHORT, BYTE and DEC are aliases here but not in the value-check families, so a contract
        cannot declare them (validation rejects them) although the driver can report them. Left open: adding
        them changes the contract's accepted types, which this task was not asked to do."""
        c = rc.report_contract
        unknown = sorted(n for pair in c.TYPE_ALIASES.items() for n in pair if n not in c.ALL_TYPES)
        self.assertEqual(unknown, [])

    def test_malformed_column_entry_is_a_report_error(self):
        self.declare(["id"])
        with self.assertRaises(rc.ReportError):
            self.run_all(FakeStatements([("id", "INT")], []))

    def test_picked_subset_is_checked_against_the_subset(self):
        sx = FakeStatements([("qty", "INT"), ("id", "INT")], [])
        r = self.run_all(sx, columns=["qty", "id"])
        self.assertEqual(r.columns, ["qty", "id"])


@unittest.skipUnless(HAVE_OPENPYXL, "needs openpyxl")
class ExcelRefusalTest(Case):
    """The same refusals hold on the xlsx path, before any file exists."""

    def refused(self, sx):
        with self.assertRaises(rc.ReportError) as ctx:
            self.service(sx).export_report("RPT-001", fmt="xlsx")
        exports = self.dir / "exports"
        self.assertEqual(list(exports.iterdir()) if exports.exists() else [], [])
        return str(ctx.exception)

    def test_extra_column_refused_before_a_workbook_exists(self):
        self.assertIn("extra_col", self.refused(FakeStatements(DECLARED + [("extra_col", "STRING")], [])))

    def test_reordered_columns_refused(self):
        self.refused(FakeStatements([DECLARED[1], DECLARED[0]] + DECLARED[2:], []))

    def test_type_change_refused(self):
        self.refused(FakeStatements([("id", "STRING")] + DECLARED[1:], []))

    def test_wide_and_narrow_rows_refused(self):
        self.refused(FakeStatements(DECLARED, [ROW + ["extra"]]))
        self.refused(FakeStatements(DECLARED, [ROW[:2]]))

    def test_dict_row_refused(self):
        sx = FakeStatements(DECLARED, [{"a": 1, "b": 2, "c": 3, "d": 4}])
        self.refused(sx)

    def test_conforming_result_still_exports(self):
        out = self.service(FakeStatements(DECLARED, [ROW])).export_report("RPT-001", fmt="xlsx")
        self.assertTrue(Path(out["path"]).is_file())


class LateFindingsTest(Case):
    """Gaps found by the round-5 re-review of task 1, after the fix-round cap; listed for the final review."""

    def declare_with(self, **fields):
        report = {"id": "RPT-001", "name": "Orders", "output": "orders", "source_views": [], "notes": "",
                  "status": "certified", "runnable": True, "missing_columns": [], "parameters": [],
                  "columns": [{"name": n, "type": t, "label": n} for n, t in DECLARED],
                  "approved_filters": [{"filter_id": "RPT-001.qty", "column": "qty", "operators": ["="],
                                        "data_type": "INT", "allowed": [], "source": "test"}]}
        report.update(fields)
        self.registry.write_text(json.dumps({"output_catalog": "cat", "output_schema": "sch",
                                             "output_prefix": "", "reports": [report]}), encoding="utf-8")

    def export_dir_content(self):
        exports = self.dir / "exports"
        return list(exports.iterdir()) if exports.exists() else []

    def test_template_must_be_a_string(self):
        """_shape refuses a set template that is not a string; without it the template path raises a raw
        TypeError. A false-like template means none (test_false_like_fields_run_as_none)."""
        for bad in (5, ["x.sql"], True):
            with self.subTest(template=bad):
                self.declare_with(template=bad)
                sx = FakeStatements(DECLARED, [])
                with self.assertRaisesRegex(rc.ReportError, "template is not a string"):
                    self.service(sx).run_report("RPT-001")
                with self.assertRaisesRegex(rc.ReportError, "template is not a string"):
                    self.service(sx).export_report("RPT-001", fmt="csv")
                self.assertEqual(sx.calls, [])
                self.assertEqual(self.export_dir_content(), [])

    @unittest.expectedFailure
    def test_non_string_id_name_or_output_is_a_report_error(self):
        """Open gap: a definition whose id, name or output is not a string raises a raw AttributeError from _find
        in run_report, export_report and describe_report. Wanted: a ReportError, no SQL, no file. Found by the
        round-5 re-review after the round cap; listed for the final review."""
        for field_ in ("id", "name", "output"):
            for bad in (None, 5, {}, ["x"]):
                with self.subTest(field=field_, value=bad):
                    self.declare_with(**{field_: bad})
                    sx = FakeStatements(DECLARED, [])
                    svc = self.service(sx)
                    for call in (lambda: svc.run_report("RPT-001"), lambda: svc.export_report("RPT-001", fmt="csv"),
                                 lambda: svc.describe_report("RPT-001")):
                        with self.assertRaises(rc.ReportError):
                            call()
                    self.assertEqual(sx.calls, [])
                    self.assertEqual(self.export_dir_content(), [])

    @unittest.skipUnless(HAVE_OPENPYXL, "needs openpyxl")
    @unittest.expectedFailure
    def test_non_string_notes_refused_before_sql_and_leave_no_file(self):
        """Open gap: notes that is a list or dict raises ValueError at the xlsx About sheet after the SQL ran and
        leaves a 0-byte workbook behind. Wanted: a ReportError before any SQL and no file. Found by the round-5
        re-review after the round cap; listed for the final review."""
        for bad in (["a"], {"a": 1}):
            with self.subTest(notes=bad):
                self.declare_with(notes=bad)
                sx = FakeStatements(DECLARED, [ROW])
                with self.assertRaises(rc.ReportError):
                    self.service(sx).export_report("RPT-001", fmt="xlsx")
                self.assertEqual(sx.calls, [])
                self.assertEqual(self.export_dir_content(), [])

    @unittest.expectedFailure
    def test_blocked_reason_beats_a_duplicate_filter(self):
        """Open gap: on a blocked report a caller-side duplicate filter ({"qty": 1, "RPT-001.qty": 1}) reports
        "Filter on qty is given twice" instead of the blocked reason. Wanted: the blocked reason. Found by the
        round-5 re-review after the round cap; listed for the final review."""
        self.declare_with(status="blocked", runnable=False, blocked_reason="No approved source")
        with self.assertRaisesRegex(rc.ReportError, "No approved source"):
            self.service(FakeStatements(DECLARED, [])).run_report("RPT-001", {"qty": 1, "RPT-001.qty": 1})

    @unittest.expectedFailure
    def test_filters_of_the_wrong_type_are_a_report_error(self):
        """Open gap: filters that is not a dict (a string, a list) raises a raw AttributeError. Wanted: a
        ReportError. Found by the round-5 re-review after the round cap; listed for the final review."""
        self.declare_with()
        for bad in ("qty", [1], 5):
            with self.subTest(filters=bad):
                with self.assertRaises(rc.ReportError):
                    self.service(FakeStatements(DECLARED, [])).run_report("RPT-001", bad)

    @unittest.expectedFailure
    def test_column_picks_of_the_wrong_type_are_a_report_error(self):
        """Open gap: a columns pick containing non-strings (a list, a dict) raises a raw TypeError. Wanted: a
        ReportError. Found by the round-5 re-review after the round cap; listed for the final review."""
        self.declare_with()
        for bad in ([["id"]], [{"a": 1}], 5):
            with self.subTest(columns=bad):
                with self.assertRaises(rc.ReportError):
                    self.service(FakeStatements(DECLARED, [])).run_report("RPT-001", columns=bad)

    @unittest.expectedFailure
    def test_params_of_the_wrong_type_are_a_report_error(self):
        """Open gap: params that is not a dict (a string, a list) raises a raw error. Wanted: a ReportError.
        Found by the round-5 re-review after the round cap; listed for the final review."""
        self.declare_with()
        for bad in ("x", [1], 5):
            with self.subTest(params=bad):
                with self.assertRaises(rc.ReportError):
                    self.service(FakeStatements(DECLARED, [])).run_report("RPT-001", params=bad)

    def patched_column(self, sx, **change):
        """Make the fake's first manifest column carry the given attributes; a value of ... deletes it."""
        response = sx._resp()
        column = response.manifest.schema.columns[0]
        for name, value in change.items():
            if value is ...:
                delattr(column, name)
            else:
                setattr(column, name, value)
        sx._resp = lambda: response

    def test_type_text_alone_is_checked_against_the_declared_type(self):
        """A driver that sends the type only as type_text (type_name null) has that type checked, so a STRING
        is refused against an INT declaration with a ReportError naming both."""
        self.declare_with(columns=[{"name": "id", "type": "INT", "label": "ID"}], approved_filters=[])
        sx = FakeStatements([("id", None)], [["x"]])
        self.patched_column(sx, type_name=None, type_text="STRING")
        with self.assertRaisesRegex(rc.ReportError, "STRING.*INT"):
            self.service(sx).run_report("RPT-001")

    def test_duplicate_declaration_cannot_erase_a_subsets_type_check(self):
        """With a column name declared twice, the subset type lookup reads the first declaration, the one the
        contract reads, so a picked column returned as STRING cannot pass against a declared INT."""
        self.declare_with(columns=[{"name": "id", "type": "INT", "label": "ID"}, {"name": "id", "label": "Copy"}],
                          approved_filters=[])
        with self.assertRaises(rc.ReportError):
            self.service(FakeStatements([("id", "STRING")], [["x"]])).run_report("RPT-001", columns=["id"])

    @unittest.skipUnless(HAVE_OPENPYXL, "needs openpyxl")
    def test_type_text_alone_types_the_xlsx_cell(self):
        """Differs from 15a6e0f, kept by ruling: with type_name None and type_text "INT", export_report writes the
        xlsx cell as the number 101, where the base wrote the text "101". The same returned type feeds the type
        check, and without the type_text fallback a column returned as STRING against a declared INT would be
        certified (test_type_text_alone_is_checked_against_the_declared_type)."""
        import openpyxl
        self.declare_with(columns=[{"name": "id", "type": "INT", "label": "ID"}], approved_filters=[])
        sx = FakeStatements([("id", None)], [["101"]])
        self.patched_column(sx, type_name=None, type_text="INT")
        out = self.service(sx).export_report("RPT-001", fmt="xlsx")
        self.assertEqual(openpyxl.load_workbook(out["path"]).active["A2"].value, 101)

    def test_driver_column_without_type_attributes_still_runs(self):
        """A driver column with no type_name attribute (and no type_text) means "no type returned": the
        conforming run is accepted, not crashed."""
        self.declare_with(columns=[{"name": "id", "type": "INT", "label": "ID"}], approved_filters=[])
        sx = FakeStatements([("id", None)], [["1"]])
        self.patched_column(sx, type_name=...)
        self.assertEqual(self.service(sx).run_report("RPT-001").rows, [["1"]])

    def test_duplicate_declarations_run_as_at_base(self):
        """Regression: at 15a6e0f a name declared twice ran. It runs again, each position checked against its own
        declaration; a picked subset is checked against the first declaration of the name."""
        cases = {"three identical names": ([{"name": "id", "type": "INT", "label": "A"},
                                            {"name": "id", "type": "INT", "label": "B"},
                                            {"name": "id", "type": "INT", "label": "C"}],
                                           [("id", "INT")] * 3, None),
                 "different types": ([{"name": "id", "type": "INT", "label": "A"},
                                      {"name": "id", "type": "STRING", "label": "B"}],
                                     [("id", "INT"), ("id", "STRING")], None),
                 "inside a picked subset": ([{"name": "id", "type": "INT", "label": "A"},
                                             {"name": "qty", "type": "INT", "label": "Q"},
                                             {"name": "qty", "type": "STRING", "label": "Q2"}],
                                            [("id", "INT"), ("qty", "INT")], ["id", "qty"])}
        for label, (columns, got, picks) in cases.items():
            with self.subTest(label):
                self.declare_with(columns=columns, approved_filters=[])
                r = self.service(FakeStatements(got, [["1"] * len(got)])).run_report(
                    "RPT-001", **({"columns": picks} if picks else {}))
                self.assertEqual(r.columns, [n for n, _t in got])
        self.declare_with(columns=cases["different types"][0], approved_filters=[])
        with self.assertRaisesRegex(rc.ReportError, "id STRING"):
            self.service(FakeStatements([("id", "STRING"), ("id", "STRING")], [])).run_report("RPT-001")

    def test_the_returned_type_is_read_from_type_name_else_type_text(self):
        """Whichever field the driver gave is checked: type_name when it has a value, else type_text (also when
        type_name is missing altogether). A matching type in either field is accepted."""
        cases = [({"type_name": None, "type_text": "INT"}, True),
                 ({"type_name": ..., "type_text": "STRING"}, False),
                 ({"type_name": ..., "type_text": "INT"}, True),
                 ({"type_name": "", "type_text": "STRING"}, False),
                 ({"type_name": NS(value="STRING"), "type_text": "INT"}, False),
                 ({"type_name": NS(value="INT"), "type_text": "STRING"}, True)]
        for change, accepted in cases:
            with self.subTest(change=change):
                self.declare_with(columns=[{"name": "id", "type": "INT", "label": "ID"}], approved_filters=[])
                sx = FakeStatements([("id", None)], [["1"]])
                self.patched_column(sx, **change)
                if accepted:
                    self.assertEqual(self.service(sx).run_report("RPT-001").rows, [["1"]])
                else:
                    with self.assertRaisesRegex(rc.ReportError, "STRING.*INT"):
                        self.service(sx).run_report("RPT-001")


def fake_server_deps() -> dict:
    fastmcp = types.ModuleType("mcp.server.fastmcp")

    class FastMCP:
        def __init__(self, name, instructions=None):
            self.name = name

        def tool(self, annotations=None):
            return lambda fn: fn

        def run(self):
            pass

    fastmcp.FastMCP = FastMCP
    mcp_types = types.ModuleType("mcp.types")
    mcp_types.ToolAnnotations = lambda **k: k
    anyio = types.ModuleType("anyio")

    async def run_sync(fn):
        return fn()

    anyio.to_thread = NS(run_sync=run_sync)
    return {"mcp": types.ModuleType("mcp"), "mcp.server": types.ModuleType("mcp.server"),
            "mcp.server.fastmcp": fastmcp, "mcp.types": mcp_types, "anyio": anyio}


class ServerStartTest(unittest.TestCase):
    def import_server(self, registry: Path):
        mods = {k: v for k, v in sys.modules.items() if k not in ("server", "report_core")}
        mods.update(fake_server_deps())
        with mock.patch.dict(sys.modules, mods, clear=True), \
                mock.patch.dict(os.environ, {"REPORTS_REGISTRY": str(registry)}):
            server = importlib.import_module("server")
            listed = asyncio.run(server.list_reports())
            described = asyncio.run(server.describe_report("RPT-001"))
        return listed, described

    def test_missing_registry_is_a_tool_error_not_a_crash(self):
        with tempfile.TemporaryDirectory() as d:
            listed, described = self.import_server(Path(d) / "missing.json")
        self.assertIn("Registry not found", listed["error"])
        self.assertIn("reports.example.json", described["error"])

    def test_invalid_registry_is_a_tool_error(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "reports.json"
            bad.write_text("{not json", encoding="utf-8")
            listed, _ = self.import_server(bad)
        self.assertIn("not valid", listed["error"])


if __name__ == "__main__":
    unittest.main()
