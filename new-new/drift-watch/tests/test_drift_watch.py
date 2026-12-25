import contextlib
import csv
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import drift_watch as dw  # noqa: E402
from _kitpath import resolve  # noqa: E402

FX = HERE / "fixtures"


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = dw.main(list(args))
    return code, out.getvalue()


def classes(path, cfg=None):
    rep = dw.build(dw.read_input(str(path)), dw.load_config(cfg), "x", "2026-12-18")
    return {r["address"]: r["class"] for r in rep["drift"]}, rep


class TestDiff(unittest.TestCase):
    def test_paths(self):
        self.assertEqual(dw.diff_paths({"a": 1, "b": {"c": [1, 2]}}, {"a": 1, "b": {"c": [1, 3]}}), ["b.c[1]"])
        self.assertEqual(dw.diff_paths({"l": [1]}, {"l": [1, 2]}), ["l"])
        self.assertEqual(dw.diff_paths({"x": None}, {"x": ""}), [])
        self.assertEqual(dw.diff_paths({"p": '{"a":1,"b":2}'}, {"p": '{\n "b": 2, "a": 1}'}), [])


class TestPlanJson(unittest.TestCase):
    def test_classification(self):
        c, rep = classes(FX / "drift_plan.json")
        self.assertEqual(c["aws_security_group.web"], "security")
        self.assertEqual(c["aws_db_instance.main"], "security")
        self.assertEqual(c["aws_s3_bucket.logs"], "noise")
        self.assertEqual(c["aws_iam_role_policy.reader"], "noise")        # reformatted JSON only
        self.assertEqual(c["module.app.aws_lambda_function.worker"], "config")  # last_modified ignored
        self.assertEqual(c["aws_cloudwatch_log_group.app"], "config")
        self.assertEqual(rep["counts"], {"security": 2, "config": 2, "noise": 2})

    def test_values_never_printed(self):
        code, out = run("--input", str(FX / "drift_plan.json"), "--format", "json")
        self.assertEqual(code, 1)
        self.assertNotIn("not-real", out)
        self.assertNotIn("0.0.0.0/0", out)

    def test_config_override(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.json"
            cfg.write_text(json.dumps({"security": {"attributes": [r"memory_size"]}}))
            c, _ = classes(FX / "drift_plan.json", str(cfg))
            self.assertEqual(c["module.app.aws_lambda_function.worker"], "security")
            self.assertEqual(c["aws_security_group.web"], "security")   # still a security type
            cfg.write_text(json.dumps({"security": {"attributes": ["(bad"]}}))
            self.assertEqual(run("--input", str(FX / "drift_plan.json"), "--config", str(cfg))[0], 2)


class TestStream(unittest.TestCase):
    def test_jsonl(self):
        c, rep = classes(FX / "drift.jsonl")
        self.assertEqual(c, {"aws_security_group.web": "security", "module.app.aws_lambda_function.worker": "config",
                             "aws_cloudwatch_log_group.app": "config"})
        self.assertIn("deleted", [r for r in rep["drift"] if r["address"] == "aws_cloudwatch_log_group.app"][0]["why"])

    def test_clean_exits_zero(self):
        code, out = run("--input", str(FX / "clean.jsonl"))
        self.assertEqual(code, 0)
        self.assertIn("No drift.", out)

    def test_bad_stream(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.jsonl"
            p.write_text('{"type":"version"}\nnot json\n')
            self.assertEqual(run("--input", str(p))[0], 2)
            p.write_text('{"type":"diagnostic","@level":"error","@message":"Error: no credentials"}\n')
            self.assertEqual(run("--input", str(p))[0], 2)
            p.write_text(json.dumps({"format_version": "1.2"}))
            self.assertEqual(run("--input", str(p))[0], 2)


class TestIssueDraft(unittest.TestCase):
    def test_csv_matches_github_issues_contract(self):
        with tempfile.TemporaryDirectory() as d:
            code, _ = run("--input", str(FX / "drift_plan.json"), "--issue-draft", d, "--date", "2026-12-18")
            self.assertEqual(code, 1)
            with open(Path(d) / "drift-issues.csv", newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual([r["id"] for r in rows], ["DRIFT-SEC-20261218", "DRIFT-CON-20261218"])
            self.assertEqual(set(rows[0]), {"id", "title", "labels", "body"})
            self.assertIn("aws_security_group.web", rows[0]["body"])
            self.assertNotIn("aws_s3_bucket.logs", rows[0]["body"] + rows[1]["body"])   # noise is not an issue
            self.assertIn("Security drift", (Path(d) / "drift-issue.md").read_text(encoding="utf-8"))


class TestShared(unittest.TestCase):
    def test_tfjson_identical_to_sibling(self):
        folder = resolve("policy-check", start=ROOT, optional=True, fallback="skipping the copy comparison")
        if folder is None:
            self.skipTest("policy-check not found through the registry")
        self.assertEqual((ROOT / "_tfjson.py").read_bytes(), (folder / "_tfjson.py").read_bytes())


if __name__ == "__main__":
    unittest.main()
