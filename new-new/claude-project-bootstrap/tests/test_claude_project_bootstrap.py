"""Offline tests for claude_project_bootstrap.py. Every test works in a temp dir; the source kit is
a small fake built per test, so the real `Gates and Hooks/` folder is never touched."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import claude_project_bootstrap as cpb  # noqa: E402

FAKE_SETTINGS = {
    "hooks": {
        "PreToolUse": [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "bash \"$CLAUDE_PROJECT_DIR/.claude/hooks/kit/guards/guard-bash.sh\""}]},
            {"matcher": "mcp__<pg-server>__query", "hooks": [{"type": "command", "command": "x"}]},
        ],
        "SubagentStop": [{"matcher": "<author-agent>", "hooks": [{"type": "command", "command": "y"}]}],
    }
}


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cpb.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class BootstrapTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.target = root / "project"
        self.target.mkdir()
        self.kit = root / "kit"
        (self.kit / "guards").mkdir(parents=True)
        (self.kit / "common").mkdir()
        (self.kit / "guards" / "guard-bash.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (self.kit / "guards" / "guards.example.json").write_text('{"a": "<x>"}\n', encoding="utf-8")
        (self.kit / "guards" / "guards.json").write_text('{"a": "local"}\n', encoding="utf-8")
        (self.kit / "common" / "_KitCommon.ps1").write_text("# common\n", encoding="utf-8")
        (self.kit / "settings.example.json").write_text(json.dumps(FAKE_SETTINGS), encoding="utf-8")
        self.cfg = root / "vars.json"
        self.cfg.write_text(json.dumps({
            "project_name": "demo-project", "purpose": "Demo purpose.",
            "data_rules": ["synthetic data only"], "definition_of_done": ["tests green"],
            "test_commands": "python -m unittest discover -s tests"}), encoding="utf-8")
        self.base = ["--target", str(self.target), "--kit-source", str(self.kit), "--config", str(self.cfg)]

    def tearDown(self):
        self._tmp.cleanup()

    def settings(self):
        return json.loads((self.target / ".claude" / "settings.json").read_text(encoding="utf-8"))

    # -- dry run / apply / idempotence

    def test_dry_run_writes_nothing_and_prints_diff(self):
        code, out, _ = run("init", *self.base)
        self.assertEqual(code, 0)
        self.assertIn("+++ b/CLAUDE.md", out)
        self.assertIn("+++ b/.claude/settings.json", out)
        self.assertIn("dry run", out)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_apply_writes_everything(self):
        code, _, _ = run("init", *self.base, "--apply")
        self.assertEqual(code, 0)
        claude_md = (self.target / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("# demo-project", claude_md)
        self.assertIn("- synthetic data only", claude_md)
        self.assertNotIn("{{", claude_md)
        for name in cpb.AGENTS:
            text = (self.target / ".claude" / "agents" / f"{name}.md").read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\nname: " + name + "\n"), name)
            self.assertIn("\ntools: ", text)
            self.assertIn("\ndescription: ", text)
        verifier = (self.target / ".claude" / "agents" / "verifier.md").read_text(encoding="utf-8")
        self.assertIn("Default verdict: **REFUTED**", verifier)
        for name in cpb.SKILLS:
            self.assertTrue((self.target / ".claude" / "skills" / name / "SKILL.md").exists())
        kit = self.target / ".claude" / "hooks" / "kit"
        self.assertTrue((kit / "guards" / "guard-bash.sh").exists())
        self.assertTrue((kit / "common" / "_KitCommon.ps1").exists())
        # seeded from the example, NOT the filled-in local config in the source kit
        self.assertEqual(json.loads((kit / "guards" / "guards.json").read_text(encoding="utf-8")), {"a": "<x>"})

    def test_idempotent(self):
        run("init", *self.base, "--apply")
        code, out, _ = run("init", *self.base)
        self.assertEqual(code, 0)
        self.assertNotIn("+++", out)
        self.assertRegex(out, r"summary: unchanged \d+\n")
        code, out, _ = run("check", *self.base)
        self.assertEqual(code, 0, out)

    def test_source_kit_never_modified(self):
        before = {p: p.read_bytes() for p in self.kit.rglob("*") if p.is_file()}
        run("init", *self.base, "--apply")
        after = {p: p.read_bytes() for p in self.kit.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    # -- settings content

    def test_locked_permissions_and_hooks(self):
        run("init", *self.base, "--apply")
        s = self.settings()
        perms = s["permissions"]
        self.assertEqual(perms["defaultMode"], "default")
        self.assertEqual(perms["disableBypassPermissionsMode"], "disable")
        self.assertIn("WebFetch", perms["deny"])
        self.assertIn("Bash(git push:*)", perms["deny"])
        self.assertIn("Edit", perms["ask"])
        self.assertNotIn("Edit", perms["allow"])
        matchers = [e["matcher"] for e in s["hooks"]["PreToolUse"]]
        self.assertEqual(matchers, ["Bash"])          # placeholder entry dropped
        self.assertNotIn("SubagentStop", s["hooks"])  # only placeholder entries there

    def test_profiles_differ(self):
        run("init", *self.base, "--profile", "analysis", "--apply")
        perms = self.settings()["permissions"]
        self.assertIn("Write(./analysis/**)", perms["allow"])
        self.assertIn("Edit(./src/**)", perms["deny"])
        self.assertIn("WebFetch", perms["deny"])

    def test_merge_never_clobbers_existing_keys(self):
        claude = self.target / ".claude"
        claude.mkdir()
        (claude / "settings.json").write_text(json.dumps({
            "model": "claude-opus-5-5",
            "permissions": {"defaultMode": "acceptEdits", "deny": ["Bash(make deploy:*)"]},
        }), encoding="utf-8")
        code, out, _ = run("init", *self.base, "--apply")
        self.assertEqual(code, 0)
        self.assertIn("permissions.defaultMode: kept", out)
        s = self.settings()
        self.assertEqual(s["model"], "claude-opus-5-5")
        self.assertEqual(s["permissions"]["defaultMode"], "acceptEdits")
        self.assertEqual(s["permissions"]["deny"][0], "Bash(make deploy:*)")
        self.assertIn("WebFetch", s["permissions"]["deny"])
        # the kept clash is drift from the profile
        code, out, _ = run("check", *self.base)
        self.assertEqual(code, 1)
        self.assertIn("CONFLICT", out)

    def test_existing_claude_md_kept(self):
        (self.target / "CLAUDE.md").write_text("# mine\n", encoding="utf-8")
        run("init", *self.base, "--apply")
        self.assertEqual((self.target / "CLAUDE.md").read_text(encoding="utf-8"), "# mine\n")
        code, _, _ = run("check", *self.base)
        self.assertEqual(code, 0)

    def test_invalid_existing_settings_fails_closed(self):
        (self.target / ".claude").mkdir()
        (self.target / ".claude" / "settings.json").write_text("{not json", encoding="utf-8")
        code, _, err = run("init", *self.base, "--apply")
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)
        self.assertFalse((self.target / "CLAUDE.md").exists())

    # -- check / drift

    def test_check_detects_drift(self):
        self.assertEqual(run("check", *self.base)[0], 1)  # nothing there yet
        run("init", *self.base, "--apply")
        s = self.settings()
        s["permissions"]["deny"].remove("WebFetch")
        (self.target / ".claude" / "settings.json").write_text(json.dumps(s), encoding="utf-8")
        (self.target / ".claude" / "agents" / "verifier.md").unlink()
        (self.target / ".claude" / "hooks" / "kit" / "guards" / "guard-bash.sh").write_text("tampered", encoding="utf-8")
        code, out, _ = run("check", *self.base)
        self.assertEqual(code, 1)
        self.assertIn("DRIFTED   .claude/settings.json", out)
        self.assertIn("MISSING   .claude/agents/verifier.md", out)
        self.assertIn("guard-bash.sh", out)

    def test_agent_without_frontmatter_is_drift(self):
        run("init", *self.base, "--apply")
        (self.target / ".claude" / "agents" / "reviewer.md").write_text("no frontmatter\n", encoding="utf-8")
        code, out, _ = run("check", *self.base)
        self.assertEqual(code, 1)
        self.assertIn("frontmatter lacks name, description, tools", out)

    # -- options

    def test_kit_print_and_none(self):
        code, out, _ = run("init", *self.base, "--kit", "print", "--apply")
        self.assertEqual(code, 0)
        self.assertIn("install-kit.ps1", out)
        self.assertFalse((self.target / ".claude" / "hooks").exists())
        self.assertIn("hooks", self.settings())
        self.assertEqual(run("check", *self.base, "--kit", "print")[0], 1)  # wired but not installed

        other = Path(self._tmp.name) / "other"
        other.mkdir()
        run("init", "--target", str(other), "--kit-source", str(self.kit), "--kit", "none", "--apply")
        s = json.loads((other / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertNotIn("hooks", s)

    def test_missing_kit_source_degrades(self):
        code, out, _ = run("init", "--target", str(self.target), "--kit-source",
                           str(Path(self._tmp.name) / "nope"), "--apply")
        self.assertEqual(code, 0)
        self.assertIn("kit source not found", out)
        self.assertTrue((self.target / "CLAUDE.md").exists())

    def test_mcp_and_provider_fragments(self):
        run("init", *self.base, "--mcp", "--provider", "bedrock", "--apply")
        mcp = json.loads((self.target / ".mcp.json").read_text(encoding="utf-8"))
        self.assertIn("mcpServers", mcp)
        self.assertEqual(self.settings()["env"]["CLAUDE_CODE_USE_BEDROCK"], "1")
        self.assertEqual(run("check", *self.base, "--mcp", "--provider", "bedrock")[0], 0)

    def test_provider_fragments_hold_no_secrets(self):
        for prov in cpb.PROVIDERS:
            text = (HERE / prov / "settings.fragment.json").read_text(encoding="utf-8")
            json.loads(text)
            self.assertNotRegex(text, r"(?i)(sk-|AKIA|secret\"\s*:\s*\"[^<])")

    def test_bad_input(self):
        self.assertEqual(run("init", *self.base, "--profile", "nope")[0], 2)
        self.assertEqual(run("init", *self.base, "--profile", "_base")[0], 2)
        self.assertEqual(run("init", "--target", str(self.target / "missing"))[0], 2)
        self.assertEqual(run("bogus")[0], 2)

    # -- helpers

    def test_render_is_strict(self):
        self.assertEqual(cpb.render("a {{x}} b", {"x": "1"}, "t"), "a 1 b")
        with self.assertRaises(cpb.BadInput):
            cpb.render("{{y}}", {"x": "1"}, "t")

    def test_deep_merge(self):
        conflicts = []
        out = cpb.deep_merge({"a": 1, "l": [1, 2], "d": {"k": "old"}},
                             {"a": 2, "l": [2, 3], "d": {"k": "new", "n": 1}, "z": 0}, conflicts=conflicts)
        self.assertEqual(out, {"a": 1, "l": [1, 2, 3], "d": {"k": "old", "n": 1}, "z": 0})
        self.assertEqual([c[0] for c in conflicts], ["a", "d.k"])
        self.assertEqual(cpb.deep_merge({"a": 1}, {"a": 2}, existing_wins=False), {"a": 2})

    def test_profiles_command(self):
        code, out, _ = run("profiles")
        self.assertEqual(code, 0)
        for name in ("locked", "standard", "analysis"):
            self.assertIn(name, out)
        self.assertNotIn("_base", out)


if __name__ == "__main__":
    unittest.main()
