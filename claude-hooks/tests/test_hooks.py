"""Run the hooks as Claude Code does: a subprocess with the event on stdin."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(HERE, "guard.py")
GATE = os.path.join(HERE, "gate.py")
GUARD_EXAMPLE = os.path.join(HERE, "guard.config.example.json")


def run(script, event, **env):
    raw = event if isinstance(event, str) else json.dumps(event)
    proc = subprocess.run([sys.executable, script], input=raw, capture_output=True,
                          text=True, env={**os.environ, **env}, timeout=10)
    return proc.stdout.strip(), proc.stderr


def decision(tool, inp=None, agent_type="", config=GUARD_EXAMPLE):
    event = {"tool_name": tool, "tool_input": inp or {}, "agent_type": agent_type}
    out, _ = run(GUARD, event, GUARD_CONFIG=config)
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out else "allow"


def bash(cmd, **kw):
    return decision("Bash", {"command": cmd}, **kw)


class GuardFloorTest(unittest.TestCase):
    NO_CONFIG = "/nonexistent/guard.config.json"

    def test_floor_runs_without_config(self):
        self.assertEqual(decision("mcp__x__send_email", config=self.NO_CONFIG), "deny")
        self.assertEqual(decision("mcp__claude-in-chrome__find", {"query": "Submit button"},
                                  config=self.NO_CONFIG), "deny")
        self.assertEqual(bash("ls", config=self.NO_CONFIG), "allow")

    def test_floor_catches_sends_by_name_segment(self):
        for tool in ("mcp__claude_ai_ClickUp__clickup_send_chat_message", "mcp__x__send_draft",
                     "mcp__slack__slack_post_message", "mcp__x__chat_postMessage",
                     "mcp__mail__reply", "mcp__mail__forward", "mcp__x__resend_email"):
            with self.subTest(tool):
                self.assertEqual(decision(tool, config=self.NO_CONFIG), "deny")
        for tool in ("SendMessage", "mcp__claude-artifacts__reply_comment", "mcp__x__create_draft",
                     "mcp__x__sender_lookup"):
            with self.subTest(tool):
                self.assertEqual(decision(tool, config=self.NO_CONFIG), "allow")

    def test_json_api_calls_are_not_blocked(self):
        self.assertEqual(bash('curl -H "Content-Type: application/json" https://api.x/v1'),
                         "allow")

    def test_unparseable_event_is_denied(self):
        out, _ = run(GUARD, "not json", GUARD_CONFIG=GUARD_EXAMPLE)
        self.assertIn('"deny"', out)


class GuardConfigTest(unittest.TestCase):
    def test_secrets(self):
        self.assertEqual(decision("Read", {"file_path": "/proj/.env"}), "deny")
        self.assertEqual(decision("Write", {"file_path": "/proj/keys/prod.pem"}), "deny")
        self.assertEqual(bash("cat ./.env"), "deny")
        self.assertEqual(bash("base64 gcp-service-account.json"), "deny")
        self.assertEqual(bash("python -c 'import os; print(os.environ)'"), "allow")
        self.assertEqual(decision("Read", {"file_path": "/proj/environment.md"}), "allow")

    def test_grep_of_a_secret_is_denied(self):
        self.assertEqual(decision("Grep", {"pattern": "KEY", "path": "/proj/.env"}), "deny")
        self.assertEqual(decision("Grep", {"pattern": "KEY", "glob": "*.pem"}), "deny")
        self.assertEqual(decision("Grep", {"pattern": "KEY", "path": "/proj/src"}), "allow")

    def test_the_readme_matcher_sends_grep_to_the_guard(self):
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as fh:
            self.assertIn("|Grep|", fh.read())

    def test_send(self):
        self.assertEqual(decision("mcp__plugin_small-business_gmail__reply"), "deny")
        self.assertEqual(decision("mcp__plugin_small-business_gmail__create_draft"), "allow")
        self.assertEqual(bash("git push --force origin main"), "deny")
        self.assertEqual(bash("git push origin feature"), "allow")
        self.assertEqual(bash("git push origin +main"), "deny")
        self.assertEqual(bash("git push -uf origin main"), "deny")
        self.assertEqual(bash("git push --force-with-lease origin main"), "deny")
        self.assertEqual(bash("git push origin fix-f"), "allow")
        self.assertEqual(bash("git push --follow-tags origin main"), "allow")

    def test_confined_agent(self):
        self.assertEqual(decision("Read", agent_type="provenance-judge"), "allow")
        self.assertEqual(decision("Bash", {"command": "ls"}, agent_type="provenance-judge"),
                         "deny")
        self.assertEqual(decision("Bash", {"command": "ls"}, agent_type="other"), "allow")

    def test_the_agent_cannot_snooze_the_browser_guard(self):
        self.assertEqual(bash("touch hooks/.browser-guard-off"), "deny")
        self.assertEqual(decision("Write", {"file_path": "/p/hooks/.browser-guard-off",
                                            "content": ""}), "deny")
        self.assertEqual(bash("ls hooks"), "allow")

    def test_browser_ask_and_data_ask(self):
        self.assertEqual(decision("mcp__claude-in-chrome__computer",
                                  {"action": "left_click", "coordinate": [1, 2]}), "ask")
        self.assertEqual(decision("Edit", {"file_path": "/p/tests/golden/case1.json"}), "ask")


class GateTest(unittest.TestCase):
    def setUp(self):
        self.cwd = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.cwd, "records"))
        self.config = os.path.join(self.cwd, "gate.json")
        with open(self.config, "w") as fh:
            json.dump({"gates": [{"name": "check", "records_glob": "records/*.json",
                                  "pending_statuses": ["generated"],
                                  "remediation": "make check"}]}, fh)

    def write_record(self, name, status):
        with open(os.path.join(self.cwd, "records", name), "w") as fh:
            json.dump({"status": status}, fh)

    def stop(self, **event):
        return run(GATE, {"cwd": self.cwd, **event}, GATE_CONFIG=self.config)

    def test_blocks_once_then_allows(self):
        self.write_record("a.json", "generated")
        self.write_record("b.json", "checked")
        out, _ = self.stop()
        self.assertEqual(json.loads(out)["decision"], "block")
        self.assertIn("make check", out)
        self.assertIn("a.json", out)
        self.assertNotIn("b.json", out)
        out, err = self.stop(stop_hook_active=True)
        self.assertEqual(out, "")
        self.assertIn("still pending", err)

    def test_double_star_recurses(self):
        with open(self.config, "w") as fh:
            json.dump({"gates": [{"name": "check", "records_glob": "records/**/*.json",
                                  "pending_statuses": ["generated"], "remediation": "make check"}]}, fh)
        os.makedirs(os.path.join(self.cwd, "records", "a", "b"))
        with open(os.path.join(self.cwd, "records", "a", "b", "deep.json"), "w") as fh:
            json.dump({"status": "generated"}, fh)
        out, _ = self.stop()
        self.assertIn("deep.json", out)

    def test_clear_and_broken_config_allow(self):
        self.write_record("a.json", "checked")
        self.assertEqual(self.stop()[0], "")
        with open(self.config, "w") as fh:
            fh.write("{broken")
        self.write_record("b.json", "generated")
        self.assertEqual(self.stop()[0], "")


if __name__ == "__main__":
    unittest.main()
