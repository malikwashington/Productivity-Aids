import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from devtools._kitpath import resolve

HERE = Path(__file__).resolve().parent

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
SCRIPT = TEMPLATES / "ci" / "one_file_per_commit.sh"


class WorkflowTemplateTests(unittest.TestCase):
    """The hardening every workflow template is meant to carry, checked as text: a
    copied workflow loses it silently when one is edited and the others are not."""

    def workflows(self):
        found = sorted((TEMPLATES / "ci" / "github").glob("*.yml"))
        self.assertEqual([p.name for p in found],
                         ["lint.yml", "one-file-per-commit.yml", "pins.yml", "tests.yml"])
        return [(p.name, p.read_text(encoding="utf-8")) for p in found]

    USES_LINE = r"^uses: [\w.-]+/[\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$"

    def check_hardened(self, text):
        """The template-specific hardening that pipeline-lint's looser rules do not pin."""
        self.assertIn("permissions:\n  contents: read\n", text)
        self.assertIn("cancel-in-progress: true", text)
        # A tag can be moved to other code (the 2025 tj-actions compromise did exactly
        # that); a full commit SHA cannot. The comment names the release, on every action.
        for line in re.findall(r"uses: .*", text):
            self.assertRegex(line, self.USES_LINE)
        self.assertNotIn("\t", text)

    def test_each_workflow_is_hardened(self):
        # Timeouts, SHA pins and persist-credentials are pipeline-lint's rules
        # (test_templates_pass_pipeline_lint).
        for name, text in self.workflows():
            with self.subTest(name):
                self.check_hardened(text)

    def test_hardening_asserts_fail_on_a_bad_copy(self):
        text = dict(self.workflows())["tests.yml"]
        sha = "3d3c42e5aac5ba805825da76410c181273ba90b1"
        bad = {
            "write permission": text.replace("permissions:\n  contents: read\n", "permissions:\n  contents: write\n"),
            "empty permissions": text.replace("permissions:\n  contents: read\n", "permissions: {}\n"),
            "no comment": text.replace("@%s # v7.0.1" % sha, "@%s" % sha, 1),
            "double space": text.replace("@%s # v7.0.1" % sha, "@%s  # v7.0.1" % sha, 1),
            "vX comment": text.replace("@%s # v7.0.1" % sha, "@%s # v7" % sha, 1),
        }
        bad["setup-uv no comment"] = re.sub(r"(uses: astral-sh/\S+@[0-9a-f]{40}) # v\S+", r"\1", text)
        for label, mutated in bad.items():
            with self.subTest(label):
                self.assertNotEqual(mutated, text)
                with self.assertRaises(AssertionError):
                    self.check_hardened(mutated)

    def test_templates_pass_pipeline_lint(self):
        lint_dir = resolve("pipeline-lint", start=HERE)
        spec = importlib.util.spec_from_file_location(
            "pipeline_lint", resolve("pipeline-lint", "pipeline_lint", start=HERE))
        lint = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(lint_dir))
        try:
            spec.loader.exec_module(lint)
        finally:
            sys.path.remove(str(lint_dir))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = lint.main([str(TEMPLATES / "ci" / "github"),
                              "--config", str(lint_dir / "pipeline-lint.example.json")])
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())

    def test_jobs_that_run_project_code_check_the_tree_is_unchanged(self):
        for name, text in self.workflows():
            if name != "one-file-per-commit.yml":
                with self.subTest(name):
                    self.assertIn("git status --porcelain", text)

    def test_tests_workflow_pins_the_interpreter_and_watches_leaks(self):
        text = dict(self.workflows())["tests.yml"]
        self.assertIn('test "$(python --version)" = "Python $PYTHON_VERSION"', text)
        self.assertIn("--fail-on-resource-warning", text)
        self.assertIn('--audit-dir "$RUNNER_TEMP', text)

    def test_no_run_step_pipes_a_command_into_another(self):
        # A run step without `shell: bash` gets `bash -e`, not `-o pipefail`: in
        # `python -m unittest ... | tee log` the exit status is tee's, so failing tests pass.
        for name, text in self.workflows():
            for block in re.findall(r"run: \|\n((?:          .*\n|\n)+)", text):
                for line in block.splitlines():
                    with self.subTest(name, line=line.strip()):
                        self.assertNotRegex(line, r"[^|]\|[^|]")

    def test_lint_names_its_rules(self):
        text = dict(self.workflows())["lint.yml"]
        for flag in ("--isolated", "--no-cache", "--select ", "--ignore ", "ruff@"):
            self.assertIn(flag, text)


@unittest.skipUnless(shutil.which("git") and shutil.which("sh"), "needs git and sh")
class OneFilePerCommitTests(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.repo, True)
        self.git("init", "-q")
        self.commit({"README": "x"}, "base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t",
                               "-c", "commit.gpgsign=false", *args],
                              check=True, capture_output=True, text=True).stdout

    def commit(self, files, message):
        for rel, text in files.items():
            path = os.path.join(self.repo, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def run_script(self, *args):
        proc = subprocess.run(["sh", str(SCRIPT), f"{self.base}..HEAD", *args], cwd=self.repo,
                              capture_output=True, text=True, timeout=60)
        return proc.returncode, proc.stdout

    def test_one_file_plus_tests_passes(self):
        self.commit({"src/a.py": "1", "tests/test_a.py": "1", "tests/test_b.py": "1"}, "one file")
        code, out = self.run_script()
        self.assertEqual(code, 0, out)
        self.assertIn("1 commits checked", out)

    def test_two_files_fail_and_are_listed(self):
        self.commit({"src/a.py": "1"}, "fine")
        self.commit({"src/b.py": "1", "src/c.py": "1"}, "too big")
        code, out = self.run_script()
        self.assertEqual(code, 1)
        self.assertIn("too big", out)
        self.assertIn("       src/b.py", out)
        self.assertIn("2 commits checked", out)
        self.assertIn("1 with more than 1 file(s) outside tests/", out)

    def test_max_and_excluded_folder_are_parameters(self):
        self.commit({"src/b.py": "1", "src/c.py": "1", "spec/x": "1", "spec/y": "1"}, "two plus specs")
        self.assertEqual(self.run_script("2", "spec")[0], 0)
        self.assertEqual(self.run_script("2")[0], 1)
        self.assertEqual(self.run_script("4", "")[0], 0)
        self.assertEqual(self.run_script("3", "")[0], 1)

    def test_excluded_folder_is_matched_literally(self):
        self.commit({"src/b.py": "1", "a.bxc/z": "1"}, "dot in name")
        self.assertEqual(self.run_script("1", "a.b.c")[0], 1)
        self.git("reset", "-q", "--hard", self.base)
        self.commit({"src/b.py": "1", "a.b.c/z": "1"}, "literal")
        self.assertEqual(self.run_script("1", "a.b.c")[0], 0)

    def test_bad_max_is_a_usage_error(self):
        self.assertEqual(self.run_script("one")[0], 2)


if __name__ == "__main__":
    unittest.main()
