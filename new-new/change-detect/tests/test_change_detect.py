import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parent.parent
EXAMPLE = str(MODULE / "change-detect.example.json")
sys.path.insert(0, str(MODULE))
import change_detect as cd  # noqa: E402
from _kitpath import resolve  # noqa: E402


def run(argv, env=None):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err), mock.patch.dict(os.environ, env or {}):
        code = cd.main(argv)
    return code, out.getvalue(), err.getvalue()


def names(*files):
    code, out, err = run(["--config", EXAMPLE, "--files", *files])
    assert code == 0, err
    return json.loads(out)


class GlobTests(unittest.TestCase):
    def test_semantics(self):
        r = cd.glob_to_re
        self.assertTrue(r("libs/core/**").match("libs/core/a/b.py"))
        self.assertTrue(r("**/*.md").match("README.md"))
        self.assertTrue(r("**/*.md").match("a/b/c.md"))
        self.assertFalse(r("sql/*.sql").match("sql/a/b.sql"))
        self.assertTrue(r("sql/**/*.sql").match("sql/b.sql"))
        self.assertFalse(r("libs/core/**").match("libs/core2/x"))
        self.assertTrue(r("a?.txt").match("ab.txt"))
        self.assertFalse(r("a.txt").match("aXtxt"))


class DetectTests(unittest.TestCase):
    def test_transitive_dependents(self):
        self.assertEqual(names("libs/core/util.py"), ["api", "lib-core", "web", "worker"])
        self.assertEqual(names("services/api/main.py"), ["api", "web"])
        self.assertEqual(names("apps/web/index.ts"), ["web"])

    def test_global_trigger_and_ignore(self):
        self.assertEqual(names("ci.json"), ["api", "lib-core", "warehouse", "web", "worker"])
        self.assertEqual(names(".github/workflows/x.yml"), ["api", "lib-core", "warehouse", "web", "worker"])
        self.assertEqual(names("libs/core/README.md", "docs/guide.txt"), [])
        self.assertEqual(names("./sql/marts/f.sql"), ["warehouse"])
        self.assertEqual(names("sql\\marts\\g.sql"), ["warehouse"])

    def test_nothing_changed_and_explain(self):
        code, out, err = run(["--config", EXAMPLE, "--files", "random.txt", "--explain"])
        self.assertEqual((code, json.loads(out)), (0, []))
        self.assertIn("(no module)", err)
        code, out, err = run(["--config", EXAMPLE, "--files", "services/api/a.py", "--explain"])
        self.assertIn("web                      depends on api", err)

    def test_all(self):
        code, out, _ = run(["--config", EXAMPLE, "--all"])
        self.assertEqual(len(json.loads(out)), 5)

    def test_files_from_stdin(self):
        with mock.patch("sys.stdin", io.StringIO("services/worker/a.py\n\n")):
            code, out, _ = run(["--config", EXAMPLE, "--files-from", "-"])
        self.assertEqual(json.loads(out), ["worker"])


class FormatTests(unittest.TestCase):
    def test_matrix_formats(self):
        code, out, _ = run(["--config", EXAMPLE, "--files", "services/api/x", "--format", "matrix"])
        m = json.loads(out)
        self.assertEqual(m["include"][0], {"module": "api", "path": "services/api", "stack": "python"})
        code, out, _ = run(["--config", EXAMPLE, "--files", "services/api/x", "--format", "ado-matrix"])
        self.assertEqual(json.loads(out)["web"], {"module": "web", "path": "apps/web", "stack": "node"})

    def test_github_output(self):
        with tempfile.TemporaryDirectory() as d:
            ghout = Path(d) / "out.txt"
            ghout.write_text("", encoding="utf-8")
            code, out, _ = run(["--config", EXAMPLE, "--files", "apps/web/a", "--format", "github-output"],
                               {"GITHUB_OUTPUT": str(ghout)})
            text = ghout.read_text(encoding="utf-8")
        self.assertIn('modules=["web"]', text)
        self.assertIn("any=true", text)
        self.assertIn('matrix={"include": [{"module": "web"', text)
        code, out, _ = run(["--config", EXAMPLE, "--files", "x", "--format", "github-output"], {"GITHUB_OUTPUT": ""})
        self.assertIn("any=false", out)

    def test_gitlab_child(self):
        code, out, _ = run(["--config", EXAMPLE, "--files", "services/api/a", "--format", "gitlab-child"])
        self.assertIn("api:\n  extends: .module-job", out)
        self.assertIn('MODULE_PATH: "services/api"', out)
        self.assertIn("  - local: ci/gitlab/module-job.yml", out)
        code, out, _ = run(["--config", EXAMPLE, "--files", "nothing", "--format", "gitlab-child"])
        self.assertIn("nothing-changed:", out, "a child pipeline needs at least one job")


