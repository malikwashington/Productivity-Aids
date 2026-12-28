"""report-registry admission control: report_contract decides before any SQL is built or sent."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_report_registry import FakeStatements, fake_sdk_modules  # noqa: E402

import report_core as rc  # noqa: E402

TEMPLATE = "SELECT g.id, g.status FROM c.s.g g\nWHERE ( :p_status IS NULL OR g.status = :p_status )\n"


def column(name, type_="STRING"):
    return {"name": name, "type": type_, "label": name}


def approved(name, ops, allowed=(), type_="STRING"):
    return {"filter_id": f"R.{name}", "column": name, "operators": list(ops), "data_type": type_,
            "allowed": list(allowed), "source": "test"}


def report(id_, **extra):
    base = {"id": id_, "name": f"Report {id_}", "output": f"view_{id_.lower().replace('-', '_')}",
            "source_views": [], "notes": "", "status": "certified", "runnable": True,
            "missing_columns": [], "parameters": []}
    base.update(extra)
    return base


SELECTED = re.compile(r"^SELECT (.+?) FROM ")
TYPES = {"id": "INT", "ship_date": "DATE"}


class EchoStatements(FakeStatements):
    """Answers with the columns the statement selects, typed as the test registry declares them."""

    def _resp(self):
        names = re.findall(r"`(\w+)`", SELECTED.match(self.calls[-1]["statement"]).group(1))
        self.columns = [(n, TYPES.get(n, "STRING")) for n in names]
        return super()._resp()


class Admission(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        (self.dir / "rpt2.sql").write_text(TEMPLATE, encoding="utf-8")
        reports = [
            report("RPT-001",
                   columns=[column("order_status"), column("ship_date", "DATE"), column("region")],
                   approved_filters=[dict(approved("order_status", ["=", "IN"], ["Open", "Shipped"]),
                                          filter_id="f_status"),
                                     approved("ship_date", [">=", "<="], type_="DATE"),
                                     approved("region", ["=", "LIKE", "IS NULL"])]),
            report("RPT-002", columns=[column("id", "INT"), column("status")],
                   parameters=[{"name": "p_status", "type": "STRING", "column": "status", "required": False,
                                "allowed": ["Open", "Closed"]}],
                   template="rpt2.sql"),
            report("RPT-005", columns=[column("id", "INT"), column("status")],
                   parameters=[{"name": "p0", "type": "STRING", "column": "status", "allowed": []}],
                   approved_filters=[approved("id", ["="], type_="INT")]),
            report("RPT-006", columns=[column("id", "INT"), column("status")],
                   parameters=[{"name": "bad name", "type": "STRING", "column": "status", "allowed": []}]),
            report("RPT-003", status="draft", columns=[column("id", "INT"), column("status")],
                   parameters=[{"name": "p_status", "type": "STRING", "column": "status", "required": False,
                                "allowed": ["Open", "Closed"]}]),
            # the old shape: no contract fields
            {"id": "RPT-004", "name": "Legacy", "output": "legacy", "source_views": [], "notes": ""},
        ]
        self.registry = self.dir / "reports.json"
        self.registry.write_text(json.dumps({"output_catalog": "cat", "output_schema": "sch", "output_prefix": "",
                                             "reports": reports}), encoding="utf-8")
        patcher = mock.patch.dict(sys.modules, fake_sdk_modules())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sx = EchoStatements([], [])
        s = rc.Settings(registry=str(self.registry), warehouse_id="wh", export_dir=str(self.dir / "out"))
        self.svc = rc.ReportRegistry(s, client=NS(statement_execution=self.sx))

    def sql(self):
        return self.sx.calls[0]["statement"]

    def bound(self):
        return {p.name: p.value for p in self.sx.calls[0]["parameters"] or []}


class RefusalTest(Admission):
    def test_filter_value_outside_allowed_list_is_refused_before_sql(self):
        with self.assertRaisesRegex(rc.ReportError, "not an approved value"):
            self.svc.run_report("RPT-001", {"order_status": "Lost"})
        self.assertEqual(self.sx.calls, [])

    def test_unapproved_filter_column_is_refused(self):
        with self.assertRaisesRegex(rc.ReportError, "is not an approved filter"):
            self.svc.run_report("RPT-001", {"notes": "x"})
        self.assertEqual(self.sx.calls, [])

    def test_operator_not_approved_is_refused(self):
        with self.assertRaisesRegex(rc.ReportError, "allows"):
            self.svc.run_report("RPT-001", {"order_status": {"contains": "Op"}})
        self.assertEqual(self.sx.calls, [])

    def test_undeclared_column_is_refused(self):
        with self.assertRaisesRegex(rc.ReportError, "does not return"):
            self.svc.run_report("RPT-001", columns=["order_status", "secret"])
        self.assertEqual(self.sx.calls, [])

    def test_parameter_outside_allowed_list_is_refused(self):
        with self.assertRaisesRegex(rc.ReportError, "not an allowed value"):
            self.svc.run_report("RPT-002", params={"p_status": "Lost"})
        self.assertEqual(self.sx.calls, [])

    def test_report_without_contract_fields_is_refused_naming_the_keys(self):
        with self.assertRaisesRegex(rc.ReportError, "status"):
            self.svc.run_report("RPT-004")
        with self.assertRaisesRegex(rc.ReportError, "columns"):
            self.svc.export_report("RPT-004", fmt="csv")
        self.assertEqual(self.sx.calls, [])

    def test_export_is_admitted_too(self):
        with self.assertRaisesRegex(rc.ReportError, "not an approved value"):
            self.svc.export_report("RPT-001", {"order_status": "Lost"}, fmt="csv")
        self.assertEqual(self.sx.calls, [])


class KeyAndNameTest(Admission):
    def test_filter_id_key_filters_the_column_it_was_checked_against(self):
        self.svc.run_report("RPT-001", {"f_status": "Open"})
        self.assertIn("`order_status`", self.sql())
        self.assertNotIn("f_status", self.sql())

    def test_filter_id_with_dot_is_mapped_too(self):
        self.svc.run_report("RPT-001", {"R.ship_date": {"from": "2026-01-01"}})
        self.assertIn("`ship_date` >=", self.sql())

    def test_filter_id_value_is_still_checked(self):
        with self.assertRaisesRegex(rc.ReportError, "not an approved value"):
            self.svc.run_report("RPT-001", {"f_status": "Lost"})

    def test_column_and_its_filter_id_together_are_refused(self):
        with self.assertRaisesRegex(rc.ReportError, "given twice"):
            self.svc.run_report("RPT-001", {"f_status": "Open", "order_status": "Open"})
        self.assertEqual(self.sx.calls, [])

    def test_parameter_name_colliding_with_filter_bind_name_is_refused(self):
        with self.assertRaisesRegex(rc.ReportError, "collide"):
            self.svc.run_report("RPT-005", {"id": 3}, params={"p0": "Open"})
        self.assertEqual(self.sx.calls, [])

    def test_parameter_name_that_is_not_an_identifier_is_refused(self):
        with self.assertRaisesRegex(rc.ReportError, "not an identifier"):
            self.svc.run_report("RPT-006", params={"bad name": "x"})
        self.assertEqual(self.sx.calls, [])

    def test_contains_on_a_date_column_is_checked_as_text(self):
        reg = json.loads(self.registry.read_text())
        reg["reports"][0]["approved_filters"][1]["operators"].append("LIKE")
        self.registry.write_text(json.dumps(reg))
        svc = rc.ReportRegistry(rc.Settings(registry=str(self.registry), warehouse_id="wh"),
                                client=NS(statement_execution=self.sx))
        svc.run_report("RPT-001", {"ship_date": {"contains": "2026-03"}})
        self.assertEqual(self.bound(), {"p0": "2026-03"})


class BasisTest(Admission):
    def test_certified_basis_is_returned(self):
        self.assertEqual(self.svc.run_report("RPT-002").basis, "certified")

    def test_draft_report_is_governed(self):
        self.assertEqual(self.svc.run_report("RPT-003").basis, "governed")

    def test_column_subset_is_labelled_a_variant(self):
        r = self.svc.run_report("RPT-001", columns=["order_status"])
        self.assertEqual(r.basis, "ad hoc: variant of RPT-001")

    def test_admission_runs_the_moved_contract_code(self):
        server = Path(rc.__file__).resolve().parent
        self.assertEqual(Path(rc.report_contract.__file__).resolve(), server / "report_contract.py")
        self.assertEqual(Path(rc.param_template.__file__).resolve(), server / "param_template.py")
        with mock.patch.object(rc.report_contract.Report, "resolve",
                               side_effect=rc.report_contract.ContractError("stopped by the contract")):
            with self.assertRaisesRegex(rc.ReportError, "stopped by the contract"):
                self.svc.run_report("RPT-001")
        self.assertEqual(self.sx.calls, [])


class SqlTest(Admission):
    def test_template_report_renders_bound_parameters(self):
        self.svc.run_report("RPT-002", params={"p_status": "Open"})
        sql = self.sql()
        self.assertIn("g.status = :p_status", sql)
        self.assertEqual(self.bound(), {"p_status": "Open"})
        self.assertNotIn("'Open'", sql)
        self.assertTrue(sql.startswith("SELECT `id`, `status` FROM (SELECT g.id"))
        self.assertIn(") q", sql)

    def test_template_group_drops_when_parameter_is_absent(self):
        self.svc.run_report("RPT-002")
        self.assertNotIn("p_status", self.sql())
        self.assertEqual(self.bound(), {})

    def test_template_report_binds_a_second_value(self):
        self.svc.run_report("RPT-002", params={"p_status": "Closed"})
        self.assertEqual(self.bound(), {"p_status": "Closed"})

    def test_parameter_without_template_binds_on_its_column(self):
        self.svc.run_report("RPT-003", params={"p_status": "Open"})
        self.assertIn("`status` = :p_status", self.sql())
        self.assertEqual(self.bound(), {"p_status": "Open"})
        self.assertNotIn("'Open'", self.sql())

    def test_contains_maps_to_like(self):
        self.svc.run_report("RPT-001", {"region": {"contains": "eur"}})
        self.assertIn("LIKE concat('%', lower(:p0), '%')", self.sql())
        self.assertEqual(self.bound(), {"p0": "eur"})

    def test_none_maps_to_is_null(self):
        self.svc.run_report("RPT-001", {"region": None})
        self.assertIn("`region` IS NULL", self.sql())
        self.assertEqual(self.sx.calls[0]["parameters"], None)

    def test_list_range_and_value_filters_bind(self):
        self.svc.run_report("RPT-001", {"order_status": ["Open", "Shipped"],
                                        "ship_date": {"from": "2026-01-01", "to": "2026-02-01"}})
        self.assertEqual(self.bound(), {"p0_0": "Open", "p0_1": "Shipped",
                                        "p1_from": "2026-01-01", "p1_to": "2026-02-01"})

    def test_bad_range_value_type_is_refused(self):
        with self.assertRaisesRegex(rc.ReportError, "expects DATE"):
            self.svc.run_report("RPT-001", {"ship_date": {"from": "yesterday"}})

    def test_missing_template_file_is_a_report_error(self):
        (self.dir / "rpt2.sql").unlink()
        with self.assertRaisesRegex(rc.ReportError, "rpt2.sql"):
            self.svc.run_report("RPT-002")


class CliTest(Admission):
    def run_cli(self, *argv):
        sys.path.insert(0, str(Path(rc.__file__).resolve().parents[1]))
        import io
        import contextlib
        import cli
        err = io.StringIO()
        out = io.StringIO()
        out.reconfigure = lambda **kw: None
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out), \
                mock.patch.object(cli, "ReportRegistry", return_value=self.svc):
            code = cli.main(list(argv))
        return code, err.getvalue()

    def test_old_shape_registry_exits_2_naming_the_new_keys(self):
        code, err = self.run_cli("run", "RPT-004")
        self.assertEqual(code, 2)
        self.assertIn("status", err)
        self.assertIn("columns", err)

    def test_refused_params_exit_2(self):
        code, err = self.run_cli("run", "RPT-002", "--params", '{"p_status": "Lost"}')
        self.assertEqual(code, 2)
        self.assertIn("not an allowed value", err)

    def test_params_are_passed_through(self):
        code, _ = self.run_cli("run", "RPT-002", "--params", '{"p_status": "Open"}')
        self.assertEqual(code, 0)
        self.assertEqual(self.bound(), {"p_status": "Open"})


if __name__ == "__main__":
    unittest.main()
