import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import prompt_registry as pr  # noqa: E402

VARS = {"ticket_text": "disk full on node-3", "audience": "on-call"}


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        shutil.copytree(HERE.parent / "prompts", self.d / "prompts")
        self.lock = self.d / "prompts.lock.json"

    def tearDown(self):
        self.tmp.cleanup()

    def reg(self):
        return pr.Registry(self.d / "prompts", self.lock)

    def cli(self, *args):
        return pr.main(["--dir", str(self.d / "prompts"), "--lock", str(self.lock), *args])

    def edit(self, old, new, name="triage-summary.md"):
        p = self.d / "prompts" / name
        p.write_text(p.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")

    def test_render_strict(self):
        r = self.reg()
        out = r.render("triage-summary", VARS)
        self.assertIn("disk full on node-3", out)
        self.assertIn("for on-call.", out)
        self.assertNotIn("---", out.splitlines()[0])
        with self.assertRaisesRegex(pr.PromptError, "missing vars: audience"):
            r.render("triage-summary", {"ticket_text": "x"})
        with self.assertRaisesRegex(pr.PromptError, "unexpected vars: zzz"):
            r.render("triage-summary", dict(VARS, zzz=1))
        with self.assertRaises(pr.PromptError):
            r.render("nope", {})

    def test_values_not_re_rendered(self):
        out = self.reg().render("triage-summary", dict(VARS, ticket_text="{{audience}}"))
        self.assertIn("<ticket>\n{{audience}}\n</ticket>", out)

    def test_lint_undeclared_and_unused(self):
        self.edit("{{audience}}", "{{reader}}")
        errs = self.reg().get("triage-summary").lint()
        self.assertTrue(any("reader" in e and "not declared" in e for e in errs))
        self.assertTrue(any("audience" in e and "never used" in e for e in errs))

    def test_front_matter_errors(self):
        (self.d / "prompts" / "bad.md").write_text("---\nid: bad\ncolour: red\n---\nhi", encoding="utf-8")
        with self.assertRaisesRegex(pr.PromptError, "unknown front matter key"):
            self.reg()
        (self.d / "prompts" / "bad.md").write_text("no front matter", encoding="utf-8")
        with self.assertRaises(pr.PromptError):
            self.reg()
        (self.d / "prompts" / "bad.md").write_text("---\nid: cited-answer\nversion: 1\n---\nx", encoding="utf-8")
        with self.assertRaisesRegex(pr.PromptError, "duplicate prompt id"):
            self.reg()

    def test_crlf_does_not_change_sha(self):
        p = self.d / "prompts" / "cited-answer.md"
        before = self.reg().get("cited-answer").sha256
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.assertEqual(self.reg().get("cited-answer").sha256, before)

    def test_lifecycle_lock_evaluate_verify_drift_diff(self):
        self.assertEqual(self.cli("lock"), 0)
        self.assertEqual(self.reg().status("triage-summary"), "never-evaluated")
        self.assertEqual(self.cli("verify"), 1)
        self.assertEqual(self.cli("mark-evaluated", "--id", "triage-summary", "--id", "cited-answer",
                                  "--by", "eval-bot", "--ref", "EVAL-1"), 0)
        self.assertEqual(self.cli("verify"), 0)
        entry = json.loads(self.lock.read_text())["prompts"]["triage-summary"]
        self.assertEqual(entry["evaluated_by"], "eval-bot")
        self.assertEqual(entry["evaluated_sha256"], entry["sha256"])
        self.assertTrue(entry["evaluated_at"])
        self.edit("one or two sentences", "three sentences")
        r = self.reg()
        self.assertEqual(r.status("triage-summary"), "lock-stale")
        self.assertEqual(self.cli("verify"), 1)
        self.assertEqual(self.cli("lock"), 0)
        r = self.reg()
        self.assertEqual(r.status("triage-summary"), "changed-since-evaluation")   # lock never re-certifies
        probs = r.verify()
        self.assertTrue(any("changed since evaluation" in p and "eval-bot" in p for p in probs))
        d = r.diff("triage-summary")
        self.assertIn('-- "summary": one or two sentences, plain language', d)
        self.assertIn('+- "summary": three sentences, plain language', d)

    def test_mark_refuses_wrong_sha_and_needs_by(self):
        self.cli("lock")
        self.assertEqual(self.cli("mark-evaluated", "--id", "triage-summary", "--by", "x", "--sha", "deadbeef"), 1)
        self.assertEqual(self.cli("mark-evaluated", "--id", "triage-summary", "--by", "  "), 2)
        sha = self.reg().get("triage-summary").sha256
        self.assertEqual(self.cli("mark-evaluated", "--id", "triage-summary", "--by", "x", "--sha", sha[:12]), 0)

    def test_removed_prompt_flagged(self):
        self.cli("lock")
        self.cli("mark-evaluated", "--id", "triage-summary", "--id", "cited-answer", "--by", "x")
        (self.d / "prompts" / "cited-answer.md").unlink()
        self.assertTrue(any("file is gone" in p for p in self.reg().verify()))

    def test_cli_render_and_bad_vars(self):
        self.assertEqual(self.cli("render", "--id", "triage-summary", "--var", "ticket_text=x",
                                  "--var", "audience=y", "--json"), 0)
        self.assertEqual(self.cli("render", "--id", "triage-summary", "--var", "ticket_text=x"), 2)
        self.assertEqual(self.cli("render", "--id", "triage-summary", "--var", "novalue"), 2)
        self.assertEqual(self.cli("list"), 0)


if __name__ == "__main__":
    unittest.main()
