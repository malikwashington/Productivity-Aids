"""What the kit's other guards and gates decide, run as Claude Code runs them.

The PowerShell cases are skipped when no PowerShell is found; set $PWSH to one not on PATH.
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIT = os.path.join(HERE, "kit")
PWSH = os.environ.get("PWSH") or shutil.which("pwsh") or shutil.which("powershell")
ALLOW, BLOCK = 0, 2
SESSION = "s-1"


def run_python(script, event, cwd=None):
    proc = subprocess.run([sys.executable, script], input=json.dumps(event).encode(),
                          capture_output=True, timeout=30, cwd=cwd)
    out = proc.stdout.decode().strip()
    denied = bool(out) and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"
    return proc.returncode, denied


class SideEffectGateTest(unittest.TestCase):
    GATE = os.path.join(KIT, "sql-and-write-gates", "side_effect_gate.py")

    def denied(self, tool, tool_input):
        code, denied = run_python(self.GATE, {"tool_name": tool, "tool_input": tool_input})
        self.assertEqual(code, 0)
        return denied

    def test_searching_for_a_send_function_is_not_a_send(self):
        for command in ("grep -rn send_email src/", "git log --grep=slack_post", "cat notes/send_mail.md"):
            with self.subTest(command):
                self.assertFalse(self.denied("Bash", {"command": command}))

    def test_running_a_send_is_still_denied(self):
        for command in ("python3 scripts/send_email.py --to x", "FOO=1 send_mail --to x", "ls && o365_send x"):
            with self.subTest(command):
                self.assertTrue(self.denied("Bash", {"command": command}))
        self.assertTrue(self.denied("mcp__x__send_email", {}))

    def test_procedure_calls_and_copies_are_mutations(self):
        for command in ('sqlcmd -Q "EXEC dbo.purge"', "psql -c 'CALL purge()'",
                        'psql -c "COPY t FROM stdin"', "psql -c 'select 1; execute p'"):
            with self.subTest(command):
                self.assertTrue(self.denied("Bash", {"command": command}))
        self.assertTrue(self.denied("mcp__db__run_query", {"query": "EXEC dbo.purge"}))
        for sql in ("SELECT 1", "SELECT * FROM t WHERE status = 'executed'", "SELECT 1 AS call FROM t"):
            with self.subTest(sql):
                self.assertFalse(self.denied("mcp__db__run_query", {"query": sql}))


class SecretsScanSelfExemptionTest(unittest.TestCase):
    SCAN = os.path.join(KIT, "secrets-scan", "secrets_scan.py")
    KEY = "AKIA" + "ABCDEFGHIJKLMNOP"

    def test_another_file_with_the_scanners_name_is_scanned(self):
        event = {"tool_name": "Write",
                 "tool_input": {"file_path": "/proj/tools/secrets_scan.py", "content": self.KEY}}
        self.assertEqual(run_python(self.SCAN, event), (0, True))

    def test_the_scanner_itself_is_exempt(self):
        with open(self.SCAN, encoding="utf-8") as fh:
            event = {"tool_name": "Write", "tool_input": {"file_path": self.SCAN, "content": fh.read()}}
        self.assertEqual(run_python(self.SCAN, event), (0, False))

    def test_scan_mode_checks_a_same_named_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "secrets_scan.py"), "w") as fh:
                fh.write(self.KEY + "\n")
            proc = subprocess.run([sys.executable, self.SCAN, "--scan", tmp], capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 1)


@unittest.skipUnless(PWSH, "needs PowerShell")
class PowerShellDevModeAndGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.realpath(self.tmp)
        self.kit = shutil.copytree(KIT, os.path.join(self.root, ".claude", "hooks", "kit"))
        for folder, name in (("guards", "guards"), ("phase-gates", "gates")):
            shutil.copy(os.path.join(self.kit, folder, name + ".example.json"),
                        os.path.join(self.kit, folder, name + ".json"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def dev_mode_on(self):
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(os.path.join(self.root, ".claude", "guard-dev-mode.json"), "w") as fh:
            json.dump({"enabledAt": now, "sessionId": SESSION}, fh)

    def run_ps(self, name, payload):
        env = {k: v for k, v in os.environ.items() if k != "GUARD_DEV_MARKER_PATH"}
        proc = subprocess.run([PWSH, "-NoProfile", "-File", os.path.join(self.kit, name)],
                              input=json.dumps(payload).encode(), capture_output=True, timeout=60, env=env)
        return proc.returncode, proc.stderr.decode()

    def write(self, rel, agent_type=""):
        return self.run_ps("guards/guard-write.ps1", {
            "tool_name": "Write", "session_id": SESSION, "agent_type": agent_type, "cwd": self.root,
            "tool_input": {"file_path": os.path.join(self.root, rel), "content": "x"}})[0]

    def test_placeholder_pipeline_agents_do_not_count_as_a_list(self):
        self.dev_mode_on()
        self.assertEqual(self.write("src/a.txt"), ALLOW)
        self.assertEqual(self.write("src/a.txt", agent_type="helper"), BLOCK)

    def test_the_marker_and_cache_cannot_be_written_even_in_dev_mode(self):
        self.dev_mode_on()
        self.assertEqual(self.write(".claude/guard-dev-mode.json"), BLOCK)
        self.assertEqual(self.write(".claude/preflight-cache/s-1.json"), BLOCK)

    def stop(self, agent, message, active=False):
        return self.run_ps("phase-gates/validate-output.ps1", {
            "hook_event_name": "SubagentStop", "agent_type": agent, "session_id": SESSION,
            "last_assistant_message": message, "stop_hook_active": active})

    def test_an_agent_without_a_validator_is_not_approved(self):
        code, err = self.stop("unlisted-agent", "done")
        self.assertEqual(code, BLOCK)
        self.assertIn("no validator", err)

    def test_an_oversized_subagent_payload_is_refused(self):
        # stop_hook_active would let an ordinary failure step aside; the ceiling refuses before that.
        self.assertEqual(self.stop("<reviewer-agent>", "x" * 1_100_000, active=True)[0], BLOCK)


class ScopeGuardWiringTest(unittest.TestCase):
    def test_scope_guard_is_wired_for_both_sql_matchers(self):
        with open(os.path.join(KIT, "settings.example.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
        cmds = {m["matcher"]: " ".join(h["command"] for h in m["hooks"]) for m in cfg["hooks"]["PreToolUse"]}
        sql = {k: v for k, v in cmds.items() if "query" in k}
        self.assertEqual(len(sql), 2)
        for matcher, text in sql.items():
            self.assertIn("sql-and-write-gates/sql_scope_guard.py", text, matcher)

    def test_old_scope_guard_is_gone(self):
        repo = os.path.dirname(HERE)
        self.assertFalse(os.path.exists(os.path.join(repo, "new stuff", "sql-scope-guard")))
        self.assertFalse(os.path.exists(os.path.join(repo, "new-new", "sql-scope-guard-tenant")))


if __name__ == "__main__":
    unittest.main()
