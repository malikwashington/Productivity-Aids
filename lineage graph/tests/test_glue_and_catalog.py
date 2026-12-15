"""Tests for the Glue inventory and the catalog harvest feeders, with fake AWS clients and no database."""
import contextlib
import csv
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GLUE = os.path.join(ROOT, "glue-inventory")
CATALOG = os.path.join(ROOT, "catalog-harvest")
HAVE_GLUE_DEPS = all(importlib.util.find_spec(m) for m in ("botocore", "boto3", "tqdm", "dotenv", "pandas"))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def rows(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def glue_modules():
    if GLUE not in sys.path:
        sys.path.insert(0, GLUE)
    import modules
    return modules


# ----------------------------------------------------------------------------- fake AWS
def client_error(code):
    from botocore.exceptions import ClientError
    return ClientError({"Error": {"Code": code, "Message": code}}, "Call")


class FakeGlue:
    """Workflows, jobs and scripts the test sets up; an exception in place of a value is raised."""

    def __init__(self, workflows=(), jobs=None, scripts=None, runs=None):
        self.workflows, self.jobs, self.scripts, self.runs = dict(workflows), jobs or {}, scripts or {}, runs or {}

    def client(self, name, region_name=None):
        return self

    def get_workflow(self, Name, IncludeGraph=True):
        wf = self.workflows[Name]
        if isinstance(wf, Exception):
            raise wf
        nodes = [{"Type": "JOB", "Name": j} for j in wf]
        return {"Workflow": {"Name": Name, "Graph": {"Nodes": nodes, "Edges": []}}}

    def get_job(self, JobName):
        if isinstance(self.jobs.get(JobName), Exception):
            raise self.jobs[JobName]
        return {"Job": {"Command": {"ScriptLocation": f"s3://bucket/{JobName}.py"}}}

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.scripts[Key[:-3]].encode("utf-8"))}

    def get_job_runs(self, JobName, MaxResults=1):
        return {"JobRuns": [{"JobRunState": "SUCCEEDED", "Arguments": self.runs.get(JobName, {})}]}


