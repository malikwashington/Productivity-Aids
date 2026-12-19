import contextlib
import copy
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import restore_drill as rd  # noqa: E402

BASE = {
    "drill_id": "db-pitr",
    "source": {"name": "orders", "tenant": "t1", "env": "prod"},
    "target": {"name": "orders-drill", "tenant": "t1", "env": "prod", "scratch": True},
    "objectives": {"rpo_minutes": 15, "rto_minutes": 60},
    "restore_point": "2026-12-18T05:00:00Z",
    "steps": [
        {"name": "restore", "argv": ["vendor-cli", "restore", "{{source}}", "{{target}}", "--password", "hunter2-not-real"],
         "capture": {"var": "job", "json_key": "Job.Id"}},
        {"name": "wait", "argv": ["vendor-cli", "status", "{{job}}"],
         "until": {"stdout_equals": "DONE", "fail_stdout": ["FAILED"], "interval_s": 60, "max_s": 600}},
    ],
    "verify": [
        {"name": "counts", "type": "row_counts", "source_argv": ["counts", "src"], "target_argv": ["counts", "tgt"], "tolerance": 1},
        {"name": "compare", "type": "command", "argv": ["compare", "{{target}}"]},
    ],
    "rpo_probe": {"argv": ["newest", "{{target}}"]},
    "cleanup": [{"name": "drop", "argv": ["vendor-cli", "delete", "{{target}}"]}],
}


class FakeRunner:
    """Scripted responses keyed by argv[0:2]; records every call. No process is ever started."""

    def __init__(self, script, clock):
        self.script, self.clock, self.calls = {k: list(v) for k, v in script.items()}, clock, []

    def run(self, argv, timeout):
        self.calls.append(argv)
        key = " ".join(argv[:2])
        rc, out, err, cost = self.script[key].pop(0) if len(self.script[key]) > 1 else self.script[key][0]
        self.clock.t += cost
        return rc, out, err


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def good_script():
    return {
        "vendor-cli restore": [(0, '{"Job": {"Id": "job-42"}}', "", 300)],
        "vendor-cli status": [(0, "RUNNING\n", "", 5), (0, "RUNNING\n", "", 5), (0, "DONE\n", "", 5)],
        "counts src": [(0, "orders,1000\nlines,5000\n", "", 10)],
        "counts tgt": [(0, "orders 999\nlines 5000\n", "", 10)],
        "compare orders-drill": [(0, "", "", 30)],
        "newest orders-drill": [(0, "2026-12-18 04:52:00\n", "", 1)],
        "vendor-cli delete": [(0, "", "", 1)],
    }


def make(plan=None, script=None):
    clock = Clock()
    runner = FakeRunner(script or good_script(), clock)
    drill = rd.Drill(copy.deepcopy(plan or BASE), runner, clock=clock, sleep=clock.sleep,
                     now=lambda: dt.datetime(2026, 12, 18, 9, 0, tzinfo=dt.timezone.utc))
    return drill, runner


def write(d, obj, name="plan.json"):
    p = Path(d) / name
    p.write_text(json.dumps(obj))
    return str(p)


def quiet(*args, runner=None):
    out = io.StringIO()
    kw = {"clock": runner.clock, "sleep": runner.clock.sleep} if runner else {}
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = rd.main(list(args), runner=runner, **kw)
    return code, out.getvalue()


class TestPlanValidation(unittest.TestCase):
    def check_bad(self, mutate):
        p = copy.deepcopy(BASE)
        mutate(p)
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(quiet("run", "--plan", write(d, p))[0], 2)

    def test_tenant_or_env_mismatch_exit_2(self):
        self.check_bad(lambda p: p["target"].update(tenant="t2"))
        self.check_bad(lambda p: p["target"].update(env="dev"))

    def test_other_guards(self):
        self.check_bad(lambda p: p["target"].update(name="orders"))
        self.check_bad(lambda p: p["target"].pop("scratch"))
        self.check_bad(lambda p: p["objectives"].update(rto_minutes=0))
        self.check_bad(lambda p: p["steps"][0].update(argv="vendor-cli restore"))
        self.check_bad(lambda p: p["steps"][0]["argv"].append("{{nope}}"))

    def test_preview_runs_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            clock = Clock()
            runner = FakeRunner(good_script(), clock)
            log = Path(d) / "drills.jsonl"
            code, out = quiet("run", "--plan", write(d, BASE), "--log", str(log), runner=runner)
            self.assertEqual(code, 0)
            self.assertEqual(runner.calls, [])
            self.assertFalse(log.exists())
            self.assertIn("vendor-cli restore orders orders-drill --password '***'", out)
            self.assertIn("{{job}}", out)                    # capture not known until run time
            self.assertNotIn("hunter2", out)


