"""Offline tests for query_profile: fingerprinting, ranking, percentiles, cost and exit codes."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import query_profile as qp  # noqa: E402

SAMPLE = str(HERE / "example" / "query_history.csv")


class FingerprintTest(unittest.TestCase):
    def test_literals_whitespace_case_comments(self):
        a = qp.fingerprint("SELECT *  FROM t WHERE id = 42 -- tile")
        b = qp.fingerprint("select * from t\n where id=7 /* other */")
        self.assertEqual(a, b)
        self.assertEqual(a, "select * from t where id = ?")

    def test_string_with_comment_marker_and_escaped_quote(self):
        self.assertEqual(qp.fingerprint("select 'a--b', 'it''s' from t"), "select ? , ? from t")

    def test_in_list_and_values_collapse(self):
        self.assertEqual(qp.fingerprint("x in (1,2,3)"), qp.fingerprint("x IN ( 9 )"))
        self.assertEqual(qp.fingerprint("insert into t values (1,'a'),(2,'b')"),
                         qp.fingerprint("insert into t values (3,'c'),(4,'d'),(5,'e')"))

    def test_quoted_identifier_preserved_and_bind_params(self):
        self.assertIn('"Order Total"', qp.fingerprint('select "Order Total" from t where a = $1'))
        self.assertNotIn("$1", qp.fingerprint("select 1 where a = $1"))

    def test_identifier_with_digits_not_a_literal(self):
        self.assertEqual(qp.fingerprint("select col1 from t2"), "select col1 from t2")


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.rows = qp.read_rows(SAMPLE)

    def test_grouping_and_rank_by_time(self):
        res = qp.profile(self.rows, {})
        self.assertEqual(res["totals"]["fingerprints"], 3)
        self.assertEqual(res["totals"]["queries"], 7)
        top = res["fingerprints"][0]
        self.assertIn("sum ( amount )", top["fingerprint"])
        self.assertEqual(top["count"], 2)
        self.assertEqual(top["total_ms"], 81000)

    def test_rank_by_count_and_percentiles(self):
        top = qp.profile(self.rows, {"rank": "count"})["fingerprints"][0]
        self.assertEqual(top["count"], 3)
        self.assertEqual(top["p50_ms"], 150)
        self.assertAlmostEqual(top["p95_ms"], 177.0)
        self.assertEqual(top["users"], ["analyst_a", "analyst_b"])
        self.assertEqual(top["first_seen"], "2026-01-05T08:00:00Z")

    def test_cost_per_tb_and_per_hour(self):
        res = qp.profile(self.rows, {"cost_per_tb": 5.0, "rank": "cost"})
        self.assertAlmostEqual(res["fingerprints"][0]["est_cost"], 1780e9 / 1e12 * 5.0, places=4)
        res = qp.profile(self.rows, {"cost_per_hour": 3.6})
        self.assertAlmostEqual(res["fingerprints"][0]["est_cost"], 81000 / 3.6e6 * 3.6, places=4)

    def test_weighted_rows(self):
        rows = [{"query": "select 1", "total_exec_time": 1000, "calls": 10},
                {"query": "select 2", "total_exec_time": 50000, "calls": 1}]
        res = qp.profile(rows, {})
        self.assertEqual(res["fingerprints"][0]["count"], 11)
        self.assertEqual(res["fingerprints"][0]["p50_ms"], 100)

    def test_duration_unit_and_exclude(self):
        rows = [{"query_text": "show tables", "duration": 5}, {"query_text": "select 1", "duration": 2}]
        res = qp.profile(rows, {"duration_unit": "s", "exclude": ["^show"]})
        self.assertEqual(res["totals"]["queries"], 1)
        self.assertEqual(res["totals"]["total_ms"], 2000)

    def test_json_and_jsonl_inputs(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "h.json"
            p.write_text(json.dumps({"rows": [{"query_text": "select 1", "duration_ms": 1}]}))
            self.assertEqual(len(qp.read_rows(str(p))), 1)
            p2 = Path(d) / "h.jsonl"
            p2.write_text('{"query_text": "select 1"}\n{"query_text": "select 2"}\n')
            self.assertEqual(len(qp.read_rows(str(p2))), 2)


class CliTest(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = qp.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_markdown_report(self):
        code, out, _ = self.run_cli("profile", "--in", SAMPLE, "--cost-per-tb", "5", "--top", "2")
        self.assertEqual(code, 0)
        self.assertIn("# Query profile", out)
        self.assertIn("Estimated cost", out)
        self.assertEqual(out.count("\n| "), 3)  # header + 2 rows

    def test_deterministic_json(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.json", Path(d) / "b.json"
            self.run_cli("profile", "--in", SAMPLE, "--json", str(a))
            self.run_cli("profile", "--in", SAMPLE, "--json", str(b))
            self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_max_cost_exit_1(self):
        code, _, err = self.run_cli("profile", "--in", SAMPLE, "--cost-per-tb", "5", "--max-cost", "1")
        self.assertEqual(code, 1)
        self.assertIn("exceeds", err)

    def test_bad_input_exit_2(self):
        self.assertEqual(self.run_cli("profile", "--in", "no-such-file.csv")[0], 2)
        self.assertEqual(self.run_cli("profile", "--in", SAMPLE, "--rank", "cost")[0], 2)

    def test_example_config_loads(self):
        cfg = json.loads((HERE / "query-profile.example.json").read_text())
        cfg["columns"] = {}
        self.assertEqual(qp.profile(qp.read_rows(SAMPLE), cfg)["totals"]["queries"], 7)

    def test_athena_converter(self):
        sys.path.insert(0, str(HERE / "aws"))
        import athena_extract as ae
        raw = json.loads((HERE / "aws" / "fixture_batch_get.json").read_text())
        rows = ae.to_rows(raw)
        self.assertEqual(rows[0]["bytes_scanned"], 1500000000)
        self.assertEqual(qp.profile(rows, {})["totals"]["queries"], 2)


if __name__ == "__main__":
    unittest.main()
