import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import backfill_plan as bp  # noqa: E402

# A tiny worker: appends "start,end" to a file; fails once for the chunk named in FAIL_ONCE.
WORKER = r'''
import sys, pathlib
out, start, end, flag = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
f = pathlib.Path(flag)
if start == "2026-01-03" and not f.exists():
    f.write_text("x"); sys.exit(3)
if start == "2026-01-04" and "ALWAYSFAIL" in flag:
    sys.exit(4)
with open(out, "a") as fh: fh.write(start + "," + end + "\n")
'''


def call(*argv):
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = bp.main(list(argv))
    return rc, buf.getvalue(), err.getvalue()


class PlanTests(unittest.TestCase):
    def test_day_week_month(self):
        self.assertEqual(len(bp.date_chunks(bp.parse_date("2026-01-01"), bp.parse_date("2026-01-31"), "day")), 31)
        weeks = bp.date_chunks(bp.parse_date("2026-01-01"), bp.parse_date("2026-01-31"), "week")
        self.assertEqual(weeks[0], ("2026-01-01", "2026-01-05"))      # 2026-01-05 is a Monday
        self.assertEqual(weeks[-1][1], "2026-02-01")
        months = bp.date_chunks(bp.parse_date("2026-11-15"), bp.parse_date("2027-01-10"), "month")
        self.assertEqual(months, [("2026-11-15", "2026-12-01"), ("2026-12-01", "2027-01-01"),
                                  ("2027-01-01", "2027-01-11")])

    def test_chunks_are_contiguous(self):
        ch = bp.date_chunks(bp.parse_date("2026-02-10"), bp.parse_date("2026-05-02"), "week")
        for (a, b), (c, d) in zip(ch, ch[1:]):
            self.assertEqual(b, c)

    def test_keys(self):
        self.assertEqual(bp.key_chunks(1, 10, 4), [("1", "5"), ("5", "9"), ("9", "11")])

    def test_refuses_to_overwrite_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            led = str(Path(d) / "l.json")
            self.assertEqual(call("plan", "--start", "2026-01-01", "--end", "2026-01-02", "--ledger", led)[0], 0)
            self.assertEqual(call("plan", "--start", "2026-01-01", "--end", "2026-01-02", "--ledger", led)[0], 2)

    def test_bad_input(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(call("plan", "--start", "2026-02-01", "--end", "2026-01-01",
                                  "--ledger", str(Path(d) / "l.json"))[0], 2)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "worker.py").write_text(WORKER)
        self.ledger = str(self.d / "ledger.json")
        self.out = self.d / "out.txt"
        call("plan", "--start", "2026-01-01", "--end", "2026-01-06", "--ledger", self.ledger)

    def tearDown(self):
        self.tmp.cleanup()

    def cmd(self, flag="flag"):
        return json.dumps([sys.executable, str(self.d / "worker.py"), str(self.out), "{start}", "{end}",
                           str(self.d / flag)])

    def test_retry_then_success_and_resume(self):
        rc, out, _ = call("run", "--ledger", self.ledger, "--cmd", self.cmd(), "--workers", "3",
                          "--retries", "1", "--backoff", "0")
        self.assertEqual(rc, 0, out)
        led = json.loads(Path(self.ledger).read_text())
        self.assertTrue(all(c["status"] == "done" for c in led["chunks"]))
        retried = [c for c in led["chunks"] if c["start"] == "2026-01-03"][0]
        self.assertEqual(retried["attempts"], 2)
        self.assertEqual(len(self.out.read_text().splitlines()), 6)
        # resume: nothing re-runs
        rc, out, _ = call("run", "--ledger", self.ledger, "--cmd", self.cmd())
        self.assertIn("0 to run, 6 already done", out)
        self.assertEqual(len(self.out.read_text().splitlines()), 6)

    def test_failure_marks_and_exit_1_then_resume_only_failed(self):
        rc, _, _ = call("run", "--ledger", self.ledger, "--cmd", self.cmd("ALWAYSFAIL"),
                        "--retries", "0", "--workers", "2")
        self.assertEqual(rc, 1)
        led = json.loads(Path(self.ledger).read_text())
        failed = sorted(c["start"] for c in led["chunks"] if c["status"] == "failed")
        self.assertEqual(failed, ["2026-01-03", "2026-01-04"])
        self.assertEqual(call("status", "--ledger", self.ledger)[0], 1)
        # fixed: rerun with a command that no longer fails; only failed chunks run
        rc, out, _ = call("run", "--ledger", self.ledger, "--cmd", self.cmd(), "--retries", "1", "--backoff", "0")
        self.assertEqual(rc, 0)
        self.assertIn("2 to run, 4 already done", out)
        self.assertEqual(len(self.out.read_text().splitlines()), 6)

    def test_argv_safe_and_dry_run(self):
        rc, out, _ = call("run", "--ledger", self.ledger, "--dry-run",
                          "--cmd", '["echo", "{\\"a\\": \\"{start}\\"}; rm -rf /", "{end}"]')
        self.assertEqual(rc, 0)
        self.assertIn("'{\"a\": \"2026-01-01\"}; rm -rf /'", out)   # one quoted argv element
        self.assertFalse(self.out.exists())

    def test_command_without_placeholder_rejected(self):
        self.assertEqual(call("run", "--ledger", self.ledger, "--cmd", '["echo", "hi"]')[0], 2)

    def test_presets_parse(self):
        for p in list((HERE / "aws").glob("*.json")) + list((HERE / "databricks").glob("*.json")):
            cmd = json.loads(p.read_text())["cmd"]
            r = bp.render(cmd, {"start": "2026-01-01", "end": "2026-01-02", "id": "c1"})
            joined = " ".join(r)
            self.assertIn("2026-01-01", joined, p.name)
            self.assertNotIn("{start}", joined)
            for arg in r:                       # JSON-valued args stay valid JSON
                if arg.startswith("{"):
                    json.loads(arg)


class RetentionTests(unittest.TestCase):
    def test_preview_and_apply(self):
        with tempfile.TemporaryDirectory() as d:
            parts = Path(d) / "p.txt"
            parts.write_text("dt=2025-01-01\ndt=2026-12-01\np20250601\nmisc_backup\n# comment\n")
            rc, out, err = call("retention", "--partitions", str(parts), "--days", "100", "--today", "2026-12-18")
            self.assertEqual(rc, 1)
            self.assertIn("EXPIRED dt=2025-01-01", out)
            self.assertIn("EXPIRED p20250601", out)
            self.assertNotIn("DROP", out)
            self.assertIn("1 without a date", err)
            rc, out, _ = call("retention", "--partitions", str(parts), "--days", "100", "--today", "2026-12-18",
                              "--apply", "--drop-template", "ALTER TABLE s.t DROP PARTITION (dt='{date}');")
            self.assertEqual(out.splitlines(), ["ALTER TABLE s.t DROP PARTITION (dt='2025-01-01');",
                                                "ALTER TABLE s.t DROP PARTITION (dt='2025-06-01');"])

    def test_nothing_expired(self):
        with tempfile.TemporaryDirectory() as d:
            parts = Path(d) / "p.txt"
            parts.write_text("dt=2026-12-01\n")
            self.assertEqual(call("retention", "--partitions", str(parts), "--days", "100",
                                  "--today", "2026-12-18")[0], 0)


if __name__ == "__main__":
    unittest.main()
