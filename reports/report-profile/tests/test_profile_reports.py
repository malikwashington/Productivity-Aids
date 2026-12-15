"""report-profile: truncation rule, failed writes, analyst-notes checks and SQL heuristics."""
from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
HAVE_SQLGLOT = importlib.util.find_spec("sqlglot") is not None
if HAVE_SQLGLOT:
    sys.path.insert(0, str(HERE))
    import profile_reports as pr  # noqa: E402
    import sql_analysis as sa  # noqa: E402

JOIN_SQL = "select o.order_id, c.name from sales.orders o join sales.customers c on c.id = o.customer_id"
NOTES = f"<!-- ANALYST-NOTES:START -->\n## Analyst notes\n\nOwner confirmed the filter.\n<!-- ANALYST-NOTES:END -->"


def long_sql(min_len: int = 33_000) -> str:
    """A complete, balanced statement longer than a spreadsheet cell."""
    cols = []
    i = 0
    while len(", ".join(cols)) < min_len:
        cols.append(f"o.amount_{i} as amount_with_a_long_report_label_{i}")
        i += 1
    return f"select {', '.join(cols)}, c.name from sales.orders o join sales.customers c on c.id = o.customer_id"


def profile(path: Path, sql: str, name: str = "orders", dialect: str = "redshift") -> tuple[str, dict]:
    path.write_text(sql, encoding="utf-8")
    rep = {"id": "RPT-001", "seq": 1, "name": name, "path": path}
    return pr.render(rep, pr.Metadata(None, None, None), dialect, [], "<catalog>.<schema>")


@unittest.skipUnless(HAVE_SQLGLOT, "needs sqlglot")
class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.sql_dir, self.out_dir = self.dir / "sql", self.dir / "out"
        self.sql_dir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *extra: str) -> tuple[int, str]:
        err = io.StringIO()
        code = 0
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            try:
                pr.main(["--sql-dir", str(self.sql_dir), "--out-dir", str(self.out_dir), *extra])
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 1
                err.write(str(e.code))
        return code, err.getvalue()


class TruncationRuleTest(Case):
    def test_long_sql_file_is_profiled_in_full(self):
        sql = long_sql()
        self.assertGreater(len(sql), sa.EXCEL_CELL_LIMIT)
        text, summ = profile(self.dir / "001_orders.sql", sql)
        self.assertEqual(summ["sql_status"], "ok")
        self.assertNotIn("Truncated SQL", text)
        self.assertIn("## How it is built (join chain)", text)

    def test_spreadsheet_cell_at_the_limit_is_still_truncated(self):
        status, _, notes = sa.prepare_sql(long_sql(), from_spreadsheet=True)
        self.assertEqual(status, "truncated")
        self.assertIn("cell limit", notes[0])


