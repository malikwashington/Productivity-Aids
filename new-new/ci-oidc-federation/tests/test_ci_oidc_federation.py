import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import sod_check  # noqa: E402
import trust_lint  # noqa: E402

FX = HERE / "fixtures"
PROT = ["prod", "production"]


def quiet(fn, *args):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(list(args))


def codes(findings, where_contains=""):
    return sorted({f["code"] for f in findings if where_contains in f["where"]})


class TestSubject(unittest.TestCase):
    def test_parse(self):
        p = trust_lint.parse_subject("repo:o/r:environment:prod")
        self.assertEqual((p["repo"], p["environment"]), ("o/r", "prod"))
        self.assertEqual(trust_lint.parse_subject("repo:o/r:ref:refs/heads/main")["ref"], "refs/heads/main")
        self.assertEqual(trust_lint.parse_subject("repo:o/r:pull_request")["event"], "pull_request")
        g = trust_lint.parse_subject("project_path:grp/proj:ref_type:branch:ref:main")
        self.assertEqual((g["repo"], g["ref"]), ("grp/proj", "main"))

    def test_subject_rules(self):
        sf = trust_lint.subject_findings
        self.assertEqual(sf("repo:o/r:environment:prod", "apply", PROT, "x"), [])
        self.assertEqual(sf("repo:o/r:pull_request", "plan", PROT, "x"), [])
        self.assertEqual(codes(sf("repo:o/r:*", "plan", PROT, "x")), ["WILDCARD_REF"])
        self.assertIn("WILDCARD_REPO", codes(sf("repo:o/*", "plan", PROT, "x")))
        self.assertEqual(codes(sf("repo:o/r", "plan", PROT, "x")), ["NO_SCOPING"])
        self.assertEqual(codes(sf("repo:o/r:pull_request", "apply", PROT, "x")), ["APPLY_NOT_PROTECTED"])
        self.assertEqual(codes(sf("project_path:g/p:ref_type:branch:ref:main", "plan", PROT, "x")), [])
        self.assertEqual(sf("sc://org/proj/conn", "apply", PROT, "x"), [])  # opaque: not judged