@unittest.skipUnless(HAVE_GLUE_DEPS, "needs boto3, tqdm, python-dotenv, pandas")
class GlueTest(unittest.TestCase):
    def setUp(self):
        self.m = glue_modules()
        self.m.set_verbosity("quiet")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        patcher = mock.patch.object(self.m.config, "SECONDARY_SCRIPTS_PATH", "")
        patcher.start(); self.addCleanup(patcher.stop)

    def process(self, aws, workflows, action="skip"):
        with self.assertLogs("glue_docs", level="INFO") as logs:
            stats = self.m.process_workflows(aws, "dev", scripts_path=self.tmp, workflow_list=workflows,
                                             missing_workflow_action=action)
        return stats, "\n".join(logs.output)

    def graph(self, wf):
        with open(os.path.join(self.tmp, "dev", wf, "dependency_graph.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_access_error_counts_as_an_error_and_gets_no_placeholder(self):
        aws = FakeGlue({"wf_gone": client_error("EntityNotFoundException"),
                        "wf_denied": client_error("ExpiredTokenException")})
        stats, _ = self.process(aws, ["wf_gone", "wf_denied"], action="create-placeholder")
        self.assertEqual((stats["not_found"], stats["errors"], stats["successful"]), (1, 1, 0))
        self.assertEqual(self.graph("wf_gone")["error"], "Workflow not found in AWS Glue")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "dev", "wf_denied")))

    def test_failed_download_is_reported_and_the_old_script_is_not_read(self):
        old = os.path.join(self.tmp, "dev", "wf1")
        os.makedirs(old)
        with open(os.path.join(old, "job_a.py"), "w") as f:
            f.write('spark.sql("INSERT INTO stale_target SELECT 1")\n')
        aws = FakeGlue({"wf1": ["job_a"]}, jobs={"job_a": client_error("AccessDeniedException")})
        stats, log = self.process(aws, ["wf1"])
        self.assertNotIn("already present", log)
        self.assertIn("1 job script download(s) failed", log)
        self.assertEqual(stats["failed_downloads"], 1)
        job = self.graph("wf1")["jobs"][0]
        self.assertEqual(job["target_tables"], [])
        self.assertIn("could not be downloaded", job["lineage_note"])

    def test_a_workflow_counts_once_however_many_output_folders(self):
        second = os.path.join(self.tmp, "copy")
        aws = FakeGlue({"wf1": ["job_a"]}, scripts={"job_a": "x = 1\n"})
        with mock.patch.object(self.m.config, "SECONDARY_SCRIPTS_PATH", second):
            stats, _ = self.process(aws, ["wf1"])
        self.assertEqual((stats["total"], stats["successful"], stats["errors"]), (1, 1, 0))
        self.assertTrue(os.path.exists(os.path.join(second, "dev", "wf1", "dependency_graph.json")))
        self.assertEqual(stats["written_folders"], ["wf1"])

    def test_master_dag_takes_only_the_folders_it_is_given(self):
        for wf in ("current", "left_from_last_month"):
            os.makedirs(os.path.join(self.tmp, "dev", wf))
            with open(os.path.join(self.tmp, "dev", wf, "dependency_graph.json"), "w") as f:
                json.dump({"workflow_name": wf, "jobs": [{"name": f"job_{wf}"}]}, f)
        with self.assertLogs("glue_docs", level="INFO"):
            self.assertTrue(self.m.create_master_dag("dev", self.tmp, folders=["current"]))
        with open(os.path.join(self.tmp, "dev", "master_dependency_graph.json")) as f:
            dag = json.load(f)
        self.assertEqual(dag["workflow_list"], ["current"])
        self.assertEqual([j["name"] for j in dag["all_jobs"]], ["job_current"])

    def test_argument_keys_are_read_by_whole_word(self):
        aws = FakeGlue(runs={"j": {"--custom_table": "a_tbl", "--target_table": "b_tbl", "--source_database": "db1",
                                   "--schema": "s1", "--to_date": "2026-01-01", "--outputTable": "c_tbl"}})
        info = self.m.get_runtime_table_lineage(aws, "j")
        self.assertEqual(info["tables"], {"sources": ["a_tbl"], "targets": ["b_tbl", "c_tbl"]})
        self.assertEqual(info["arguments"]["source_database"], "db1")  # recorded, not a table
        self.assertNotIn("to_date", info["arguments"])

    def test_names_only_in_the_run_arguments_are_kept_apart_from_the_script(self):
        script = os.path.join(self.tmp, "j.py")
        with open(script, "w") as f:
            f.write('spark.sql("INSERT INTO b_tbl SELECT * FROM a_tbl")\n')
        aws = FakeGlue(runs={"j": {"--target_table": "b_tbl", "--source_table": "z_tbl"}})
        lin = self.m.get_complete_job_lineage(aws, "j", script)
        self.assertEqual(sorted(lin["source_tables"]), ["a_tbl", "z_tbl"])
        self.assertEqual(lin["argument_tables"], [{"table": "z_tbl", "role": "sources", "argument": "--source_table=z_tbl"}])

    def test_exit_code_is_one_when_an_environment_had_errors(self):
        main = load("glue_main_under_test", os.path.join(GLUE, "main.py"))
        ok = {"total": 2, "successful": 2, "not_found": 0, "errors": 0}
        self.assertEqual(main.exit_code({"dev": ok, "uat": {"status": "skipped", "reason": "no profile"}}), 0)
        self.assertEqual(main.exit_code({"dev": ok, "prod": dict(ok, errors=1)}), 1)
        self.assertEqual(main.exit_code({"dev": dict(ok, failed_downloads=3)}), 1)
        self.assertEqual(main.exit_code({"dev": dict(ok, not_found=1)}), 0)


class GlueStaticTest(unittest.TestCase):
    """Parts of the Glue inventory that need no third-party package."""

    def test_python_import_after_a_docstring_is_not_a_table(self):
        lineage = load("glue_lineage_under_test", os.path.join(GLUE, "modules", "lineage.py"))
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "job.py")
            with open(p, "w") as f:
                f.write('"""Load the orders."""\nfrom awsglue_utils import helpers\n'
                        'q = "SELECT * FROM sales.fact_order JOIN sales.dim_date ON 1=1"\n'
                        'spark.sql("INSERT INTO sales.agg_order " + q)\n')
            got = lineage.extract_table_lineage(p)
        self.assertEqual(got["sources"], ["sales.dim_date", "sales.fact_order"])
        self.assertEqual(got["targets"], ["sales.agg_order"])

    def test_feeder_labels_argument_tables_and_gives_standalone_jobs_no_workflow(self):
        conv = load("glue_to_lineage_under_test", os.path.join(GLUE, "glue_to_lineage.py"))
        dag = {"environment": "DEV", "workflow_list": ["wf1"], "all_jobs": [
            {"name": "load", "workflow": "wf1", "source_tables": ["a_tbl", "z_tbl"], "target_tables": ["b_tbl"],
             "argument_tables": [{"table": "z_tbl", "role": "sources", "argument": "--source_table=z_tbl"}]},
            {"name": "solo", "workflow": "Standalone", "source_tables": [], "target_tables": ["c_tbl"]}]}
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "master.json")
            with open(p, "w") as f:
                json.dump(dag, f)
            with contextlib.redirect_stdout(io.StringIO()):
                conv.main(["--dag", p, "--out", tmp])
            edges = {(e["source"], e["target"]): (e["certainty"], e["evidence"]) for e in rows(os.path.join(tmp, "edges.csv"))}
            node_ids = {n["id"] for n in rows(os.path.join(tmp, "nodes.csv"))}
        self.assertEqual(edges[("z_tbl", "job:load")], ("job argument", "--source_table=z_tbl"))
        self.assertEqual(edges[("a_tbl", "job:load")], ("script", "dev/wf1/load.py"))
        self.assertIn("wf:wf1", node_ids)
        self.assertNotIn("wf:Standalone", node_ids)
        self.assertNotIn(("wf:Standalone", "job:solo"), edges)


