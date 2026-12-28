import subprocess
import unittest
from pathlib import Path

from llmkit.runners import RunnerError, claude_cli, gated

POLICY = str(Path(__file__).resolve().parent / "fixtures" / "llm-policy.json")
OPT_OUT = {"policy": None, "approval_ref": "test"}
SECRET = "alice.synthetic@example.test"


class FakeRun:
    def __init__(self, returncode=0, stdout="ok", stderr=""):
        self.calls = []
        self.result = subprocess.CompletedProcess([], returncode, stdout, stderr)

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        return self.result


class ClaudeCliTest(unittest.TestCase):
    def test_judge_has_no_tools_and_prompt_goes_on_stdin(self):
        fake = FakeRun(stdout="reply")
        runner = claude_cli(model="sonnet", run=fake, privacy=OPT_OUT)
        self.assertEqual(runner("the prompt", label="t"), "reply")
        argv, kwargs = fake.calls[0]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        self.assertNotIn("the prompt", argv)
        self.assertEqual(kwargs["input"], "the prompt")

    def test_nonzero_exit_raises(self):
        with self.assertRaises(RunnerError):
            claude_cli(run=FakeRun(returncode=1, stderr="boom"), privacy=OPT_OUT)("p")


class PrivacyGateTest(unittest.TestCase):
    def test_gated_without_privacy_refused(self):
        with self.assertRaises(ValueError):
            gated(lambda prompt, *, label="": prompt, privacy=None, who="x")

    def test_cli_runner_blank_approval_ref_refused(self):
        with self.assertRaises(ValueError):
            claude_cli(run=FakeRun(), privacy={"policy": None, "approval_ref": "  "})

    def test_claude_cli_without_privacy_refused(self):
        with self.assertRaises(TypeError):
            claude_cli(run=FakeRun())                      # privacy is a required keyword
        with self.assertRaises(ValueError):
            claude_cli(run=FakeRun(), privacy=None)

    def test_gated_redacts_any_runner(self):
        runner = gated(lambda prompt, *, label="": prompt,
                       privacy={"policy": POLICY, "approval_ref": "D-1"}, who="x")
        out = runner(f"mail {SECRET} now", label="t")
        self.assertNotIn(SECRET, out)
        self.assertTrue(out.startswith("mail "))
        self.assertEqual(runner.approval_ref, "D-1")
        self.assertTrue(runner.privacy_profile.startswith("policy "))

    def test_opt_out_passes_text_unchanged_and_keeps_argv(self):
        inner = lambda prompt, *, label="": prompt
        inner.argv = ["tool"]
        runner = gated(inner, privacy=OPT_OUT, who="x")
        self.assertEqual(runner(SECRET), SECRET)
        self.assertEqual(runner.argv, ["tool"])

    def test_claude_cli_redacts_prompt(self):
        fake = FakeRun()
        runner = claude_cli(run=fake, privacy={"policy": POLICY, "approval_ref": "D-1"})
        runner(f"mail {SECRET} now")
        sent = fake.calls[0][1]["input"]
        self.assertNotIn(SECRET, sent)
        self.assertIn("mail ", sent)


if __name__ == "__main__":
    unittest.main()