class TestRun(unittest.TestCase):
    def test_pass(self):
        drill, runner = make()
        res = drill.run(cleanup=True)
        self.assertEqual(res["verdict"], "pass", res["checks"])
        self.assertEqual(res["steps"][1]["attempts"], 3)
        self.assertEqual(runner.calls[1], ["vendor-cli", "status", "job-42"])
        self.assertEqual(res["rpo"]["data_loss_minutes"], 8.0)
        self.assertEqual(res["rpo"]["status"], "met")
        self.assertLessEqual(res["rto_minutes"], 60)
        self.assertEqual(res["cleanup"][0]["rc"], 0)
        self.assertNotIn("hunter2", json.dumps(res))

    def test_rto_missed(self):
        s = good_script()
        s["vendor-cli restore"] = [(0, '{"Job": {"Id": "j"}}', "", 3700)]
        res = make(script=s)[0].run()
        self.assertEqual(res["verdict"], "fail")
        self.assertFalse(res["checks"]["rto"])

    def test_rpo_missed_and_unmeasured(self):
        s = good_script()
        s["newest orders-drill"] = [(0, "2026-12-18T04:00:00Z\n", "", 1)]
        res = make(script=s)[0].run()
        self.assertEqual(res["rpo"]["status"], "missed")
        p = copy.deepcopy(BASE)
        del p["rpo_probe"]
        res = make(plan=p)[0].run()
        self.assertEqual(res["rpo"]["status"], "not_measured")
        self.assertEqual(res["verdict"], "fail")

    def test_count_mismatch(self):
        s = good_script()
        s["counts tgt"] = [(0, "orders 900\n", "", 1)]
        res = make(script=s)[0].run()
        diffs = res["verify"][0]["differences"]
        self.assertEqual(diffs["orders"], {"source": 1000, "target": 900})
        self.assertEqual(diffs["lines"], {"source": 5000, "target": None})
        self.assertEqual(res["verdict"], "fail")

    def test_wait_reports_failure(self):
        s = good_script()
        s["vendor-cli status"] = [(0, "FAILED\n", "", 1)]
        res = make(script=s)[0].run()
        self.assertEqual(res["steps"][1]["rc"], 1)
        self.assertEqual(res["verify"], [])
        self.assertEqual(res["verdict"], "fail")

    def test_wait_times_out(self):
        s = good_script()
        s["vendor-cli status"] = [(0, "RUNNING\n", "", 1)]
        res = make(script=s)[0].run()
        self.assertEqual(res["steps"][1]["rc"], 124)

    def test_capture_failure(self):
        s = good_script()
        s["vendor-cli restore"] = [(0, "not json", "", 1)]
        res = make(script=s)[0].run()
        self.assertEqual(res["steps"][0]["rc"], 1)


class TestLog(unittest.TestCase):
    def test_chain_and_report(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "drills.jsonl"
            for script in (good_script(), None):
                s = script or dict(good_script(), **{"compare orders-drill": [(3, "", "diff", 1)]})
                clock = Clock()
                code, _ = quiet("run", "--plan", write(d, BASE), "--apply", "--log", str(log),
                                runner=FakeRunner(s, clock))
            self.assertEqual(code, 1)
            recs = rd.read_log(log)
            self.assertEqual([r["seq"] for r in recs], [1, 2])
            self.assertEqual(recs[1]["prev_sha256"], recs[0]["sha256"])
            self.assertEqual(quiet("verify-log", "--log", str(log))[0], 0)
            code, md = quiet("report", "--log", str(log))
            self.assertEqual(code, 0)
            self.assertIn("chain: **intact**", md)
            self.assertIn("failing: db-pitr", md)
            # tamper: edit a verdict
            lines = log.read_text().splitlines()
            rec = json.loads(lines[1])
            rec["verdict"] = "pass"
            log.write_text(lines[0] + "\n" + json.dumps(rec) + "\n")
            self.assertEqual(quiet("verify-log", "--log", str(log))[0], 1)
            # delete the first record
            log.write_text(lines[1] + "\n")
            self.assertIn("missing or reordered", "\n".join(rd.verify_chain(rd.read_log(log))))


class TestPresets(unittest.TestCase):
    PARAMS = {"aws/rds-pitr": {"region": "r", "subnet_group": "g", "security_group_id": "sg"},
              "aws/s3-version-restore": {"bucket": "b", "key": "k", "version_id": "v", "region": "r"},
              "aws/backup-restore-job": {"recovery_point_arn": "a", "restore_role_arn": "r", "metadata_file": "m", "region": "r"},
              "azure/sql-pitr": {"resource_group": "rg", "server": "s"},
              "azure/blob-soft-delete": {"account": "a", "container": "c", "canary_blob": "x"},
              "gcp/cloudsql-clone": {"project": "p"},
              "gcp/gcs-version-restore": {"bucket": "b", "object": "o", "generation": "1"}}

    def test_every_preset_renders(self):
        for preset, params in self.PARAMS.items():
            p = {k: v for k, v in BASE.items() if k not in ("steps", "verify", "rpo_probe", "cleanup")}
            p.update(preset=preset, params=params)
            with tempfile.TemporaryDirectory() as d:
                plan = rd.load_plan(write(d, p), ROOT)
            lines = rd.Drill(plan, None).preview()
            self.assertTrue(lines, preset)
            self.assertFalse(any("{{" in l and "restore_job_id" not in l for l in lines), (preset, lines))

    def test_missing_param(self):
        p = {k: v for k, v in BASE.items() if k != "steps"}
        p.update(preset="aws/rds-pitr", params={"region": "r"})
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(rd.PlanError):
                rd.load_plan(write(d, p), ROOT)

    def test_example_previews(self):
        code, out = quiet("run", "--plan", str(ROOT / "restore-drill.example.json"))
        self.assertEqual(code, 0)
        self.assertIn("restore-db-instance-to-point-in-time", out)


class TestParsers(unittest.TestCase):
    def test_counts_and_ts(self):
        self.assertEqual(rd.parse_counts("table|rows\norders|10\n lines , 3 \n(2 rows)"), {"orders": 10, "lines": 3})
        self.assertEqual(rd.parse_ts("2026-12-18 04:52:00").tzinfo, dt.timezone.utc)
        self.assertEqual(rd.redact(["x", "--password=abc", "url?token=zz"]), ["x", "--password=***", "url?token=***"])


if __name__ == "__main__":
    unittest.main()