def write(folder, name, header, data):
    with open(os.path.join(folder, name), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(data)


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.conv = load("catalog_to_lineage_under_test", os.path.join(CATALOG, "catalog_to_lineage.py"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def harvest(self, name, tables, procs=(), columns=()):
        d = os.path.join(self.tmp, name); os.makedirs(d)
        write(d, "tables.csv", ["table_schema", "table_name", "table_type"], [[s, t, "BASE TABLE"] for s, t in tables])
        write(d, "procedures.csv", ["schema_name", "procedure_name", "definition"], procs)
        write(d, "columns.csv", ["table_schema", "table_name", "column_name", "data_type"], columns)
        with open(os.path.join(d, "summary.json"), "w") as f:
            json.dump({"kind": "redshift", "database": "dw", "env": name}, f)
        return d

    def convert(self, *folders):
        out = os.path.join(self.tmp, "out")
        argv = [x for d in folders for x in ("--catalog", d)] + ["--out", out]
        with contextlib.redirect_stdout(io.StringIO()):
            self.conv.main(argv)
        return out

    def test_procedure_that_reads_and_writes_a_table_gets_both_edges(self):
        body = ("insert into s.orders select * from s.orders o join s.items i on o.id = i.id; "
                "update s.totals set n = (select count(*) from dw.s.archive)")
        d = self.harvest("dev", [("s", "orders"), ("s", "items"), ("s", "totals"), ("s", "archive")],
                         procs=[["s", "sp_load", body]])
        edges = {(e["source"], e["target"], e["type"]) for e in rows(os.path.join(self.convert(d), "edges.csv"))}
        self.assertEqual(edges, {("s.sp_load", "s.orders", "writes"), ("s.orders", "s.sp_load", "reads"),
                                 ("s.items", "s.sp_load", "reads"), ("s.sp_load", "s.totals", "writes"),
                                 ("s.archive", "s.sp_load", "reads")})

    def test_a_column_in_two_catalogs_is_listed_once(self):
        a = self.harvest("dev", [("s", "orders")], columns=[["s", "orders", "id", "int"]])
        b = self.harvest("prod", [("s", "orders")], columns=[["s", "orders", "ID", "int"], ["s", "orders", "amount", "numeric"]])
        cols = rows(os.path.join(self.convert(a, b), "columns.csv"))
        self.assertEqual([(c["name"], c["known_from"]) for c in cols],
                         [("id", "redshift:dw:dev;redshift:dw:prod"), ("amount", "redshift:dw:prod")])


class RedshiftConnectionTest(unittest.TestCase):
    def setUp(self):
        with mock.patch.dict(sys.modules, {"redshift_connector": types.ModuleType("redshift_connector")}):
            self.h = load("harvest_redshift_under_test", os.path.join(CATALOG, "harvest_redshift_catalog.py"))

    def test_jdbc_url_of_another_shape_is_a_clear_error(self):
        env = {"REDSHIFT_JDBC_URL": "jdbc:redshift:iam://cluster/dev", "REDSHIFT_USER": "u", "REDSHIFT_PASSWORD": "p"}
        with mock.patch.dict(os.environ, env, clear=True), self.assertRaises(SystemExit) as cm:
            self.h.load_connection(None)
        self.assertIn("REDSHIFT_JDBC_URL", str(cm.exception))

    def test_environment_is_guessed_from_whole_host_name_parts(self):
        self.assertEqual(self.h.guess_env("evaluation.abc.redshift.amazonaws.com"), "unknown")
        self.assertEqual(self.h.guess_env("acme-uat.abc.redshift.amazonaws.com"), "uat")
        self.assertEqual(self.h.guess_env("acme-dev.abc.redshift.amazonaws.com"), "dev")
        self.assertEqual(self.h.guess_env("prod1.abc.redshift.amazonaws.com"), "prod")


if __name__ == "__main__":
    unittest.main()