class ErrorTests(unittest.TestCase):
    def cfg(self, data):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = Path(d) / "c.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        return str(p)

    def test_bad_configs(self):
        for data in ({}, {"modules": {"a": {"paths": []}}}, {"modules": {"a": {"paths": ["x"], "depends_on": ["b"]}}},
                     {"modules": {"a b": {"paths": ["x"]}}}, {"modules": {"a": {"paths": ["x"], "depends_on": ["a"]}}}):
            self.assertEqual(run(["--config", self.cfg(data), "--all"])[0], 2, data)

    def test_exactly_one_source(self):
        self.assertEqual(run(["--config", EXAMPLE])[0], 2)
        self.assertEqual(run(["--config", EXAMPLE, "--all", "--files", "a"])[0], 2)
        self.assertEqual(run(["--config", EXAMPLE, "--base=--upload-pack=x"])[0], 2)

    def test_cycle_is_tolerated(self):
        cfg = self.cfg({"modules": {"a": {"paths": ["a/**"], "depends_on": ["b"]}, "b": {"paths": ["b/**"], "depends_on": ["a"]}}})
        code, out, _ = run(["--config", cfg, "--files", "a/x"])
        self.assertEqual(json.loads(out), ["a", "b"])


class GitTests(unittest.TestCase):
    def test_base_head_uses_merge_base(self):
        repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repo, True)
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]

        def git(*a):
            subprocess.run(g + list(a), cwd=repo, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        git("init", "-q", "-b", "main")
        (repo / "libs/core").mkdir(parents=True)
        (repo / "libs/core/a.py").write_text("1\n")
        git("add", ".")
        git("commit", "-q", "-m", "init")
        git("checkout", "-q", "-b", "feat/x")
        (repo / "apps/web").mkdir(parents=True)
        (repo / "apps/web/i.ts").write_text("1\n")
        git("add", ".")
        git("commit", "-q", "-m", "web")
        git("checkout", "-q", "main")
        (repo / "libs/core/a.py").write_text("2\n")   # a later commit on main must not count
        git("commit", "-q", "-am", "core")
        cwd = os.getcwd()
        os.chdir(repo)
        try:
            code, out, err = run(["--config", EXAMPLE, "--base", "main", "--head", "feat/x"])
            bad = run(["--config", EXAMPLE, "--base", "nope-ref"])
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), ["web"])
        self.assertEqual(bad[0], 2)


class VendorSnippetTests(unittest.TestCase):
    """Snippets are not executed here; line scans pin what matters."""

    def test_snippets_call_change_detect_and_consume_output(self):
        gha = (MODULE / "github-actions/changes.yml").read_text(encoding="utf-8")
        self.assertIn("fromJSON(needs.detect.outputs.matrix)", gha)
        self.assertIn("--format github-output", gha)
        self.assertIn("persist-credentials: false", gha)
        self.assertIn("fetch-depth: 0", gha)
        for line in gha.splitlines():
            if line.strip().startswith("run:"):
                self.assertNotIn("${{", line)
        ado = (MODULE / "azure-devops/changes.yml").read_text(encoding="utf-8")
        self.assertIn("isOutput=true", ado)
        self.assertIn("$[ dependencies.detect.outputs['changes.matrix'] ]", ado)
        gl = (MODULE / "gitlab/.gitlab-ci.yml").read_text(encoding="utf-8")
        self.assertIn("artifact: child-pipeline.yml", gl)
        self.assertIn("--format gitlab-child", gl)
        self.assertIn(".module-job:", (MODULE / "gitlab/module-job.yml").read_text(encoding="utf-8"))
        jf = (MODULE / "jenkins/Jenkinsfile").read_text(encoding="utf-8")
        self.assertIn("parallel branches", jf)
        self.assertIn("--format matrix", jf)

    def test_sibling_pipeline_lint(self):
        folder = resolve("pipeline-lint", start=MODULE, optional=True, fallback="skipping the sibling lint test")
        if folder is None:
            self.skipTest("pipeline-lint not found through the registry")
        lint = folder / "pipeline_lint.py"
        p = subprocess.run([sys.executable, str(lint), str(MODULE / "github-actions"), str(MODULE / "azure-devops"),
                            str(MODULE / "jenkins"), "--format", "json"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(json.loads(p.stdout.decode()), [], p.stdout.decode())


if __name__ == "__main__":
    unittest.main()
