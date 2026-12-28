import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parent.parent
RUNNER = MODULE / "hook_runner.py"
sys.path.insert(0, str(MODULE))
import hook_runner  # noqa: E402
from _kitpath import resolve  # noqa: E402

GIT_ID = ["-c", "user.name=tester", "-c", "user.email=tester@example.com", "-c", "commit.gpgsign=false"]
FAKE_KEY = "AK" + "IA" + "QWERTYUIOPASDFGH"          # built at runtime so this file holds no literal
PEM = "-----BEGIN " + "RSA PRIVATE KEY-----"


def git(repo, *args, check=True, env=None):
    p = subprocess.run(["git"] + GIT_ID + list(args), cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       env=env)
    if check and p.returncode != 0:
        raise AssertionError(p.stderr.decode())
    return p


class RepoCase(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "core.autocrlf", "false")
        (self.repo / ".githooks.json").write_text("{}", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def put(self, rel, data, stage=True):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        if stage:
            git(self.repo, "add", "--", rel)

    def run_hook(self, *args, stdin=""):
        p = subprocess.run([sys.executable, str(RUNNER)] + list(args), cwd=self.repo, input=stdin.encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return p.returncode, p.stdout.decode(), p.stderr.decode()


class PreCommitTests(RepoCase):
    def test_clean_commit_passes(self):
        self.put("src/app.py", "print('ok')\n")
        self.put("cfg.json", '{"a": 1}\n')
        self.put(".env.example", "API_URL=https://example.com\n")
        code, out, err = self.run_hook("pre-commit")
        self.assertEqual(code, 0, out + err)

    def test_each_check_fires(self):
        self.put("a.py", f"key = '{FAKE_KEY}'\n")
        self.put("b.txt", "x\n" + "<" * 7 + " HEAD\ny\n")
        self.put("c.json", "{bad json}\n")
        self.put("d.txt", "line\r\nline\r\n")
        self.put("e.txt", b"\xef\xbb\xbfhello\n")
        self.put("f.py", "x = 1   \n")
        self.put(".env", "X=1\n")
        self.put("conf/server.pem", "not really\n")
        self.put("big.dat", "a" * (600 * 1024))
        self.put("blob.bin", b"\x00\x01\x02")
        code, out, _ = self.run_hook("pre-commit")
        self.assertEqual(code, 1)
        expected = {"a.py": "secret", "b.txt:2": "conflict-marker", "c.json": "invalid-json", "d.txt:1": "crlf",
                    "e.txt:1": "bom", "f.py:1": "trailing-whitespace", ".env": "forbidden-path",
                    "conf/server.pem": "forbidden-path", "big.dat": "large-file", "blob.bin": "binary-file"}
        for loc, check in expected.items():
            self.assertTrue(any(line.startswith(loc) and f"  {check}  " in line for line in out.splitlines()),
                            f"{loc} {check} missing in:\n{out}")
        self.assertNotIn(FAKE_KEY, out, "a secret value must never be printed")

    def test_staged_content_not_working_tree(self):
        self.put("app.py", "print('clean')\n")
        (self.repo / "app.py").write_text(f"k = '{FAKE_KEY}'\n", encoding="utf-8")  # unstaged change
        self.assertEqual(self.run_hook("pre-commit")[0], 0)
        self.put("other.py", f"k = '{FAKE_KEY}'\n")
        (self.repo / "other.py").write_text("print('clean now')\n", encoding="utf-8")  # staged is still bad
        code, out, _ = self.run_hook("pre-commit")
        self.assertEqual(code, 1)
        self.assertIn("other.py", out)

    def test_trailing_whitespace_only_on_added_lines(self):
        self.put("legacy.py", "old = 1   \n")
        git(self.repo, "commit", "-q", "--no-verify", "-m", "chore: legacy")
        self.put("legacy.py", "old = 1   \nnew = 2\n")
        self.assertEqual(self.run_hook("pre-commit")[0], 0)

    def test_placeholder_is_not_a_secret(self):
        self.put("a.py", "password = '<your-password-here>'\n")
        self.assertEqual(self.run_hook("pre-commit")[0], 0)

    def test_private_key_detected(self):
        self.put("k.txt", PEM + "\nabc\n")
        code, out, _ = self.run_hook("pre-commit")
        self.assertEqual(code, 1)
        self.assertIn("private-key", out)


class SiblingScannerTests(RepoCase):
    def scanner(self):
        return resolve("secrets-scan", "secrets_scan", start=hook_runner.HERE)

    def test_uses_toolkit_scanner(self):
        self.put("a.py", f"k = '{FAKE_KEY}'\n")
        code, out, _ = self.run_hook("pre-commit")
        self.assertEqual(code, 1)
        self.assertIn("aws-access-key", out)
        hook_runner._SCANNER.clear()
        self.addCleanup(hook_runner._SCANNER.clear)
        label, _ = hook_runner.secrets_scanner({"secrets_scan_path": None})
        self.assertIn("secrets_scan.py", label)

    def test_the_patterns_have_one_owner(self):
        for gone in ("BUILTIN_SECRETS", "PLACEHOLDER"):
            self.assertFalse(hasattr(hook_runner, gone), gone)

    def test_the_scanner_copy_in_the_repo_is_not_flagged_but_another_file_is(self):
        scanner = self.scanner()
        self.put("tools/ss/secrets_scan.py", scanner.read_bytes())
        (self.repo / ".githooks.json").write_text(
            json.dumps({"secrets_scan_path": str(self.repo / "tools/ss/secrets_scan.py")}), encoding="utf-8")
        self.assertEqual(self.run_hook("pre-commit")[0], 0)
        self.put("tools/other.py", scanner.read_bytes())
        code, out, _ = self.run_hook("pre-commit")
        self.assertEqual(code, 1)
        self.assertIn("tools/other.py", out)

    def test_a_scanner_path_that_is_missing_is_exit_2(self):
        (self.repo / ".githooks.json").write_text(json.dumps({"secrets_scan_path": "nope.py"}), encoding="utf-8")
        self.put("a.py", "x = 1\n")
        code, _, err = self.run_hook("pre-commit")
        self.assertEqual(code, 2, err)
        self.assertIn("secrets scanner unavailable", err)

    def test_a_scanner_that_will_not_load_is_exit_2(self):
        self.put("bad_scan.py", "def scan_text(:\n")
        (self.repo / ".githooks.json").write_text(
            json.dumps({"secrets_scan_path": str(self.repo / "bad_scan.py")}), encoding="utf-8")
        self.put("a.py", "x = 1\n")
        self.assertEqual(self.run_hook("pre-commit")[0], 2)


class BaselineTests(RepoCase):
    def baseline(self, entries):
        (self.repo / ".githooks").mkdir(exist_ok=True)
        (self.repo / ".githooks/secrets-baseline.json").write_text(json.dumps({"allow": entries}), encoding="utf-8")

    def test_baseline_suppresses_a_known_finding(self):
        self.put("docs/example.md", f"key = '{FAKE_KEY}'\n")
        self.put("src/real.py", f"key = '{FAKE_KEY}'\n")
        self.baseline([{"path": "docs/example.md", "kind": "aws-access-key", "reason": "documents the format"}])
        code, out, _ = self.run_hook("pre-commit")
        self.assertEqual(code, 1)
        self.assertIn("src/real.py", out)
        self.assertNotIn("docs/example.md", out)

    def test_baseline_covers_only_the_listed_kind(self):
        self.put("docs/example.md", f"key = '{FAKE_KEY}'\n{PEM}\n")
        self.baseline([{"path": "docs/example.md", "kind": "aws-access-key", "reason": "documents the format"}])
        code, out, _ = self.run_hook("pre-commit")
        self.assertEqual(code, 1)
        self.assertIn("private-key", out)
        self.assertNotIn("aws-access-key", out)

    def test_a_listed_file_alone_passes(self):
        self.put("docs/example.md", f"key = '{FAKE_KEY}'\n")
        self.baseline([{"path": "docs/example.md", "kind": "aws-access-key", "reason": "documents the format"}])
        self.assertEqual(self.run_hook("pre-commit")[0], 0)

    def test_a_malformed_baseline_is_exit_2(self):
        (self.repo / ".githooks").mkdir()
        (self.repo / ".githooks/secrets-baseline.json").write_text('{"allow": [{"path": "a"}]}', encoding="utf-8")
        self.put("a.py", "x = 1\n")
        self.assertEqual(self.run_hook("pre-commit")[0], 2)


class CommitHeaderTests(unittest.TestCase):
    def test_commit_header_uses_release_version(self):
        mod = hook_runner.release_module()
        seen = []
        real = mod.HEADER

        class Spy:
            def match(self, subject):
                seen.append(subject)
                return real.match(subject)

        with mock.patch.object(mod, "HEADER", Spy()):
            self.assertEqual(hook_runner.check_commit_msg("feat!: x", hook_runner.DEFAULTS), [])
            self.assertTrue(hook_runner.check_commit_msg("added stuff", hook_runner.DEFAULTS))
        self.assertEqual(seen, ["feat!: x", "added stuff"])

    def test_the_policy_stays_here(self):
        cfg = {"commit_msg": {"types": ["feat"], "max_subject": 20, "require_scope": True, "allow_prefixes": ["Merge "]}}
        check = hook_runner.check_commit_msg
        self.assertEqual(check("feat(api): ok", cfg), [])
        self.assertTrue(check("feat: no scope", cfg))
        self.assertTrue(check("fix(api): type not allowed", cfg))
        self.assertTrue(check("feat(api): " + "x" * 30, cfg))
        self.assertEqual(check("Merge branch 'x'", cfg), [])

    def test_scope_pattern_defaults_to_the_old_rule_and_is_configurable(self):
        check, cfg = hook_runner.check_commit_msg, hook_runner.DEFAULTS
        self.assertEqual(check("feat(api/v2): ok", cfg), [])
        self.assertTrue(check("feat(Foo Bar): x", cfg))
        loose = {"commit_msg": dict(cfg["commit_msg"], scope_pattern=r"[A-Za-z ]+")}
        self.assertEqual(check("feat(Foo Bar): x", loose), [])
        self.assertTrue(check("feat(a1): x", loose))

    def test_a_type_with_a_hyphen_cannot_match_header(self):
        cfg = {"commit_msg": {"types": ["feat-x"], "max_subject": 72, "allow_prefixes": []}}
        self.assertTrue(hook_runner.check_commit_msg("feat-x: y", cfg))


class MessageAndBranchTests(RepoCase):
    def msg(self, text):
        p = self.repo / "MSG"
        p.write_text(text, encoding="utf-8")
        return self.run_hook("commit-msg", str(p))

    def test_commit_messages(self):
        self.assertEqual(self.msg("feat(api): add pagination\n\nbody\n")[0], 0)
        self.assertEqual(self.msg("fix!: drop legacy flag\n# comment line\n")[0], 0)
        self.assertEqual(self.msg("Merge branch 'x'\n")[0], 0)
        self.assertEqual(self.msg("added stuff\n")[0], 1)
        self.assertEqual(self.msg("feat: " + "x" * 80 + "\n")[0], 1)
        self.assertEqual(self.msg("feat: ok\nno blank line\n")[0], 1)
        self.assertEqual(self.msg("# only comments\n")[0], 1)

    def test_branch_names(self):
        cfg = hook_runner.DEFAULTS
        self.assertEqual(hook_runner.check_branch("feat/add-login", cfg), [])
        self.assertEqual(hook_runner.check_branch("release/1.2.0", cfg), [])
        self.assertTrue(hook_runner.check_branch("My_Branch", cfg))
        self.assertEqual(hook_runner.check_branch("HEAD", cfg), [])

    def test_pre_push_checks_branch_and_messages(self):
        self.put("a.txt", "a\n")
        git(self.repo, "commit", "-q", "--no-verify", "-m", "feat: first")
        git(self.repo, "checkout", "-q", "-b", "Bad_Branch")
        self.put("b.txt", "b\n")
        git(self.repo, "commit", "-q", "--no-verify", "-m", "wip")
        sha = git(self.repo, "rev-parse", "HEAD").stdout.decode().strip()
        line = f"refs/heads/Bad_Branch {sha} refs/heads/Bad_Branch {'0' * 40}\n"
        code, out, _ = self.run_hook("pre-push", stdin=line)
        self.assertEqual(code, 1)
        self.assertIn("branch-name", out)
        self.assertIn("commit:", out)

    def test_all_files_mode_for_ci(self):
        self.put("ok.py", "print(1)\n")
        git(self.repo, "commit", "-q", "--no-verify", "-m", "feat: ok")
        base = git(self.repo, "rev-parse", "HEAD").stdout.decode().strip()
        self.assertEqual(self.run_hook("--all-files")[0], 0)
        self.put("bad.json", "{")
        git(self.repo, "commit", "-q", "--no-verify", "-m", "oops")
        code, out, _ = self.run_hook("--all-files", "--branch", "feat/x", "--range", f"{base}..HEAD")
        self.assertEqual(code, 1)
        self.assertIn("invalid-json", out)
        self.assertIn("commit-msg", out)

    def test_bad_config_exit_2(self):
        (self.repo / ".githooks.json").write_text("{nope", encoding="utf-8")
        self.assertEqual(self.run_hook("pre-commit")[0], 2)


class InstallEndToEndTests(RepoCase):
    def test_installed_hooks_block_real_commits(self):
        if not shutil.which("sh"):
            self.skipTest("no sh")
        dest = self.repo / ".githooks"
        shutil.copytree(MODULE, dest, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        # what a generated project carries: the two modules git-hooks depends on, and a registry naming them
        for name, export, rel in (("secrets-scan", "secrets_scan", "secrets_scan.py"), ("release-version", "release", "release.py")):
            shutil.copy(resolve(name, export, start=MODULE), dest / rel)
        (self.repo / "registry.json").write_text(json.dumps({"version": 1, "modules": {
            "git-hooks": {"path": ".githooks", "exports": {}},
            "secrets-scan": {"path": ".githooks", "exports": {"secrets_scan": "secrets_scan.py"}},
            "release-version": {"path": ".githooks", "exports": {"release": "release.py"}}}}), encoding="utf-8")
        p = subprocess.run(["sh", str(dest / "install.sh"), "--repo", str(self.repo)], cwd=self.repo,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(b"preview only", p.stdout)
        self.assertEqual(git(self.repo, "config", "--get", "core.hooksPath", check=False).returncode, 1)
        p = subprocess.run(["sh", str(dest / "install.sh"), "--repo", str(self.repo), "--apply"], cwd=self.repo,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(git(self.repo, "config", "--get", "core.hooksPath").stdout.decode().strip(), ".githooks/hooks")
        env = dict(os.environ, GIT_HOOKS_PYTHON=sys.executable.replace("\\", "/"))
        self.put("app.py", "print('hi')\n")
        bad = git(self.repo, "commit", "-m", "not conventional", check=False, env=env)
        self.assertNotEqual(bad.returncode, 0, "commit-msg hook should block")
        good = git(self.repo, "commit", "-m", "feat: add app", check=False, env=env)
        self.assertEqual(good.returncode, 0, good.stderr.decode())
        self.put("leak.py", f"k = '{FAKE_KEY}'\n")
        blocked = git(self.repo, "commit", "-m", "feat: leak", check=False, env=env)
        self.assertNotEqual(blocked.returncode, 0, "pre-commit hook should block the secret")


if __name__ == "__main__":
    unittest.main()