class TestTrustLint(unittest.TestCase):
    def test_good_example_is_clean(self):
        self.assertEqual(trust_lint.lint_file(ROOT / "ci-oidc-federation.example.json", PROT), [])
        self.assertEqual(quiet(trust_lint.main, str(ROOT / "ci-oidc-federation.example.json")), 0)

    def test_aws_bad(self):
        f = trust_lint.lint_file(FX / "aws_bad.json", PROT)
        self.assertEqual(codes(f, "Statement[0]"), ["MISSING_AUD", "NO_SCOPING", "WILDCARD_REPO"])
        self.assertEqual(codes(f, "Statement[1]"), ["STRINGLIKE_NO_GLOB", "WILDCARD_REF"])
        self.assertEqual(codes(f, "Statement[2]"), ["NO_CONDITION"])

    def test_aws_apply_must_use_protected_env(self):
        f = trust_lint.lint_file(FX / "aws_apply_unprotected.json", PROT)
        self.assertEqual([x["code"] for x in f], ["APPLY_NOT_PROTECTED", "APPLY_NOT_PROTECTED"])
        self.assertEqual(trust_lint.lint_file(FX / "aws_apply_unprotected.json", ["prod", "staging"])[0]["code"],
                         "APPLY_NOT_PROTECTED")  # the main-branch subject is still not an environment

    def test_azure(self):
        f = trust_lint.lint_file(FX / "azure_creds.json", PROT)
        self.assertEqual(codes(f, "github-prod"), [])
        self.assertEqual(codes(f, "github-any"), ["MISSING_AUD", "NO_SCOPING"])
        self.assertEqual(codes(f, "ado-conn"), [])

    def test_gcp_bad(self):
        f = trust_lint.lint_file(FX / "gcp_bad.json", PROT)
        self.assertEqual(codes(f), ["APPLY_NOT_PROTECTED", "MISSING_AUD", "NO_SCOPING", "WILDCARD_REF", "WILDCARD_REPO"])

    def test_gcp_condition_scoped(self):
        doc = {"name": "p/x", "attributeCondition": "assertion.repository == 'o/r' && assertion.environment == 'prod'",
               "oidc": {"allowedAudiences": ["a"]}}
        self.assertEqual(trust_lint.lint_gcp(doc, "n", "apply", PROT, []), [])
        doc["attributeCondition"] = "assertion.repository == 'o/r'"
        self.assertEqual(codes(trust_lint.lint_gcp(doc, "n", "plan", PROT, [])), ["NO_SCOPING"])

    def test_bad_input(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            p.write_text(json.dumps({"hello": 1}))
            self.assertEqual(quiet(trust_lint.main, str(p)), 2)
            p.write_text("{not json")
            self.assertEqual(quiet(trust_lint.main, str(p)), 2)


class TestSod(unittest.TestCase):
    def test_example_clean(self):
        self.assertEqual(quiet(sod_check.main, "--export", str(ROOT / "sod-export.example.json")), 0)

    def test_github_shape_violations(self):
        r = sod_check.check(json.loads((FX / "sod_bad.json").read_text()), PROT, explicit=False)
        self.assertEqual(sorted(x["code"] for x in r if x["level"] == "error"),
                         ["APPROVER_IS_DEPLOYER", "SELF_REVIEW_ALLOWED"])
        both = [x for x in r if x["code"] == "APPROVER_IS_DEPLOYER"][0]
        self.assertIn("bob-example", both["message"])
        self.assertNotIn("alice-example", both["message"])
        self.assertEqual(quiet(sod_check.main, "--export", str(FX / "sod_bad.json")), 1)

    def test_no_reviewers_and_single_approver(self):
        exp = {"groups": {"team:a": ["one"]}, "environments": [
            {"name": "prod", "required_reviewers": [], "prevent_self_review": True,
             "deployment_branch_policy": {"protected_branches": True}},
            {"name": "production", "required_reviewers": ["team:a"], "prevent_self_review": True,
             "deployment_branch_policy": {"protected_branches": True}}]}
        r = sod_check.check(exp, PROT)
        self.assertIn(("error", "PROD_NO_REVIEWERS", "prod"), [(x["level"], x["code"], x["env"]) for x in r])
        self.assertIn(("warn", "SINGLE_APPROVER", "production"), [(x["level"], x["code"], x["env"]) for x in r])

    def test_missing_prod_env(self):
        r = sod_check.check({"environments": [{"name": "dev"}]}, ["prod"], explicit=True)
        self.assertEqual({x["code"] for x in r}, {"PROD_ENV_MISSING"})
        self.assertEqual(quiet(sod_check.main, "--export", str(FX / "sod_unknown.json")), 1)

    def test_bad_input(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            p.write_text("[]")
            self.assertEqual(quiet(sod_check.main, "--export", str(p)), 2)


class TestArtifacts(unittest.TestCase):
    def test_workflows_pin_actions_by_sha_and_scope_permissions(self):
        for wf in (ROOT / "ci" / "github-actions").glob("*.yml"):
            text = wf.read_text(encoding="utf-8")
            for use in re.findall(r"uses:\s*(\S+)", text):
                self.assertRegex(use, r"^actions/[\w-]+@[0-9a-f]{40}$", f"{wf.name}: {use}")
            self.assertIn("id-token: write", text, wf.name)
            self.assertIn("timeout-minutes", text, wf.name)

    def test_terraform_trust_uses_string_equals_on_sub(self):
        tf = (ROOT / "aws" / "terraform" / "main.tf").read_text(encoding="utf-8")
        self.assertIn('test     = "StringEquals"', tf)
        self.assertNotIn('test     = "StringLike"', tf)
        self.assertIn("permissions_boundary", tf)

    def test_branch_protection_json(self):
        bp = json.loads((ROOT / "ci" / "github-actions" / "branch-protection.json").read_text())
        self.assertTrue(bp["enforce_admins"])
        self.assertGreaterEqual(bp["required_pull_request_reviews"]["required_approving_review_count"], 1)
        self.assertFalse(bp["allow_force_pushes"])


if __name__ == "__main__":
    unittest.main()
