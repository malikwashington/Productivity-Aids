import contextlib
import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import dag_spec as ds  # noqa: E402
from _kitpath import resolve  # noqa: E402

EXAMPLE = HERE / "dag-spec.example.json"
RUN_DAG = HERE / "cron" / "run_dag.py"
_LINEAGE = resolve("lineage", start=HERE, optional=True, fallback="skipping the lineage builder test")
BUILD_LINEAGE = _LINEAGE / "build_lineage.py" if _LINEAGE is not None else HERE / "no-build-lineage"


def call(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = ds.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def spec_with(tasks, **kw):
    base = {"name": "t", "schedule": None, "owner_role": "data-eng", "sla_minutes": 5,
            "defaults": {"retries": 0, "retry_delay_seconds": 0, "timeout_seconds": 60}, "tasks": tasks}
    base.update(kw)
    return base


def py(code):
    return [sys.executable, "-c", code]


class ValidateTests(unittest.TestCase):
    def msgs(self, spec):
        return [(l, t, m) for l, t, m in ds.validate(spec)]

    def test_example_is_clean(self):
        self.assertEqual(ds.errors(ds.load_spec(EXAMPLE)), [])

    def test_cycle_unknown_unreachable_owner(self):
        spec = spec_with([
            {"id": "a", "cmd": ["x"], "depends_on": ["c"]},
            {"id": "b", "cmd": ["x"], "depends_on": ["a"]},
            {"id": "c", "cmd": ["x"], "depends_on": ["b"]},
            {"id": "d", "cmd": ["x"], "depends_on": ["a"]},
            {"id": "e", "cmd": ["x"], "depends_on": ["ghost"]},
            {"id": "f", "cmd": ["x"], "depends_on": ["e"]},
        ], owner_role=None)
        text = "\n".join(f"{l} {t} {m}" for l, t, m in ds.validate(spec))
        self.assertIn("cycle:", text)
        self.assertIn("ERROR e unknown dependency 'ghost'", text)
        self.assertIn("ERROR d unreachable", text)
        self.assertIn("ERROR f unreachable", text)
        self.assertIn("no owner", text)

    def test_duplicate_and_bad_cmd_and_isolated(self):
        spec = spec_with([{"id": "a", "cmd": ["x"]}, {"id": "a", "cmd": ["x"]},
                          {"id": "b", "cmd": "not a list", "retries": -1}, {"id": "c", "cmd": ["x"], "depends_on": ["b"]}])
        text = "\n".join(f"{l} {t} {m}" for l, t, m in ds.validate(spec))
        self.assertIn("duplicate task id", text)
        self.assertIn("ERROR b cmd must be", text)
        self.assertIn("ERROR b retries", text)
        self.assertIn("WARN  a isolated".replace("  ", " "), text)

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.json"
            bad.write_text(json.dumps(spec_with([{"id": "a", "cmd": ["x"], "depends_on": ["a"]}])))
            self.assertEqual(call("validate", "--spec", str(bad))[0], 1)
            self.assertEqual(call("export", "airflow", "--spec", str(bad))[0], 1)
            (Path(d) / "junk.json").write_text("{nope")
            self.assertEqual(call("validate", "--spec", str(Path(d) / "junk.json"))[0], 2)
            self.assertEqual(call("export", "nosuch", "--spec", str(EXAMPLE))[0], 2)
        rc, out, _ = call("validate", "--spec", str(EXAMPLE), "--format", "json")
        self.assertEqual((rc, json.loads(out)), (0, []))


class RenderExportTests(unittest.TestCase):
    def setUp(self):
        self.spec = ds.load_spec(EXAMPLE)

    def test_topo_levels(self):
        self.assertEqual(ds.topo_levels(self.spec), [["extract_customers", "extract_orders"],
                                                     ["build_fact_orders"], ["dq_checks"], ["publish"]])

    def test_mermaid(self):
        m = ds.render_mermaid(self.spec)
        self.assertTrue(m.startswith("graph TD"))
        self.assertEqual(m.count("-->"), 4)

    def test_cron_conversions(self):
        self.assertEqual(ds.cron_to_aws("30 2 * * *"), "cron(30 2 * * ? *)")
        self.assertEqual(ds.cron_to_aws("0 6 * * 1-5"), "cron(0 6 ? * 2-6 *)")
        self.assertEqual(ds.cron_to_quartz("0 6 * * 0"), "0 0 6 ? * 1")
        with self.assertRaises(ds.BadInput):
            ds.cron_to_aws("0 6 1 * 1")

    def test_airflow_compiles(self):
        src = ds.export(self.spec, "airflow")
        compile(src, "dag.py", "exec")                          # syntax only; Airflow not installed
        self.assertIn("BashOperator", src)
        self.assertIn("{{ ds }}", src)
        self.assertIn("t['build_fact_orders'] >> t['dq_checks']", src)
        self.assertNotIn("import airflow.providers", src)

    def test_step_functions(self):
        asl = json.loads(ds.export(self.spec, "aws-sfn"))
        states = asl["States"]
        self.assertIn(asl["StartAt"], states)
        ends = [k for k, v in states.items() if v.get("End")]
        self.assertEqual(ends, ["publish"])
        for k, v in states.items():                              # every Next points at a real state
            if "Next" in v:
                self.assertIn(v["Next"], states)
        self.assertEqual(len(states["level_1"]["Branches"]), 2)
        self.assertEqual(states["dq_checks"].get("Retry"), None)  # retries 0 -> no Retry block

    def test_glue_workflow(self):
        g = json.loads(ds.export(self.spec, "aws-glue"))
        trig = {t["Name"]: t for t in g["triggers"]}
        self.assertEqual(trig["nightly_orders-start"]["Type"], "SCHEDULED")
        cond = trig["nightly_orders-after-build_fact_orders"]["Predicate"]["Conditions"]
        self.assertEqual(sorted(c["JobName"] for c in cond), ["<glue-job-extract-orders>", "extract_customers"])
        self.assertEqual(len(g["triggers"]), 4)

    def test_databricks(self):
        job = json.loads(ds.export(self.spec, "databricks"))
        tasks = {t["task_key"]: t for t in job["tasks"]}
        self.assertEqual(sorted(d["task_key"] for d in tasks["build_fact_orders"]["depends_on"]),
                         ["extract_customers", "extract_orders"])
        self.assertEqual(job["schedule"]["quartz_cron_expression"], "0 30 2 * * ?")
        self.assertIn("{{job.start_time.iso_date}}", tasks["publish"]["spark_python_task"]["parameters"])
        self.assertEqual(job["health"]["rules"][0]["value"], 7200)

    def test_cron(self):
        text = ds.export(self.spec, "cron", "/opt/example")
        line = [l for l in text.splitlines() if l.startswith("30 2")][0]
        self.assertIn("flock -n /tmp/dag-nightly_orders.lock", line)
        self.assertIn("cron/run_dag.py", line)

    def test_lineage_csv(self):
        with tempfile.TemporaryDirectory() as d:
            n, e = ds.render_lineage(self.spec, Path(d))
            with open(Path(d) / "nodes.csv", encoding="utf-8") as f:
                nodes = list(csv.DictReader(f))
            with open(Path(d) / "edges.csv", encoding="utf-8") as f:
                edges = list(csv.DictReader(f))
            self.assertEqual(len(nodes), n)
            ids = {r["id"] for r in nodes}
            for r in edges:
                self.assertIn(r["source"], ids)
                self.assertIn(r["target"], ids)
            types = {r["type"] for r in edges}
            self.assertEqual(types, {"contains", "triggers", "reads", "writes"})

    @unittest.skipUnless(BUILD_LINEAGE.exists(), "repo lineage builder not present")
    def test_lineage_builder_accepts_it(self):
        with tempfile.TemporaryDirectory() as d:
            ds.render_lineage(self.spec, Path(d) / "in")
            p = subprocess.run([sys.executable, str(BUILD_LINEAGE), "build", "--in", str(Path(d) / "in"),
                                "--out", str(Path(d) / "out")], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr[-800:])


class RunDagTests(unittest.TestCase):
    def run_dag(self, spec, *extra):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "dag.json"
            path.write_text(json.dumps(spec).replace("@D", Path(d).as_posix()))
            p = subprocess.run([sys.executable, str(RUN_DAG), "--spec", str(path), "--ds", "2026-12-18",
                                "--run-dir", str(Path(d) / "runs"), *extra],
                               capture_output=True, text=True, timeout=120)
            runs = list((Path(d) / "runs").glob("*.json"))
            rec = json.loads(runs[0].read_text()) if runs else None
            return p, rec

    def test_runs_in_topological_order(self):
        log = "import sys; open(sys.argv[1], 'a').write(sys.argv[2] + chr(10))"
        spec = spec_with([
            {"id": "c", "cmd": py(log) + ["@D/order.txt", "c-{ds}"], "depends_on": ["a", "b"]},
            {"id": "a", "cmd": py(log) + ["@D/order.txt", "a"]},
            {"id": "b", "cmd": py(log) + ["@D/order.txt", "b"], "depends_on": ["a"]},
        ])
        with tempfile.TemporaryDirectory() as d:
            for t in spec["tasks"]:
                t["cmd"] = [x.replace("@D", d) for x in t["cmd"]]
            path = Path(d) / "dag.json"
            path.write_text(json.dumps(spec))
            p = subprocess.run([sys.executable, str(RUN_DAG), "--spec", str(path), "--ds", "2026-12-18",
                                "--workers", "2"], capture_output=True, text=True, timeout=120)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertEqual((Path(d) / "order.txt").read_text().split(), ["a", "b", "c-2026-12-18"])

    def test_retry_failure_and_upstream_failed(self):
        flaky = ("import sys, pathlib; f = pathlib.Path(sys.argv[1]);"
                 " sys.exit(0) if f.exists() else (f.write_text('x'), sys.exit(1))")
        spec = spec_with([
            {"id": "flaky", "cmd": py(flaky) + ["@D/flag"], "retries": 1},
            {"id": "boom", "cmd": py("import sys; sys.exit(7)")},
            {"id": "after_boom", "cmd": py("print('never')"), "depends_on": ["boom"]},
            {"id": "after_flaky", "cmd": py("print('hello')"), "depends_on": ["flaky"]},
        ])
        p, rec = self.run_dag(spec)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        t = rec["tasks"]
        self.assertEqual((t["flaky"]["status"], t["flaky"]["attempts"]), ("success", 2))
        self.assertEqual((t["boom"]["status"], t["boom"]["rc"]), ("failed", 7))
        self.assertEqual(t["after_boom"]["status"], "upstream_failed")
        self.assertEqual(t["after_flaky"]["status"], "success")
        self.assertNotIn("never", p.stdout)

    def test_timeout_resume_and_lock(self):
        with tempfile.TemporaryDirectory() as d:
            state, flag = Path(d) / "state.json", Path(d) / "ok"
            gate = "import sys, pathlib; sys.exit(0 if pathlib.Path(sys.argv[1]).exists() else 1)"
            spec = spec_with([{"id": "first", "cmd": py("print(1)")},
                              {"id": "gated", "cmd": py(gate) + [str(flag)], "depends_on": ["first"]}])
            path = Path(d) / "dag.json"
            path.write_text(json.dumps(spec))
            args = [sys.executable, str(RUN_DAG), "--spec", str(path), "--state", str(state)]
            self.assertEqual(subprocess.run(args, capture_output=True).returncode, 1)
            flag.write_text("x")
            p = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout)
            self.assertIn("skip    first", p.stdout)
            lock = Path(d) / "dag.lock"
            lock.write_text("123")
            p = subprocess.run(args + ["--lock", str(lock)], capture_output=True, text=True)
            self.assertEqual(p.returncode, 1)
            self.assertIn("lock", p.stderr)
        spec = spec_with([{"id": "slow", "cmd": py("import time; time.sleep(5)"), "timeout_seconds": 1}])
        p, rec = self.run_dag(spec)
        self.assertEqual(p.returncode, 1)
        self.assertIn("timed out", rec["tasks"]["slow"]["stderr_tail"])

    def test_bad_spec_exit_2(self):
        p, _ = self.run_dag(spec_with([{"id": "a", "cmd": ["x"], "depends_on": ["b"]},
                                       {"id": "b", "cmd": ["x"], "depends_on": ["a"]}]))
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
