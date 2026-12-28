import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

MODULE = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(MODULE))
import pipeline_lint as pl  # noqa: E402
from _kitpath import resolve  # noqa: E402

RULES = pl.load_rules()


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = pl.main(argv)
    return code, out.getvalue(), err.getvalue()


def found(path, cfg=None, kind=None):
    return {(f["line"], f["rule"]) for f in pl.lint([str(path)], cfg or pl.load_config(None), RULES, kind)}


class GitHubActionsTests(unittest.TestCase):
    def test_bad_workflow_hits_every_rule(self):
        got = found(FIX / "bad/.github/workflows/bad.yml")
        expected = {(5, "GHA004"), (7, "GHA007"), (10, "GHA001"), (10, "GHA009"), (12, "GHA005"), (15, "GHA006"),
                    (17, "GHA002"), (18, "GHA001"), (19, "GHA008"), (23, "GHA006")}
        self.assertEqual(got, expected)

    def test_permissions_rules(self):
        self.assertEqual(found(FIX / "bad/.github/workflows/noperms.yml"), {(3, "GHA003"), (8, "GHA003")})
        self.assertEqual(found(FIX / "bad/.github/workflows/topwrite.yml"), {(3, "GHA004")})  # line 15 suppressed

    def test_good_workflow_is_clean(self):
        self.assertEqual(found(FIX / "good"), set())

    def test_allowlist_config_and_disable(self):
        cfg = pl.load_config(None)
        cfg["allowed_owners"] = ["actions", "someone"]
        cfg["disable"] = ["GHA007"]
        cfg["ignore"] = [{"rule": "GHA005", "path": "*bad.yml"}]
        got = {r for _, r in found(FIX / "bad/.github/workflows/bad.yml", cfg)}
        self.assertNotIn("GHA002", got)
        self.assertNotIn("GHA007", got)
        self.assertNotIn("GHA005", got)
        self.assertIn("GHA001", got)

    def test_indentless_steps_and_block_run(self):
        text = ("on: push\npermissions:\n  contents: read\njobs:\n  a:\n    runs-on: x\n    timeout-minutes: 1\n"
                "    steps:\n    - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n"
                "      with:\n        persist-credentials: false\n    - run: >\n        echo ${{ github.event.issue.title }}\n")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".github" / "workflows"
            p.mkdir(parents=True)
            (p / "w.yml").write_text(text, encoding="utf-8")
            self.assertEqual(found(p / "w.yml"), {(13, "GHA006")})


class OtherVendorTests(unittest.TestCase):
    def test_azure(self):
        self.assertEqual(found(FIX / "bad/azure-pipelines.yml"),
                         {(4, "ADO001"), (10, "ADO001"), (17, "ADO002"), (22, "ADO003")})

    def test_gitlab(self):
        self.assertEqual(found(FIX / "bad/.gitlab-ci.yml"), {(2, "GL001"), (3, "GL003"), (8, "GL002"), (11, "GL002")})

    def test_jenkins(self):
        self.assertEqual(found(FIX / "bad/Jenkinsfile"), {(1, "JK001"), (2, "JK001"), (9, "JK002"), (12, "JK002")})


class CliTests(unittest.TestCase):
    def test_text_and_json_output(self):
        code, out, _ = run([str(FIX / "bad/Jenkinsfile")])
        self.assertEqual(code, 1)
        self.assertRegex(out.splitlines()[0], r"Jenkinsfile:1 JK001 @Library")
        code, out, _ = run([str(FIX / "bad/Jenkinsfile"), "--format", "json"])
        data = json.loads(out)
        self.assertEqual({d["rule"] for d in data}, {"JK001", "JK002"})
        self.assertEqual(set(data[0]), {"path", "line", "rule", "kind", "message"})

    def test_exit_codes(self):
        self.assertEqual(run([str(FIX / "good")])[0], 0)
        self.assertEqual(run([str(FIX / "nope")])[0], 2)
        self.assertEqual(run([str(FIX / "good"), "--config", str(FIX / "nope.json")])[0], 2)
        self.assertEqual(run([])[0], 2)
        self.assertEqual(run([str(MODULE / "pipeline-lint.example.json"), "--format", "json"])[0], 0)

    def test_list_rules(self):
        code, out, _ = run(["--list-rules"])
        self.assertEqual(code, 0)
        for rid in ("GHA001", "GHA009", "ADO001", "GL001", "JK002"):
            self.assertIn(rid, out)

    def test_sibling_ci_entrypoint_wrappers(self):
        """Lint the toolkit's own CI wrappers: only the deliberate <digest> placeholder should fire."""
        sib = resolve("ci-entrypoint", start=MODULE, optional=True, fallback="skipping the wrapper lint test")
        if sib is None:
            self.skipTest("ci-entrypoint not found through the registry")
        targets = [str(sib / d) for d in ("github-actions", "azure-devops", "gitlab", "jenkins")]
        got = {(Path(f["path"]).name, f["rule"]) for f in pl.lint(targets, pl.load_config(None), RULES)}
        self.assertEqual(got, {("ci-template.yml", "GL002")})


class CtxTests(unittest.TestCase):
    def test_comment_stripping_respects_quotes(self):
        c = pl.Ctx("x", "a: 'b # not comment'  # real\nb: c#d\n")
        self.assertEqual(c.content(0), "a: 'b # not comment'")
        self.assertEqual(c.content(1), "b: c#d")

    def test_children_of_list_item(self):
        c = pl.Ctx("x", "steps:\n  - name: a\n    uses: x\n    with:\n      k: v\n  - run: b\n")
        self.assertEqual(set(c.children(1)), {"name", "uses", "with"})
        self.assertEqual(c.items(0), [1, 5])


if __name__ == "__main__":
    unittest.main()
