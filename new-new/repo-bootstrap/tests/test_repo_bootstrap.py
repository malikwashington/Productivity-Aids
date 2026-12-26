import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from types import SimpleNamespace

MODULE = Path(__file__).resolve().parent.parent
TEMPLATES = MODULE / "templates"
sys.path.insert(0, str(MODULE))
import repo_bootstrap as rb  # noqa: E402


def load(rel, name):
    spec = importlib.util.spec_from_file_location(name, str(MODULE / rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(fn, argv, **kw):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = fn(argv, **kw)
    return code, out.getvalue(), err.getvalue()


FILLED = {
    "project_name": "demo-service", "project_summary": "A demo service.", "default_branch": "main",
    "setup_command": "python ci.py --stage setup", "owners_default": "@example-org/dev",
    "owners_platform": "@example-org/platform", "owners_docs": "@example-org/dev", "owners_security": "@example-org/sec",
    "security_contact": "security@example.com", "security_url": "https://example.com/security",
    "security_ack_days": "3", "tests_dir": "spec", "max_files_per_commit": "2",
    "one_file_branches": "build/*",
}


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.target = self.tmp / "repo"
        self.target.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cfg(self, vars_, **extra):
        p = self.tmp / "bootstrap.json"
        p.write_text(json.dumps(dict({"platform": "github", "stacks": ["python", "terraform"], "vars": vars_}, **extra)),
                     encoding="utf-8")
        return str(p)

    def test_preview_writes_nothing_apply_writes(self):
        cfg = self.cfg(FILLED)
        code, out, _ = run(rb.main, ["render", "--config", cfg, "--target", str(self.target)])
        self.assertEqual(code, 0)
        self.assertIn("preview", out)
        self.assertEqual(list(self.target.iterdir()), [])
        code, out, _ = run(rb.main, ["render", "--config", cfg, "--target", str(self.target), "--apply"])
        self.assertEqual(code, 0)
        for rel in (".github/CODEOWNERS", ".github/pull_request_template.md", ".github/ISSUE_TEMPLATE/bug_report.md",
                    ".github/ISSUE_TEMPLATE/config.yml", ".editorconfig", ".gitattributes", "SECURITY.md",
                    "CONTRIBUTING.md", "README.md", "CHANGELOG.md", ".gitignore"):
            self.assertTrue((self.target / rel).is_file(), rel)
        owners = (self.target / ".github/CODEOWNERS").read_text(encoding="utf-8")
        self.assertIn("*                       @example-org/dev", owners)
        self.assertNotIn("{{", owners)
        gi = (self.target / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("__pycache__/", gi)
        self.assertIn("*.tfstate", gi)
        self.assertIn("!.env.example", gi)
        self.assertNotIn("node_modules", gi)
        self.assertIn("* text=auto eol=lf", (self.target / ".gitattributes").read_text(encoding="utf-8"))
        pr = (self.target / ".github/pull_request_template.md").read_text(encoding="utf-8")
        for section in ("## Change type", "## Risk", "## Test evidence", "## Rollback plan"):
            self.assertIn(section, pr)
        readme = (self.target / "README.md").read_text(encoding="utf-8")
        for section in ("## Why", "## Usage", "### Inputs", "## Output", "## Notes"):
            self.assertIn(section, readme)

    def test_pr_template_has_verification_and_review_record(self):
        text = (TEMPLATES / "common" / "pull_request_template.md").read_text(encoding="utf-8")
        for heading in ("## Verification", "## Review record"):
            self.assertIn(heading, text)

    def test_contributing_has_test_rules(self):
        text = (TEMPLATES / "common" / "CONTRIBUTING.md").read_text(encoding="utf-8")
        for heading in ("## Tests", "## What each CI check guards"):
            self.assertIn(heading, text)

    def test_rendered_contributing_has_no_placeholder_and_check_passes(self):
        import re
        cfg = self.cfg(FILLED)
        self.assertEqual(run(rb.main, ["render", "--config", cfg, "--target", str(self.target), "--apply"])[0], 0)
        readme = self.target / "README.md"  # its prompts are meant to be filled by hand
        body = readme.read_text(encoding="utf-8")
        for _, token in rb.find_leftovers(body):
            body = body.replace(token, "filled")
        readme.write_text(body, encoding="utf-8")
        code, out, _ = run(rb.main, ["check", "--config", cfg, "--target", str(self.target)])
        self.assertEqual(code, 0, out)
        text = (self.target / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"<[^<>\s][^<>]*>", text), [])
        self.assertIn("more than 2 file(s) outside `spec/`", text)
        self.assertIn("`build/*` branches", text)
        self.assertIn("python devtools/check_map.py spec/maps/*.md", text)

    def test_never_overwrites_without_force(self):
        (self.target / "README.md").write_text("mine\n", encoding="utf-8")
        cfg = self.cfg(FILLED)
        code, out, _ = run(rb.main, ["render", "--config", cfg, "--target", str(self.target), "--apply"])
        self.assertIn("skip       README.md", out)
        self.assertEqual((self.target / "README.md").read_text(encoding="utf-8"), "mine\n")
        run(rb.main, ["render", "--config", cfg, "--target", str(self.target), "--apply", "--force"])
        self.assertIn("demo-service", (self.target / "README.md").read_text(encoding="utf-8"))

    def test_unknown_var_is_exit_2(self):
        vars_ = dict(FILLED)
        del vars_["owners_security"]
        code, _, err = run(rb.main, ["render", "--config", self.cfg(vars_), "--target", str(self.target)])
        self.assertEqual(code, 2)
        self.assertIn("owners_security", err)
        self.assertEqual(list(self.target.iterdir()), [], "a failed render writes nothing")

    def test_check_flags_missing_and_placeholders(self):
        example = json.loads((MODULE / "repo-bootstrap.example.json").read_text(encoding="utf-8"))
        cfg = self.cfg(example["vars"])
        code, out, _ = run(rb.main, ["check", "--config", cfg, "--target", str(self.target)])
        self.assertEqual(code, 1)
        self.assertIn("SECURITY.md  missing", out)
        run(rb.main, ["render", "--config", cfg, "--target", str(self.target), "--apply"])
        code, out, _ = run(rb.main, ["check", "--config", cfg, "--target", str(self.target)])
        self.assertEqual(code, 1)
        self.assertIn(".github/CODEOWNERS:4  placeholder <org>", out)
        self.assertIn("README.md", out)
        self.assertNotIn("pull_request_template.md:", out, "PR template prompts are intentional")
        # fill everything in: check passes
        for p in self.target.rglob("*"):
            if p.is_file():
                text = p.read_text(encoding="utf-8")
                for line, token in rb.find_leftovers(text):
                    text = text.replace(token, "filled")
                p.write_text(text, encoding="utf-8")
        code, out, _ = run(rb.main, ["check", "--config", cfg, "--target", str(self.target)])
        self.assertEqual(code, 0, out)

    def test_platform_paths(self):
        cfg = self.cfg(FILLED)
        run(rb.main, ["render", "--config", cfg, "--target", str(self.target), "--platform", "gitlab", "--apply"])
        self.assertTrue((self.target / ".gitlab/merge_request_templates/Default.md").is_file())
        bug = (self.target / ".gitlab/issue_templates/Bug.md").read_text(encoding="utf-8")
        self.assertFalse(bug.startswith("---"), "GitHub front matter stripped for GitLab")
        self.assertTrue((self.target / ".gitlab/CODEOWNERS").is_file())
        other = self.tmp / "ado"
        other.mkdir()
        run(rb.main, ["render", "--config", cfg, "--target", str(other), "--platform", "azure-devops", "--apply"])
        self.assertTrue((other / ".azuredevops/pull_request_template.md").is_file())
        self.assertFalse((other / ".github").exists())

    def test_bad_inputs(self):
        self.assertEqual(run(rb.main, ["render", "--config", self.cfg(FILLED), "--target", str(self.target),
                                       "--stack", "cobol"])[0], 2)
        self.assertEqual(run(rb.main, ["render", "--config", str(self.tmp / "none.json"), "--target", "."])[0], 2)
        self.assertEqual(run(rb.main, ["check", "--config", self.cfg(FILLED)])[0], 2)

    def test_html_and_links_are_not_placeholders(self):
        found = rb.find_leftovers("<details>\n<br>\n<https://example.com>\n<a@example.com>\n<!-- c -->\n<fill me>\n")
        self.assertEqual(found, [(6, "<fill me>")])


class Proc(SimpleNamespace):
    pass


def never(*_a, **_k):
    raise AssertionError("a preview must never invoke a vendor CLI")


class VendorTests(unittest.TestCase):
    def test_github_ruleset_preview_and_apply(self):
        mod = load("github/apply_ruleset.py", "apply_ruleset")
        calls = []

        def fake(argv, stdin):
            calls.append((argv, stdin))
            if argv[-1].endswith("/rulesets") and "--method" not in argv:
                return Proc(returncode=0, stdout=json.dumps([{"id": 42, "name": "default-branch-protection"}]), stderr="")
            return Proc(returncode=0, stdout="{}", stderr="")

        code, out, _ = run(mod.main, ["--repo", "o/r", "--check", "ci", "--check", "scan"], run=never)
        self.assertEqual(code, 0)
        self.assertIn("gh api --method POST repos/o/r/rulesets", out)
        self.assertIn('"context": "scan"', out)
        code, out, _ = run(mod.main, ["--repo", "o/r", "--apply", "--approvals", "2"], run=fake)
        self.assertEqual(code, 0)
        self.assertIn("PUT", calls[1][0])              # existing ruleset updated, not duplicated
        self.assertIn("repos/o/r/rulesets/42", calls[1][0])
        body = json.loads(calls[1][1])
        types = {r["type"] for r in body["rules"]}
        self.assertTrue({"pull_request", "required_status_checks", "non_fast_forward", "required_linear_history"} <= types)
        pr = next(r for r in body["rules"] if r["type"] == "pull_request")["parameters"]
        self.assertEqual(pr["required_approving_review_count"], 2)
        self.assertTrue(pr["require_code_owner_review"])
        self.assertEqual(calls[2][0][3], "PATCH")
        self.assertEqual(run(mod.main, ["--repo", "not a repo"], run=never)[0], 2)

    def test_azure_policies(self):
        mod = load("azure-devops/apply_policies.py", "apply_policies")
        seen = []
        code, out, _ = run(mod.main, ["--org", "https://dev.azure.com/example", "--project", "p", "--repo-id", "id",
                                      "--build-definition-id", "7", "--required-reviewer", "/infra/*=platform@example.com",
                                      "--apply"], run=lambda a: (seen.append(a), Proc(returncode=0, stderr=""))[1])
        self.assertEqual(code, 0)
        kinds = [a[3] for a in seen]
        self.assertEqual(kinds, ["approver-count", "comment-required", "merge-strategy", "build", "required-reviewer"])
        self.assertIn("--reset-on-source-push", seen[0])
        self.assertEqual(run(mod.main, ["--org", "http://x", "--project", "p", "--repo-id", "i"], run=never)[0], 2)
        failing = run(mod.main, ["--org", "https://dev.azure.com/e", "--project", "p", "--repo-id", "i", "--apply"],
                      run=lambda a: Proc(returncode=1, stderr="denied"))
        self.assertEqual(failing[0], 1)

    def test_gitlab_protect(self):
        mod = load("gitlab/protect_branch.py", "protect_branch")
        seen = []

        def fake(a):
            seen.append(a)
            return Proc(returncode=1 if a[3] == "DELETE" else 0, stderr="404")  # not yet protected: tolerated
        code, out, _ = run(mod.main, ["--project", "group/repo", "--apply"], run=fake)
        self.assertEqual(code, 0)
        self.assertIn("projects/group%2Frepo/protected_branches", seen[1])
        self.assertIn("allow_force_push=false", seen[1])
        self.assertIn("merge_method=ff", seen[2])
        code, out, _ = run(mod.main, ["--project", "123"], run=never)
        self.assertIn("preview only", out)


if __name__ == "__main__":
    unittest.main()
