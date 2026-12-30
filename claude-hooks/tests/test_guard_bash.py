"""Run kit/guards/guard-bash.sh as Claude Code does, from a copy of the kit in a scratch project.

Needs bash 4.4 or later and node. Set $BASH_FOR_TESTS to a bash that is not first on PATH.
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

KIT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kit")
ALLOW, BLOCK = 0, 2
NO_CPU_LIMIT_ON_WINDOWS = ("guard-bash.sh's CPU limit (ulimit -t) is not enforced by Git bash on Windows, "
                           "so the brace expansion runs on and the test hangs")
SESSION = "s-1"


def find_bash():
    for cand in (os.environ.get("BASH_FOR_TESTS"), shutil.which("bash"), "/opt/homebrew/bin/bash",
                 "/usr/local/bin/bash"):
        if not cand or not os.path.exists(cand):
            continue
        try:
            out = subprocess.run([cand, "-c", "echo ${BASH_VERSINFO[0]}${BASH_VERSINFO[1]}"],
                                 capture_output=True, text=True, timeout=10).stdout.strip()
        except OSError:
            continue
        if out.isdigit() and int(out) >= 44:
            return cand
    return None


BASH = find_bash()


@unittest.skipUnless(BASH and shutil.which("node"), "needs bash 4.4+ and node")
class GuardBashTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.realpath(self.tmp)
        kit = shutil.copytree(KIT, os.path.join(self.root, ".claude", "hooks", "kit"))
        shutil.copy(os.path.join(kit, "guards", "guards.example.json"),
                    os.path.join(kit, "guards", "guards.json"))
        self.guard = os.path.join(kit, "guards", "guard-bash.sh")
        os.makedirs(os.path.join(self.root, "out", "state"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def dev_mode_on(self):
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(os.path.join(self.root, ".claude", "guard-dev-mode.json"), "w") as fh:
            json.dump({"enabledAt": now, "sessionId": SESSION}, fh)

    def run_guard(self, command, agent_type=""):
        payload = {"tool_input": {"command": command}, "agent_type": agent_type,
                   "session_id": SESSION, "cwd": self.root}
        env = {k: v for k, v in os.environ.items() if k != "GUARD_DEV_MARKER_PATH"}
        proc = subprocess.run([BASH, self.guard], input=json.dumps(payload).encode(),
                              capture_output=True, timeout=30, env=env)
        return proc.returncode, proc.stderr.decode()

    def assertDecision(self, expected, command, agent_type=""):
        code, err = self.run_guard(command, agent_type)
        self.assertEqual(code, expected, f"{command!r} as {agent_type or 'main'}: {err}")

    def test_dev_mode_redirects_stay_inside_the_project(self):
        self.dev_mode_on()
        self.assertDecision(ALLOW, "echo x > out/a.txt")
        self.assertDecision(ALLOW, "echo x >> out/a.txt 2>/dev/null")
        for command in ("echo x > ~/.profile", "echo x > /tmp/elsewhere", "echo x > ../sibling.txt",
                        "echo x <>/tmp/f", "echo x >| /tmp/f", "echo x >&/tmp/f",
                        "echo x > .claude/hooks/kit/guards/guards.json", "echo x > ou*"):
            with self.subTest(command):
                self.assertDecision(BLOCK, command)

    def test_redirects_need_dev_mode(self):
        self.assertDecision(BLOCK, "echo x > out/a.txt")
        self.assertDecision(ALLOW, "ls 2>&1 >/dev/null")

    def test_dev_mode_is_not_for_subagents_when_no_pipeline_list_is_set(self):
        # guards.example.json holds only <placeholder> pipeline agents, which count as no list.
        self.dev_mode_on()
        self.assertDecision(ALLOW, "echo x > out/a.txt")
        self.assertDecision(BLOCK, "echo x > out/a.txt", agent_type="helper")

    def test_the_dev_mode_marker_and_preflight_cache_cannot_be_forged(self):
        for command in ("cp out/state/a.json .claude/guard-dev-mode.json",
                        "mv out/state/a.json .claude/preflight-cache/s-1.json",
                        "touch .claude/guard-dev-mode.json"):
            with self.subTest(command):
                self.assertDecision(BLOCK, command)
        self.dev_mode_on()
        self.assertDecision(BLOCK, "echo {} > .claude/guard-dev-mode.json")
        self.assertDecision(ALLOW, "cp out/state/a.json out/state/b.json")

    def test_a_quoted_heredoc_body_is_text(self):
        self.assertDecision(ALLOW, "cat <<'EOF'\nIt costs $5, see `notes.md` and a << b.\nEOF")
        self.assertDecision(ALLOW, 'cat <<"EOF"\n$(not run)\nEOF')
        self.assertDecision(BLOCK, "cat <<EOF\n$HOME\nEOF")
        self.assertDecision(BLOCK, "echo $HOME")
        self.assertDecision(BLOCK, "cat <<'EOF' $HOME\nbody\nEOF")

    def test_a_quoted_or_escaped_heredoc_operator_does_not_hide_the_next_lines(self):
        for command in ("echo \"<<'X'\"\nrm -rf ~\nX", "echo \\<<'X'\nrm -rf ~\nX", "cat <<<'X'\nX"):
            with self.subTest(command):
                self.assertDecision(BLOCK, command)

    def test_powershell_does_not_run_its_stdin(self):
        self.assertDecision(BLOCK, "echo 'Remove-Item x' | pwsh")
        self.assertDecision(BLOCK, "pwsh <<'EOF'\nRemove-Item x\nEOF")

    @unittest.skipIf(sys.platform == "win32", NO_CPU_LIMIT_ON_WINDOWS)
    def test_a_huge_brace_range_is_refused_quickly(self):
        """Hangs on Windows (CI run 52715149082, windows-latest: check_all's 600 s ran out in this test).
        The `ulimit -t 2` at kit/guards/guard-bash.sh:287 is what stops the expansion, and Git bash
        cannot enforce it, so the guard runs on; subprocess.run's timeout then kills only the bash
        launcher and waits without limit on the pipe the working bash still holds."""
        start = time.monotonic()
        self.assertDecision(BLOCK, "echo {1..99999999}")
        self.assertLess(time.monotonic() - start, 8)


if __name__ == "__main__":
    unittest.main()
