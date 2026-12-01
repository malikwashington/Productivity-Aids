import subprocess
import unittest

from llmkit.runners import RunnerError, claude_cli, extract_json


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
        runner = claude_cli(model="sonnet", run=fake)
        self.assertEqual(runner("the prompt", label="t"), "reply")
        argv, kwargs = fake.calls[0]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        self.assertNotIn("the prompt", argv)
        self.assertEqual(kwargs["input"], "the prompt")

    def test_nonzero_exit_raises(self):
        with self.assertRaises(RunnerError):
            claude_cli(run=FakeRun(returncode=1, stderr="boom"))("p")


class ExtractJsonTest(unittest.TestCase):
    def test_finds_the_enveloped_object_after_prose(self):
        reply = 'Schema was {"type": "x"}. Answer:\n{"responses": {"a": "}{\\" brace"}} done'
        self.assertEqual(extract_json(reply, "responses"), {"responses": {"a": '}{" brace'}})

    def test_truncated_or_missing(self):
        self.assertIsNone(extract_json('{"responses": {"a": 1}'))
        self.assertIsNone(extract_json("nothing"))


if __name__ == "__main__":
    unittest.main()
