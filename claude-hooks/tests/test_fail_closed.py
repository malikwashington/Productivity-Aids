"""Guards block when they cannot do their job.

Claude Code lets the call through when a hook times out, crashes or cannot start, unless its
settings entry has "onFailure": "block". An error inside a guard that still reaches exit 0 is
invisible to that setting, so those are checked by running the guards.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIT = os.path.join(HERE, "kit")
PWSH = os.environ.get("PWSH") or shutil.which("pwsh") or shutil.which("powershell")
BLOCK = 2


def guard_hooks(settings):
    return [h for entry in settings["hooks"]["PreToolUse"] for h in entry["hooks"]]


class SettingsTest(unittest.TestCase):
    def check(self, settings):
        hooks = guard_hooks(settings)
        self.assertTrue(hooks)
        for hook in hooks:
            with self.subTest(hook["command"]):
                self.assertEqual(hook.get("onFailure"), "block")

    def test_every_kit_guard_blocks_on_failure(self):
        with open(os.path.join(KIT, "settings.example.json"), encoding="utf-8") as fh:
            self.check(json.load(fh))

    def test_the_readme_example_blocks_on_failure(self):
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as fh:
            self.check(json.loads(re.search(r"```json\n(.*?)```", fh.read(), re.S).group(1)))


class PythonGuardTest(unittest.TestCase):
    SIDE_EFFECT = "sql-and-write-gates/side_effect_gate.py"
    SECRETS = "secrets-scan/secrets_scan.py"

    def run_guard(self, name, payload):
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        proc = subprocess.run([sys.executable, os.path.join(KIT, name)], input=raw.encode(),
                              capture_output=True, timeout=30)
        return proc.returncode, proc.stdout

    def test_unreadable_payload_is_blocked(self):
        for name in (self.SIDE_EFFECT, self.SECRETS):
            for payload in ("not json", "[]", "{}", '{"tool_input": {}}'):
                with self.subTest(name, payload=payload):
                    self.assertEqual(self.run_guard(name, payload)[0], BLOCK)

    def test_a_write_whose_text_cannot_be_found_is_blocked(self):
        for tool in ("Write", "Edit", "MultiEdit", "NotebookEdit", "mcp__fs__write"):
            with self.subTest(tool):
                event = {"tool_name": tool, "tool_input": {"file_path": "a.txt"}}
                self.assertEqual(self.run_guard(self.SECRETS, event)[0], BLOCK)

    def test_ordinary_calls_pass(self):
        for name, tool, given in (
                (self.SIDE_EFFECT, "mcp__x__list", {}),
                (self.SIDE_EFFECT, "Bash", {"command": "ls"}),
                (self.SECRETS, "Write", {"file_path": "a.txt", "content": ""}),
                (self.SECRETS, "Edit", {"file_path": "a.txt", "old_string": "a", "new_string": "b"}),
                (self.SECRETS, "MultiEdit", {"file_path": "a.txt", "edits": [{"old_string": "a", "new_string": "b"}]}),
                (self.SECRETS, "NotebookEdit", {"notebook_path": "a.ipynb", "new_source": "x = 1"}),
                (self.SECRETS, "NotebookEdit", {"notebook_path": "a.ipynb", "edit_mode": "delete"})):
            with self.subTest(tool, given=given):
                self.assertEqual(self.run_guard(name, {"tool_name": tool, "tool_input": given}), (0, b""))


@unittest.skipUnless(PWSH, "needs PowerShell")
class PowerShellGuardTest(unittest.TestCase):
    GUARDS = ("guards/guard-sql.ps1", "guards/guard-write.ps1", "guards/prevent-auto-publish.ps1",
              "phase-gates/gate-phase-handoff.ps1", "phase-gates/gate-preflight.ps1")

    def run_guard(self, path, payload):
        proc = subprocess.run([PWSH, "-NoProfile", "-File", path], input=payload.encode(),
                              capture_output=True, timeout=60)
        return proc.returncode, proc.stderr.decode()

    def test_missing_helpers_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in self.GUARDS + ("phase-gates/validate-output.ps1",):
                with self.subTest(name):
                    alone = shutil.copy(os.path.join(KIT, name), tmp)
                    code, err = self.run_guard(alone, "{}")
                    self.assertEqual(code, BLOCK)
                    # The guard's own error trap has to be what stopped it, not a later check.
                    self.assertRegex(err, "The check (itself failed|could not load)")

    def test_payload_without_its_subject_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            kit = shutil.copytree(KIT, os.path.join(tmp, ".claude", "hooks", "kit"))
            for folder, name in (("guards", "guards"), ("phase-gates", "gates")):
                shutil.copy(os.path.join(kit, folder, name + ".example.json"),
                            os.path.join(kit, folder, name + ".json"))
            for name in self.GUARDS:
                for payload in ("", "not json", "{}", '{"tool_input": {}}'):
                    with self.subTest(name, payload=payload):
                        self.assertEqual(self.run_guard(os.path.join(kit, name), payload)[0], BLOCK)


if __name__ == "__main__":
    unittest.main()
