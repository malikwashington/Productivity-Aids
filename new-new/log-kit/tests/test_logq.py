"""Offline tests for logq.py against generated JSON-lines fixtures."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import logq  # noqa: E402

API = [
    {"ts": "2026-12-18T10:00:00.100Z", "level": "info", "msg": "GET /orders 200", "service": "api", "event": "http.request",
     "correlation_id": "c1", "status": 200, "duration_ms": 120.5},
    {"ts": "2026-12-18T10:00:01.000Z", "level": "error", "msg": "POST /orders 500", "service": "api", "event": "http.request",
     "correlation_id": "c2", "status": 500, "duration_ms": 900.0, "err.type": "Timeout"},
    {"ts": "2026-12-18T10:05:00.000Z", "level": "warn", "msg": "slow", "service": "api", "event": "db.query",
     "correlation_id": "c1", "duration_ms": 450, "db": {"table": "orders"}},
]
WORKER = [
    {"ts": "2026-12-18T10:00:00.300Z", "level": "info", "msg": "picked up", "service": "worker", "event": "job.start", "correlation_id": "c1"},
    {"ts": "2026-12-18T10:00:00.050Z", "level": "debug", "msg": "queued", "service": "worker", "event": "job.queue", "correlation_id": "c1"},
]


class LogqTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "api.jsonl").write_text("\n".join(json.dumps(r) for r in API) + "\nnot json\n", encoding="utf-8")
        sub = d / "sub"
        sub.mkdir()
        (sub / "worker.log").write_text("\n".join(json.dumps(r) for r in WORKER) + "\n", encoding="utf-8")
        (sub / "ignore.txt").write_text("{}\n", encoding="utf-8")
        self.dir = str(d)

    def tearDown(self):
        self.tmp.cleanup()

    def run_q(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = logq.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_level_filter_and_skipped(self):
        code, out, err = self.run_q("--level", "warn", "--json", self.dir)
        self.assertEqual(code, 0)
        self.assertEqual([json.loads(l)["level"] for l in out.splitlines()], ["error", "warn"])
        self.assertIn("skipped 1 non-JSON", err)

    def test_where_operators(self):
        self.assertEqual(len(self.run_q("--where", "service=worker", "--json", self.dir)[1].splitlines()), 2)
        self.assertEqual(len(self.run_q("--where", "status>299", "--json", self.dir)[1].splitlines()), 1)
        self.assertEqual(len(self.run_q("--where", "err.type?", "--json", self.dir)[1].splitlines()), 1)
        self.assertEqual(len(self.run_q("--where", "db.table=orders", "--json", self.dir)[1].splitlines()), 1)
        self.assertEqual(len(self.run_q("--where", "event~^job", "--where", "level!=debug", "--json", self.dir)[1].splitlines()), 1)

    def test_time_range(self):
        code, out, _ = self.run_q("--since", "2026-12-18T10:00:00.200Z", "--until", "2026-12-18T10:01:00Z", "--json", self.dir)
        self.assertEqual(sorted(json.loads(l)["msg"] for l in out.splitlines()), ["POST /orders 500", "picked up"])
        now = logq.parse_ts("2026-12-18T12:00:00Z")
        self.assertEqual(logq.parse_when("2h", now), logq.parse_ts("2026-12-18T10:00:00Z"))
        self.assertEqual(logq.parse_when("30s", now).second, 30)

    def test_follow_timeline_across_files(self):
        code, out, err = self.run_q("--follow", "c1", self.dir)
        lines = out.splitlines()
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 4)
        self.assertIn("queued", lines[0])          # sorted by ts, not by file
        self.assertIn("worker.log", lines[0])      # source shown when following across files
        self.assertIn("slow", lines[-1])
        self.assertIn("services: api, worker", err)

    def test_count_by_and_subcommand_spelling(self):
        code, out, _ = self.run_q("count-by", "service", self.dir)
        self.assertEqual(out.splitlines(), ["api\t3", "worker\t2"])
        code, out, _ = self.run_q("--count-by", "status", "--where", "service=api", self.dir)
        self.assertIn("<none>\t1", out)

    def test_slowest(self):
        code, out, _ = self.run_q("slowest", "2", self.dir)
        lines = out.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("900.00ms", lines[0])
        self.assertIn("450.00ms", lines[1])

    def test_fail_on(self):
        self.assertEqual(self.run_q("--fail-on", "error", self.dir)[0], 1)
        self.assertEqual(self.run_q("--fail-on", "error", "--where", "service=worker", self.dir)[0], 0)
        self.assertEqual(self.run_q("--fail-on", "warn", "--count-by", "level", self.dir)[0], 1)

    def test_bad_input(self):
        self.assertEqual(self.run_q("--level", "loud", self.dir)[0], 2)
        self.assertEqual(self.run_q("--since", "yesterday", self.dir)[0], 2)
        self.assertEqual(self.run_q("--where", "nonsense", self.dir)[0], 2)
        self.assertEqual(self.run_q(os.path.join(self.dir, "missing.jsonl"))[0], 2)

    def test_parse_ts_offsets(self):
        a = logq.parse_ts("2026-12-18T12:00:00+02:00")
        b = logq.parse_ts("2026-12-18T10:00:00Z")
        self.assertEqual(a, b)
        self.assertIsNotNone(logq.parse_ts("2026-12-18T10:00:00.123456789Z"))
        self.assertIsNone(logq.parse_ts("yesterday"))


if __name__ == "__main__":
    unittest.main()