class FailedWriteTest(Case):
    def test_locked_profile_is_not_listed_as_profiled_and_fails_the_run(self):
        (self.sql_dir / "001_orders.sql").write_text(JOIN_SQL, encoding="utf-8")
        real = pr.write_text_safely
        with mock.patch.object(pr, "write_text_safely",
                               side_effect=lambda p, t: False if p.name.startswith("RPT-001") else real(p, t)):
            code, err = self.run_main()
        self.assertNotEqual(code, 0)
        self.assertIn("RPT-001", err)
        index = (self.out_dir / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("write_error", index)
        self.assertNotIn("](RPT-001", index)

    def test_render_error_fails_the_run(self):
        (self.sql_dir / "001_orders.sql").write_text(JOIN_SQL, encoding="utf-8")
        with mock.patch.object(pr, "render", side_effect=RuntimeError("boom")):
            code, _ = self.run_main()
        self.assertNotEqual(code, 0)

    def test_locked_index_fails_the_run(self):
        (self.sql_dir / "001_orders.sql").write_text(JOIN_SQL, encoding="utf-8")
        real = pr.write_text_safely
        with mock.patch.object(pr, "write_text_safely",
                               side_effect=lambda p, t: False if p.name == "INDEX.md" else real(p, t)):
            code, err = self.run_main()
        self.assertNotEqual(code, 0)
        self.assertIn("INDEX.md", err)

    def test_clean_run_exits_0(self):
        (self.sql_dir / "001_orders.sql").write_text(JOIN_SQL, encoding="utf-8")
        self.assertEqual(self.run_main()[0], 0)


class AnalystNotesTest(Case):
    def write_profile(self, name: str, title: str, notes: str = NOTES) -> Path:
        self.out_dir.mkdir(exist_ok=True)
        p = self.out_dir / name
        p.write_text(f"{pr.MARK}\n# Report profile: {title}\n\n{notes}\n", encoding="utf-8")
        return p

    def test_four_digit_report_number_notes_follow_a_renumber(self):
        self.write_profile("RPT-1000_orders.md", "orders")
        (self.sql_dir / "1001_orders.sql").write_text(JOIN_SQL, encoding="utf-8")
        code, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertIn("Owner confirmed", (self.out_dir / "RPT-1001_orders.md").read_text(encoding="utf-8"))

    def test_loss_of_one_of_two_identical_notes_is_caught(self):
        self.write_profile("RPT-001_orders.md", "orders")
        self.write_profile("RPT-002_refunds.md", "refunds")
        (self.sql_dir / "001_orders.sql").write_text(JOIN_SQL, encoding="utf-8")
        (self.sql_dir / "002_refunds.sql").write_text(JOIN_SQL, encoding="utf-8")
        real = pr.merge_notes

        def drop_refund_notes(path, generated, rid, *a, **k):
            if rid == "RPT-002":
                return generated + "\n" + pr.EMPTY_NOTES + "\n", "main", ""
            return real(path, generated, rid, *a, **k)

        with mock.patch.object(pr, "merge_notes", side_effect=drop_refund_notes):
            code, err = self.run_main()
        self.assertNotEqual(code, 0)
        self.assertIn("RPT-002_refunds.md", err)

    def test_notes_kept_in_place_pass(self):
        self.write_profile("RPT-001_orders.md", "orders")
        self.write_profile("RPT-002_refunds.md", "refunds")
        (self.sql_dir / "001_orders.sql").write_text(JOIN_SQL, encoding="utf-8")
        (self.sql_dir / "002_refunds.sql").write_text(JOIN_SQL, encoding="utf-8")
        code, err = self.run_main()
        self.assertEqual(code, 0, err)


@unittest.skipUnless(HAVE_SQLGLOT, "needs sqlglot")
class CommentTest(unittest.TestCase):
    def test_apostrophe_and_paren_in_comments_do_not_count(self):
        self.assertEqual(sa.balance("select a -- it's (here\nfrom t /* ( */"), (0, False))

    def test_commented_select_line_does_not_split(self):
        sql = "select a\nfrom t\n/* old version:\nselect b from u\n*/\nwhere a > 1"
        self.assertEqual(len(sa.split_statements(sql)), 1)

    def test_from_in_a_comment_is_not_the_cut_point(self):
        sql = "select a, -- taken from old.table\n b as label_b\nfrom s.t where (x = 1"
        cols, tables = sa.partial_analysis("", "r", sql, "redshift")
        self.assertEqual([c["report_label"] for c in cols], ["a", "label_b"])
        self.assertEqual([t["table"] for t in tables], ["s.t"])

    def test_comment_markers_inside_strings_are_text(self):
        self.assertEqual(sa.balance("select '--(' as a, '/*' as b from t"), (0, False))


@unittest.skipUnless(HAVE_SQLGLOT, "needs sqlglot")
class PseudoColumnTest(unittest.TestCase):
    def source(self, dialect: str) -> str:
        _, cols, *_ = sa.analyse_report("", "r", "select level from s.t", dialect, [])
        return cols[0]["source_columns"]

    def test_level_is_a_real_column_outside_oracle(self):
        self.assertEqual(self.source("databricks"), "s.t.level")

    def test_level_is_a_pseudo_column_in_oracle(self):
        self.assertIn("pseudo-column", self.source("oracle"))


@unittest.skipUnless(HAVE_SQLGLOT, "needs sqlglot")
class FindingTest(Case):
    def findings(self, sql: str, name: str = "orders", dialect: str = "redshift") -> str:
        text, _ = profile(self.dir / "001.sql", sql, name, dialect)
        return text.split("## Automatic findings", 1)[1]

    def test_prompt_counts_as_a_time_filter_in_redshift(self):
        sql = "select o.amount from sales.orders o where o.order_date >= :period_start"
        self.assertNotIn("Name implies a time window", self.findings(sql, "monthly orders"))

    def test_missing_time_filter_is_still_reported(self):
        sql = "select o.amount from sales.orders o where o.amount > 0"
        self.assertIn("Name implies a time window", self.findings(sql, "monthly orders"))

    def test_anti_join_is_not_reported_as_inner(self):
        sql = ("select o.order_id from sales.orders o left join sales.refunds r on r.order_id = o.order_id "
               "where r.order_id is null")
        self.assertNotIn("LEFT JOIN may act as INNER", self.findings(sql))

    def test_left_join_filtered_in_where_is_still_reported(self):
        sql = ("select o.order_id from sales.orders o left join sales.refunds r on r.order_id = o.order_id "
               "where r.reason = 'damaged'")
        self.assertIn("LEFT JOIN may act as INNER", self.findings(sql))


if __name__ == "__main__":
    unittest.main()
