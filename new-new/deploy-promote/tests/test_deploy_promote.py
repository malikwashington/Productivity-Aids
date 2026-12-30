"""Offline tests for deploy_promote.py. Deploy and smoke commands are tiny `python -c` programs."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
import deploy_promote as dp  # noqa: E402

GOOD = "a" * 64
GOOD2 = "b" * 64
BAD = "f" * 64  # the smoke command fails for this digest

# deploy writes "<env> <digest>" into deployed.txt; smoke exits 1 when digest == BAD
DEPLOY = [sys.executable, "-c", "import sys;open('deployed.txt','a').write(sys.argv[1]+' '+sys.argv[2]+'\\n')",
          "{env}", "{digest}"]
SMOKE = [sys.executable, "-c", "import sys;sys.exit(1 if sys.argv[1]==sys.argv[2] else 0)", "{digest}", BAD]


def run(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = dp.main(list(argv))
    return rc, buf.getvalue()


class PromoteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = {
            "envs": [
                {"name": "dev", "predecessor": None, "approvals_required": 0, "checks": []},
                {"name": "test", "predecessor": "dev", "approvals_required": 1,
                 "checks": [{"name": "release-notes", "path_exists": "notes.md"}]},
                {"name": "prod", "predecessor": "test", "approvals_required": 2,
                 "checks": [{"name": "always-ok", "command": [sys.executable, "-c", "pass"]}]},
            ],
            "deploy": DEPLOY, "smoke": SMOKE,
            "hooks": {"change_window": "optional"},
        }
        self.write_cfg()
        (self.tmp / "notes.md").write_text("ok", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_cfg(self):
        self.path = str(self.tmp / "promote.json")
        Path(self.path).write_text(json.dumps(self.cfg), encoding="utf-8")

    def ledger(self):
        p = self.tmp / "ledger.jsonl"
        return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def apply(self, digest, env, *extra):
        return run("apply", "--config", self.path, "--artifact", digest, "--to", env,
                   "--who", "deployer", "--no-hooks", "--apply", *extra)

    # -- gates
    def test_bad_digest_is_exit_2(self):
        rc, out = run("plan", "--config", self.path, "--artifact", "nothex", "--to", "dev")
        self.assertEqual(rc, 2)

    def test_unknown_env_is_exit_2(self):
        rc, _ = run("plan", "--config", self.path, "--artifact", GOOD, "--to", "qa")
        self.assertEqual(rc, 2)

    def test_bad_config_predecessor_order(self):
        self.cfg["envs"][1]["predecessor"] = "prod"
        self.write_cfg()
        rc, out = run("status", "--config", self.path)
        self.assertEqual(rc, 2)

    def test_plan_refuses_without_predecessor_health(self):
        rc, out = run("plan", "--config", self.path, "--artifact", GOOD, "--to", "test", "--approved-by", "r1")
        self.assertEqual(rc, 1)
        self.assertIn("no healthy record in dev", out)

    def test_entry_env_and_prefix(self):
        rc, out = run("plan", "--config", self.path, "--artifact", "sha256:" + GOOD.upper(), "--to", "dev")
        self.assertEqual(rc, 0, out)

    def test_self_approval_not_counted(self):
        self.assertEqual(self.apply(GOOD, "dev")[0], 0)
        rc, out = run("plan", "--config", self.path, "--artifact", GOOD, "--to", "test",
                      "--who", "deployer", "--approved-by", "deployer")
        self.assertEqual(rc, 1)
        self.assertIn("not counted", out)

    def test_committer_cannot_approve(self):
        self.cfg["envs"][2]["approvals_required"] = 1
        self.write_cfg()
        self.assertEqual(self.apply(GOOD, "dev")[0], 0)
        self.assertEqual(self.apply(GOOD, "test", "--approved-by", "r1")[0], 0)
        before, deployed = self.ledger(), (self.tmp / "deployed.txt").read_text()
        rc, out = self.apply(GOOD, "prod", "--committer", "dev-1", "--approved-by", "dev-1")
        self.assertEqual(rc, 1, out)
        self.assertIn("REFUSED", out)
        self.assertIn("committer dev-1 not counted", out)
        self.assertEqual(self.ledger(), before)
        self.assertEqual((self.tmp / "deployed.txt").read_text(), deployed)

    def test_no_hooks_run_says_evidence_skipped_and_writes_only_the_deploy_row(self):
        rc, out = self.apply(GOOD, "dev")
        self.assertEqual(rc, 0, out)
        self.assertIn("release: healthy; evidence: skipped (--no-hooks)", out)
        self.assertEqual([r["action"] for r in self.ledger()], ["deploy"])
        self.assertEqual(self.apply(GOOD, "dev")[0], 0)
        rc, out = run("status", "--config", self.path)
        self.assertIn("healthy", out)

    def test_path_check_missing(self):
        self.assertEqual(self.apply(GOOD, "dev")[0], 0)
        (self.tmp / "notes.md").unlink()
        rc, out = run("plan", "--config", self.path, "--artifact", GOOD, "--to", "test", "--approved-by", "r1")
        self.assertEqual(rc, 1)
        self.assertIn("missing", out)

    # -- apply
    def test_preview_runs_nothing(self):
        rc, out = run("apply", "--config", self.path, "--artifact", GOOD, "--to", "dev", "--no-hooks")
        self.assertEqual(rc, 0)
        self.assertIn("preview only", out)
        self.assertEqual(self.ledger(), [])
        self.assertFalse((self.tmp / "deployed.txt").exists())

    def test_promote_same_digest_through_all_envs(self):
        self.assertEqual(self.apply(GOOD, "dev")[0], 0)
        self.assertEqual(self.apply(GOOD, "test", "--approved-by", "r1")[0], 0)
        rc, out = self.apply(GOOD, "prod", "--approved-by", "r1", "--approved-by", "r2")
        self.assertEqual(rc, 0, out)
        self.assertEqual([(r["env"], r["result"]) for r in self.ledger()],
                         [("dev", "healthy"), ("test", "healthy"), ("prod", "healthy")])
        self.assertIn("prod " + GOOD, (self.tmp / "deployed.txt").read_text())
        self.assertFalse((self.tmp / ".promote.lock").exists())

    def test_different_digest_cannot_skip_to_prod(self):
        self.apply(GOOD, "dev")
        self.apply(GOOD, "test", "--approved-by", "r1")
        rc, _ = self.apply(GOOD2, "prod", "--approved-by", "r1", "--approved-by", "r2")
        self.assertEqual(rc, 1)

    def test_lock_held_refuses(self):
        (self.tmp / ".promote.lock").write_text("{}", encoding="utf-8")
        rc, out = self.apply(GOOD, "dev")
        self.assertEqual(rc, 1)
        self.assertIn("lock held", out)
        self.assertEqual(self.ledger(), [])

    def test_failed_smoke_rolls_back(self):
        self.apply(GOOD, "dev", "--version", "1.0.0")
        rc, out = self.apply(BAD, "dev", "--version", "1.1.0")
        self.assertEqual(rc, 1)
        rows = self.ledger()
        self.assertEqual([(r["digest"], r["action"], r["result"]) for r in rows],
                         [(GOOD, "deploy", "healthy"), (BAD, "deploy", "smoke_failed"), (GOOD, "rollback", "healthy")])
        self.assertEqual(rows[-1]["version"], "1.0.0")
        rc, out = run("status", "--config", self.path, "--json")
        st = {r["env"]: r for r in json.loads(out)}
        self.assertEqual(st["dev"]["current_digest"], GOOD)

    def test_failed_smoke_with_nothing_to_return_to(self):
        rc, out = self.apply(BAD, "dev")
        self.assertEqual(rc, 1)
        self.assertIn("ROLLBACK IMPOSSIBLE", out)
        self.assertEqual(self.ledger()[-1]["result"], "rollback_failed")

    def test_deploy_failure_recorded(self):
        self.cfg["deploy"] = [sys.executable, "-c", "import sys;sys.exit(3)"]
        self.write_cfg()
        rc, out = self.apply(GOOD, "dev")
        self.assertEqual(rc, 1)
        self.assertEqual(self.ledger()[-1]["result"], "deploy_failed")

    def test_missing_command_is_not_a_crash(self):
        self.cfg["deploy"] = ["definitely-not-a-real-binary-xyz"]
        self.write_cfg()
        rc, out = self.apply(GOOD, "dev")
        self.assertEqual(rc, 1)
        self.assertIn("command not found", self.ledger()[-1]["detail"])

    # -- rollback / status
    def test_manual_rollback(self):
        self.apply(GOOD, "dev")
        self.apply(GOOD2, "dev")
        rc, out = run("rollback", "--config", self.path, "--env", "dev")
        self.assertEqual(rc, 0)
        self.assertIn("preview only", out)
        rc, out = run("rollback", "--config", self.path, "--env", "dev", "--apply", "--who", "op")
        self.assertEqual(rc, 0, out)
        last = self.ledger()[-1]
        self.assertEqual((last["digest"], last["action"], last["who"]), (GOOD, "rollback", "op"))

    def test_old_change_window_config_only_blocks_hooked_apply(self):
        self.assertEqual(self.apply(GOOD, "dev")[0], 0)
        self.assertEqual(self.apply(GOOD2, "dev")[0], 0)
        self.cfg["hooks"] = {"change_window_args": []}          # old config: required by default, no --config
        self.write_cfg()
        rc, out = run("rollback", "--config", self.path, "--env", "dev")
        self.assertEqual(rc, 0, out)
        self.assertEqual(run("status", "--config", self.path)[0], 0)
        self.assertEqual(run("plan", "--config", self.path, "--artifact", GOOD, "--to", "dev")[0], 0)
        self.assertEqual(run("apply", "--config", self.path, "--artifact", GOOD, "--to", "dev")[0], 0)  # preview
        self.assertEqual(self.apply(GOOD, "dev")[0], 0)                                                # --no-hooks
        rc, out = run("apply", "--config", self.path, "--artifact", GOOD, "--to", "dev", "--apply")
        self.assertEqual(rc, 2, out)
        self.assertIn("--config", out)

    def test_rollback_to_never_healthy_refused(self):
        self.apply(GOOD, "dev")
        rc, _ = run("rollback", "--config", self.path, "--env", "dev", "--to", GOOD2, "--apply")
        self.assertEqual(rc, 1)

    def test_status_markdown(self):
        self.apply(GOOD, "dev")
        rc, out = run("status", "--config", self.path)
        self.assertEqual(rc, 0)
        self.assertIn("| dev | aaaaaaaaaaaa | healthy", out)
        self.assertIn("| prod | - |", out)


class ApprovalTimeTest(unittest.TestCase):
    def test_offsets_are_normalised_to_utc_z(self):
        self.assertEqual(dp.parse_approval("alice@2026-01-15T08:00:00-05:00"), ("alice", "2026-01-15T13:00:00Z"))
        self.assertEqual(dp.parse_approval("alice@2026-01-15T08:00:00+05:30"), ("alice", "2026-01-15T02:30:00Z"))
        self.assertEqual(dp.parse_approval("alice@2026-01-15T08:00:00.750Z"), ("alice", "2026-01-15T08:00:00Z"))
        self.assertEqual(dp.parse_approval("bob"), ("bob", None))


class HookTest(unittest.TestCase):
    """Copy the script into a temp layout so sibling presence is controlled."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        mod = self.root / "deploy-promote"
        mod.mkdir()
        shutil.copy(MODULE / "deploy_promote.py", mod / "deploy_promote.py")
        shutil.copy(MODULE / "_kitpath.py", mod / "_kitpath.py")
        self.modules = {"deploy-promote": {"path": "deploy-promote", "exports": {}}}
        self.write_registry()
        self.script = mod / "deploy_promote.py"
        cfg = self.base = {"envs": [{"name": "dev"}], "deploy": [sys.executable, "-c", "pass"],
               "smoke": [sys.executable, "-c", "pass"], "tenant": "tenant-a"}
        self.cfg = mod / "promote.json"
        self.write_hooks({"change_window": "optional"})

    def write_registry(self):
        (self.root / "registry.json").write_text(json.dumps({"version": 1, "modules": self.modules}),
                                                 encoding="utf-8")

    def write_hooks(self, hooks):
        cfg = dict(self.base, hooks=hooks)
        self.cfg.write_text(json.dumps(cfg), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_script(self, *extra):
        import subprocess
        p = subprocess.run([sys.executable, str(self.script), "apply", "--config", str(self.cfg),
                            "--artifact", GOOD, "--to", "dev", "--who", "deployer", *extra, "--apply"],
                           capture_output=True, text=True)
        return p.returncode, p.stdout + p.stderr

    def sibling(self, name, script, body):
        d = self.root / name
        d.mkdir()
        (d / script).write_text(body, encoding="utf-8")
        self.modules[name] = {"path": name, "exports": {}}
        self.write_registry()

    def stub_evidence(self):
        """A deploy-evidence stand-in that records, so tests about other hooks reach exit 0."""
        self.sibling("deploy-evidence", "deploy_evidence.py",
                     "import sys\na=sys.argv\n"
                     "open(a[a.index('--ledger')+1],'w').write(open(a[a.index('--from-json')+1]).read())\n")

    def test_missing_siblings_skip_with_note(self):
        rc, out = self.run_script()
        self.assertEqual(rc, 3, out)   # no record was written, so sign-off evidence is incomplete
        self.assertIn("change-window module not found", out)
        self.assertIn("deploy-evidence module not found", out)
        self.assertIn("evidence: incomplete", out)

    def test_closed_change_window_refuses(self):
        self.sibling("change-window", "change_window.py", "import sys; print('closed'); sys.exit(1)")
        rc, out = self.run_script()
        self.assertEqual(rc, 1)
        self.assertIn("change-window is closed", out)
        self.assertFalse((self.root / "deploy-promote" / "ledger.jsonl").exists())

    def test_missing_change_window_refuses_when_required(self):
        self.write_hooks({"change_window": "required", "change_window_args": ["--config", "cw.json"]})
        rc, out = self.run_script()
        self.assertEqual(rc, 1, out)
        self.assertIn("REFUSED: change-window check could not decide (", out)
        self.assertFalse((self.root / "deploy-promote" / "ledger.jsonl").exists())

    def test_undecided_exit_refuses_when_required(self):
        self.write_hooks({"change_window": "required", "change_window_args": ["--config", "cw.json"]})
        self.sibling("change-window", "change_window.py", "import sys; sys.exit(2)")
        rc, out = self.run_script()
        self.assertEqual(rc, 1, out)
        self.assertIn("REFUSED: change-window check could not decide (", out)
        self.assertFalse((self.root / "deploy-promote" / "ledger.jsonl").exists())

    def test_change_window_paths_resolve_beside_promote_config(self):
        self.stub_evidence()
        seen_file = self.root / "seen.json"
        body = ("import json,os,sys\n"
                "a=sys.argv\n"
                "open(%r,'w').write(json.dumps({'config': a[a.index('--config')+1],"
                " 'log': a[a.index('--overrides-log')+1]}))\n" % str(seen_file))
        self.sibling("change-window", "change_window.py", body)
        (self.root / "deploy-promote" / "cw.json").write_text("{}")
        self.write_hooks({"change_window": "required",
                          "change_window_args": ["--config", "cw.json", "--overrides-log", "logs/o.jsonl",
                                                 "--tz-fallback"]})
        rc, out = self.run_script()
        self.assertEqual(rc, 0, out)
        seen = json.loads(seen_file.read_text())
        base = (self.root / "deploy-promote").resolve()
        self.assertEqual(Path(seen["config"]), base / "cw.json")
        self.assertEqual(Path(seen["log"]), base / "logs" / "o.jsonl")

    def test_example_change_window_config_exists(self):
        ex = json.loads((MODULE / "promote.example.json").read_text())
        args = ex["hooks"]["change_window_args"]
        self.assertTrue((MODULE / args[args.index("--config") + 1]).is_file(), args)

    def test_optional_change_window_missing_proceeds_with_note(self):
        self.stub_evidence()
        rc, out = self.run_script()
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("note: change-window"), 1)

    def test_optional_undecided_exit_proceeds_with_note(self):
        self.stub_evidence()
        self.sibling("change-window", "change_window.py", "import sys; sys.exit(2)")
        rc, out = self.run_script()
        self.assertEqual(rc, 0, out)
        self.assertIn("not a decision", out)

    def test_open_window_still_deploys(self):
        self.stub_evidence()
        self.write_hooks({"change_window": "required", "change_window_args": ["--config", "cw.json"]})
        self.sibling("change-window", "change_window.py", "import sys; sys.exit(0)")
        rc, out = self.run_script()
        self.assertEqual(rc, 0, out)
        self.assertIn("change-window: open", out)

    def test_required_without_config_arg_is_config_error(self):
        for hooks in ({}, {"change_window": "required"}, {"change_window": "required", "change_window_args": ["--x"]}):
            self.write_hooks(hooks)
            rc, out = self.run_script()
            self.assertEqual(rc, 2, (hooks, out))

    def test_bad_change_window_value_is_config_error(self):
        self.write_hooks({"change_window": "sometimes"})
        self.assertEqual(self.run_script()[0], 2)

    def test_approval_time_recorded_only_when_given(self):
        body = ("import sys\n"
                "a=sys.argv; src=a[a.index('--from-json')+1]; dst=a[a.index('--ledger')+1]\n"
                "open(dst,'w').write(open(src).read())\n")
        self.sibling("deploy-evidence", "deploy_evidence.py", body)
        rc, out = self.run_script("--approved-by", "alice@2026-12-19T10:00:00Z", "--approved-by", "bob")
        self.assertEqual(rc, 0, out)
        rec = json.loads((self.root / "deploy-promote" / "evidence.jsonl").read_text())
        alice, bob = rec["approvers"]
        self.assertEqual((alice["name"], alice["approved_at"]), ("alice", "2026-12-19T10:00:00Z"))
        self.assertEqual(bob["name"], "bob")
        self.assertNotIn("approved_at", bob)
        self.assertTrue(alice["checked_at"] and bob["checked_at"])

    def test_failed_evidence_hook_exits_3(self):
        self.sibling("deploy-evidence", "deploy_evidence.py", "import sys; print('disk full'); sys.exit(1)")
        rc, out = self.run_script()
        self.assertEqual(rc, 3, out)
        self.assertIn("evidence: incomplete", out)
        self.assertIn("release: healthy", out)
        self.assertEqual(json.loads((self.root / "deploy-promote" / "ledger.jsonl").read_text().splitlines()[0])["result"],
                         "healthy")

    def test_recorded_evidence_exits_0_and_no_hooks_is_skipped(self):
        body = ("import sys\n"
                "a=sys.argv; src=a[a.index('--from-json')+1]; dst=a[a.index('--ledger')+1]\n"
                "open(dst,'w').write(open(src).read())\n")
        self.sibling("deploy-evidence", "deploy_evidence.py", body)
        rc, out = self.run_script()
        self.assertEqual(rc, 0, out)
        self.assertIn("release: healthy; evidence: recorded", out)
        rc, out = self.run_script("--no-hooks")
        self.assertEqual(rc, 0, out)
        self.assertIn("evidence: skipped (--no-hooks)", out)

    def test_bad_approval_time_is_config_error(self):
        rc, out = self.run_script("--approved-by", "alice@2026-13-45T99:00:00Z")
        self.assertEqual(rc, 2, out)

    def test_evidence_record_receives_fields(self):
        body = ("import json,sys\n"
                "a=sys.argv; src=a[a.index('--from-json')+1]; dst=a[a.index('--ledger')+1]\n"
                "open(dst,'w').write(open(src).read())\n")
        self.sibling("deploy-evidence", "deploy_evidence.py", body)
        rc, out = self.run_script()
        self.assertEqual(rc, 0, out)
        rec = json.loads((self.root / "deploy-promote" / "evidence.jsonl").read_text())
        self.assertEqual(rec["artifacts"][0]["sha256"], GOOD)
        self.assertEqual((rec["env"], rec["tenant"], rec["who"]), ("dev", "tenant-a", "deployer"))
        for key in ("trigger", "committer", "approvers", "commit", "plan_sha256", "deployed_at", "change_ref"):
            self.assertIn(key, rec)


class FixRound1Test(unittest.TestCase):
    """Regression tests from the verifier's proofs F1-F3."""

    def setUp(self):
        self._saved = {k: getattr(dp, k) for k in ("read_ledger", "acquire_lock", "release_lock", "append_ledger",
                                                   "deploy_and_smoke", "hook_change_window", "sibling", "tempfile")}
        dp.read_ledger = mock.Mock(return_value=[])
        dp.acquire_lock, dp.release_lock, dp.append_ledger = mock.Mock(), mock.Mock(), mock.Mock()
        dp.deploy_and_smoke = mock.Mock(return_value=("healthy", "ok"))

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(dp, k, v)

    def test_f1_whitespace_committer_is_still_the_committer(self):
        cfg = dp.load_config(str(MODULE / "promote.example.json"))
        cfg["envs"] = [{"name": "prod", "approvals_required": 1}]
        args = dp.build_parser().parse_args([
            "apply", "--config", "unused", "--artifact", "a" * 64, "--to", "prod", "--who", "ops",
            "--committer", "dev-1 ", "--approved-by", "dev-1 ", "--apply", "--no-hooks"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = dp.cmd_apply(cfg, args)
        self.assertEqual((rc, dp.deploy_and_smoke.call_count, dp.append_ledger.call_count), (1, 0, 0))

    @unittest.expectedFailure
    def test_f1_whitespace_deployer_is_still_the_deployer(self):
        """Open, the same at 15a6e0f: approver names are stripped but --who is not, so `--who "ops "` lets
        `ops` approve. Not fixed by the audit round (no fixes for defects the same at base)."""
        gates = dp.evaluate({"envs": [{"name": "prod", "approvals_required": 1}], "_ledger": Path("none.jsonl")},
                            GOOD, "prod", ["ops"], "ops ", "")
        self.assertFalse(dict((g, ok) for g, ok, _ in gates)["approvals"])

    def test_f2_exit_0_without_a_record_is_incomplete(self):
        stub_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, stub_dir, True)
        stub = stub_dir / "deploy_evidence.py"
        stub.write_text("import sys\nsys.exit(0)   # claims success, writes no record\n", encoding="utf-8")
        dp.sibling = mock.Mock(return_value=stub)
        ledger = stub_dir / "missing.jsonl"
        with contextlib.redirect_stdout(io.StringIO()):
            ok = dp.hook_evidence({"_evidence": ledger}, {"who": "ops"})
        self.assertIs(ok, False)
        self.assertFalse(ledger.exists())

    def test_f3_oserror_in_evidence_step_is_incomplete_not_a_crash(self):
        import errno
        dp.hook_change_window = mock.Mock(return_value=True)
        stub_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, stub_dir, True)
        stub = stub_dir / "deploy_evidence.py"
        stub.write_text("pass\n", encoding="utf-8")
        dp.sibling = mock.Mock(return_value=stub)
        dp.tempfile = mock.Mock()
        dp.tempfile.mkstemp.side_effect = OSError(errno.ENOSPC, "No space left on device")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = dp.main(["apply", "--config", str(MODULE / "promote.example.json"), "--artifact", "a" * 64,
                          "--to", "dev", "--who", "ops", "--apply"])
        self.assertEqual(rc, 3, buf.getvalue())
        self.assertIn("release: healthy; evidence: incomplete", buf.getvalue())
        dp.release_lock.assert_called()


class FixRound3Test(unittest.TestCase):
    """Regression tests from the verifier's proofs for 4a9abc2."""

    def setUp(self):
        self._saved = {k: getattr(dp, k) for k in ("read_ledger", "acquire_lock", "release_lock", "append_ledger",
                                                   "deploy_and_smoke", "hook_change_window", "hook_evidence", "now",
                                                   "run_argv")}
        dp.read_ledger = mock.Mock(return_value=[])
        dp.acquire_lock, dp.release_lock, dp.append_ledger = mock.Mock(), mock.Mock(), mock.Mock()
        dp.deploy_and_smoke = mock.Mock(return_value=("healthy", "ok"))
        dp.hook_change_window = mock.Mock(return_value=True)
        self.cfg = dp.load_config(str(MODULE / "promote.example.json"))

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(dp, k, v)

    def test_f1_compact_iso_time_does_not_hide_the_committer(self):
        """An extended time splits off, so the committer is excluded. A compact time is not a time, as at
        15a6e0f: `dev-1@20261219T100000Z` is that whole name, a different asserted name from `dev-1`."""
        self.cfg["envs"] = [{"name": "prod", "approvals_required": 1}]
        for ts, expected in (("2026-12-19T10:00:00Z", (1, 0, 0)), ("20261219T100000Z", (0, 1, 1))):
            dp.deploy_and_smoke.reset_mock()
            dp.append_ledger.reset_mock()
            args = dp.build_parser().parse_args([
                "apply", "--config", "unused", "--artifact", "a" * 64, "--to", "prod", "--who", "ops",
                "--committer", "dev-1", "--approved-by", "dev-1@" + ts, "--apply", "--no-hooks"])
            with contextlib.redirect_stdout(io.StringIO()):
                rc = dp.cmd_apply(self.cfg, args)
            self.assertEqual((rc, dp.deploy_and_smoke.call_count, dp.append_ledger.call_count), expected, ts)

    def test_f1_parse_approval_forms(self):
        self.assertEqual(dp.parse_approval("alice@2026-12-19T10:00:00+05:30"), ("alice", "2026-12-19T04:30:00Z"))
        for bad in ("alice@2026-12-19T10:00:00", "@2026-12-19T10:00:00Z", "dev-1@2026-13-45T99:00:00Z"):
            with self.assertRaises(dp.ConfigError, msg=bad):
                dp.parse_approval(bad)
        # as at 15a6e0f, a suffix that does not start YYYY-MM-DDT stays in the name
        for name in ("alice@20261219T100000Z", "alice@20261219T100000", "dev-1@20261345T99", "dev-1@2026-13-45",
                     "dev-1@", "dev-1@20261228T120000Z@20261228T130000Z",
                     "dev-1@2026-12-28T12:00:00Z@20261228T130000Z"):
            self.assertEqual(dp.parse_approval(name), (name, None))

    def test_round4_digit_leading_domains_are_names(self):
        self.assertEqual(dp.parse_approval("bob@1password.com"), ("bob@1password.com", None))
        self.assertEqual(dp.parse_approval("x@3m.com"), ("x@3m.com", None))

    def _approvals_gate(self, approvers, who="ops", committer="", need=1):
        gates = dp.evaluate({"envs": [{"name": "prod", "approvals_required": need}], "_ledger": Path("none.jsonl")},
                            GOOD, "prod", approvers, who, "", committer)
        return dict((g, (ok, d)) for g, ok, d in gates)["approvals"]

    def test_round4_other_spellings_of_the_committer_are_other_approvers(self):
        """Names are compared exactly, as at 15a6e0f: another spelling is another asserted name."""
        ok, detail = self._approvals_gate(["dev-1"], committer="dev-1")
        self.assertFalse(ok, detail)
        self.assertIn("committer dev-1 not counted", detail)
        for spelling in ("Dev-1", "dev\u20111", "dev-1\u200b", "\ufeffdev-1", "dev\u20131", "DEV-1", "\uff24ev-1"):
            self.assertTrue(self._approvals_gate([spelling], committer="dev-1")[0], spelling)
        self.assertTrue(self._approvals_gate(["Ops\u200b"], who="ops")[0])

    def test_round5_lookalike_time_suffix_is_still_a_time(self):
        """As at 15a6e0f: a suffix that starts YYYY-MM-DDT (any Unicode digits) and does not parse is exit 2."""
        for item in ("dev-1@\uff12\uff10\uff12\uff16-12-28T12:00:00Z", "dev-1@2026-12-28T12:00:00Z\u200b"):
            with self.assertRaises(dp.ConfigError, msg=item):
                dp.parse_approval(item)
        # the last suffix is a time, so it splits and the rest is the name
        self.assertEqual(dp.parse_approval("dev-1@\uff12\uff10\uff12\uff16-12-28T12:00:00Z@2026-12-28T13:00:00Z"),
                         ("dev-1@\uff12\uff10\uff12\uff16-12-28T12:00:00Z", "2026-12-28T13:00:00Z"))

    def test_round5_minus_sign_and_control_characters(self):
        """Exact comparison, as at 15a6e0f: these spellings are names other than the committer's."""
        for spelling in ("dev\u22121", "dev\xad-1"):
            self.assertTrue(self._approvals_gate([spelling], committer="dev-1")[0], spelling)
        self.assertTrue(self._approvals_gate(["dev\x001"], committer="dev1")[0])

    def test_round4_spellings_of_one_approver_count_separately(self):
        """Distinct names are counted as given (stripped), as at 15a6e0f."""
        ok, detail = self._approvals_gate(["Alice", "alice\u200b", "ALICE"], need=3)
        self.assertTrue(ok, detail)
        self.assertFalse(self._approvals_gate(["alice", " alice "], need=2)[0])
        self.assertTrue(self._approvals_gate(["Alice", "bob"], need=2)[0])

    def test_f1_email_names(self):
        self.assertEqual(dp.parse_approval("alice@corp.example"), ("alice@corp.example", None))
        self.assertEqual(dp.parse_approval(" alice@corp.example "), ("alice@corp.example", None))
        self.assertEqual(dp.parse_approval("alice@corp.example@20261228T120000Z"),
                         ("alice@corp.example@20261228T120000Z", None))
        self.assertEqual(dp.parse_approval("alice@corp.example@2026-12-28T12:00:00Z"),
                         ("alice@corp.example", "2026-12-28T12:00:00Z"))

    def test_f1_email_approver_counts_unless_they_are_the_committer(self):
        self.cfg["envs"] = [{"name": "prod", "approvals_required": 1}]

        def run_apply(committer, approver):
            dp.deploy_and_smoke.reset_mock()
            args = dp.build_parser().parse_args([
                "apply", "--config", "unused", "--artifact", "a" * 64, "--to", "prod", "--who", "ops",
                "--committer", committer, "--approved-by", approver, "--apply", "--no-hooks"])
            with contextlib.redirect_stdout(io.StringIO()):
                return dp.cmd_apply(self.cfg, args), dp.deploy_and_smoke.call_count

        self.assertEqual(run_apply("dev-1", "alice@corp.example"), (0, 1))
        self.assertEqual(run_apply("alice@corp.example", "alice@corp.example"), (1, 0))
        self.assertEqual(run_apply("alice@corp.example", "alice@corp.example@2026-12-28T12:00:00Z"), (1, 0))

    def _hook(self, writer):
        """Run hook_evidence with a script that appends `writer(record_json_text)` to the ledger."""
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        script = d / "deploy_evidence.py"
        script.write_text("import sys\na=sys.argv\nsrc=open(a[a.index('--from-json')+1]).read()\n"
                          "open(a[a.index('--ledger')+1],'a').write(%s)\n" % writer, encoding="utf-8")
        record = {"who": "ops", "env": "dev", "commit": "", "result": "healthy", "change_ref": "",
                  "deployed_at": "2026-12-19T10:00:00Z", "artifacts": [{"name": "", "sha256": "a" * 64}]}
        saved = dp.sibling
        dp.sibling = mock.Mock(return_value=script)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                return dp.hook_evidence({"_evidence": d / "evidence.jsonl"}, record)
        finally:
            dp.sibling = saved

    def test_f2_only_this_deploys_record_counts(self):
        self.assertIs(self._hook("'\\n'"), False)                                    # blank line
        self.assertIs(self._hook("'{\"env\": \"other\"}\\n'"), False)             # unrelated JSON
        self.assertIs(self._hook("'not json\\n'"), False)
        self.assertIs(self._hook("src.replace('\"dev\"', '\"prod\"') + '\\n'"), False)  # another env
        self.assertIs(self._hook("src + '\\n'"), True)

    def test_f3_ledger_records_the_evidence_outcome(self):
        """The outcome is printed and in the exit code; the deploy ledger gets only the deploy row, as at
        15a6e0f (an extra row could be cut short and leave the ledger unreadable: audit db1d321 F1)."""
        dp.now = lambda: "2026-12-19T10:00:00Z"

        def outcome(hook_result, *extra):
            dp.hook_evidence = mock.Mock(return_value=hook_result)
            dp.append_ledger.reset_mock()
            args = dp.build_parser().parse_args([
                "apply", "--config", "unused", "--artifact", "a" * 64, "--to", "dev", "--who", "ops",
                "--apply", *extra])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = dp.cmd_apply(self.cfg, args)
            return rc, buf.getvalue(), [c.args[1]["action"] for c in dp.append_ledger.call_args_list]

        for hook_result, extra, rc, line in ((False, (), 3, "incomplete"), (False, ("--no-hooks",), 0,
                                              "skipped (--no-hooks)"), (True, (), 0, "recorded")):
            got = outcome(hook_result, *extra)
            self.assertEqual(got[0], rc, got[1])
            self.assertIn("release: healthy; evidence: %s" % line, got[1])
            self.assertEqual(got[2], ["deploy"])


class CoverageTest(unittest.TestCase):
    """Gaps found in verification that are pinned rulings, documented limits or open: one test each.
    expectedFailure tests state what a user would want; they flip to unexpected success when fixed."""

    def gate(self, approvers, who="ops", committer="", need=1):
        gates = dp.evaluate({"envs": [{"name": "prod", "approvals_required": need}], "_ledger": Path("none.jsonl")},
                            GOOD, "prod", approvers, who, "", committer)
        return dict((g, (ok, d)) for g, ok, d in gates)["approvals"]

    # -- names are compared exactly (stripped), as at 15a6e0f
    def assert_distinct(self, a, b):
        self.assertTrue(self.gate([a], committer=b)[0], (a, b))
        self.assertTrue(self.gate([a, b], need=2)[0], (a, b))

    def test_pin_trailing_dot_is_a_different_identity(self):
        """Ruling: the key is not a fuzzy matcher; 'dev-1.' may be another account."""
        self.assert_distinct("dev-1.", "dev-1")

    def test_pin_underscore_is_not_a_hyphen(self):
        """Ruling: only dash-like characters (Pd and U+2212) are unified; '_' is a different character."""
        self.assert_distinct("dev_1", "dev-1")

    def test_pin_doubled_hyphen_is_a_different_identity(self):
        """Ruling: hyphens are mapped one for one, never collapsed."""
        self.assert_distinct("dev--1", "dev-1")

    def test_pin_cyrillic_homoglyph_is_a_different_identity(self):
        """Ruling: NFKC does not fold scripts; a Cyrillic 'e' is another character. Confusable detection
        needs an identity source the tool does not have (see the caller-asserted limit)."""
        self.assert_distinct("d\u0435v-1", "dev-1")

    # -- names are compared exactly, as at 15a6e0f: no spelling is merged
    def test_pin_sharp_s_is_distinct_from_ss(self):
        self.assert_distinct("stra\u00dfe", "strasse")

    def test_pin_kelvin_sign_is_distinct_from_k(self):
        self.assert_distinct("\u212aim", "kim")

    def test_pin_final_sigma_is_distinct_from_sigma(self):
        self.assert_distinct("\u03c3\u03b1\u03c2", "\u03c3\u03b1\u03c3")

    def test_pin_zero_width_joiner_makes_a_distinct_name(self):
        self.assert_distinct("dev\u200d-1", "dev-1")

    # -- the "@" suffix
    def test_pin_email_domain_made_of_time_characters_is_a_name(self):
        """As at 15a6e0f, 'bob@z.t' is a name: only a suffix that starts YYYY-MM-DDT is read as a time."""
        self.assertEqual(dp.parse_approval("bob@z.t"), ("bob@z.t", None))

    # -- the evidence record
    def _record(self, approvals, who="ops", committer=""):
        args = dp.build_parser().parse_args(["apply", "--config", "unused", "--artifact", GOOD, "--to", "prod",
                                             "--who", who, "--committer", committer])
        return dp.evidence_record({}, args, GOOD, approvals, "healthy", "2026-12-28T12:00:00Z")

    def test_pin_evidence_record_carries_approver_names_as_given(self):
        """Ruling: the record states what was asserted, including a spelling of the committer and duplicate
        spellings, when another approver satisfied the gate; deploy-evidence sod and segregation-check
        are the second layer that judges the record."""
        rec = self._record([("alice", None), ("Dev-1", None), ("dev-1", None)], committer="dev-1")
        self.assertEqual([a["name"] for a in rec["approvers"]], ["alice", "Dev-1", "dev-1"])
        self.assertEqual(rec["committer"], "dev-1")

    @unittest.expectedFailure
    def test_gap_evidence_record_who_and_committer_are_stripped(self):
        """Open: the ruling says the ledger and evidence keep the name 'as given (stripped)', but who and
        committer are written unstripped (approver names are stripped); deferred as minor in review."""
        rec = self._record([], who=" ops ", committer=" dev-1 ")
        self.assertEqual((rec["who"], rec["committer"]), ("ops", "dev-1"))

    def _script_that_appends(self, body):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        script = d / "deploy_evidence.py"
        script.write_text(body, encoding="utf-8")
        return d, script

    @unittest.expectedFailure
    def test_gap_another_promotes_identical_record_is_not_ours(self):
        """Open: a concurrent second promote of the same digest, env and deployer in the same second writes a
        record identical in every matched field, so it satisfies the match even if our own hook wrote
        nothing. Telling them apart needs a unique run id in the record, which deploy-evidence has no field for."""
        record = {"who": "ops", "env": "prod", "commit": "", "result": "healthy", "change_ref": "",
                  "deployed_at": "2026-12-28T12:00:00Z", "artifacts": [{"name": "", "sha256": GOOD}]}
        d, script = self._script_that_appends(
            "import sys\na=sys.argv\nopen(a[a.index('--ledger')+1],'a').write(%r)\n" % (json.dumps(record) + "\n"))
        # our hook "succeeds" but the line it appended is the other promote's, so this deploy has no record
        saved = dp.sibling
        dp.sibling = mock.Mock(return_value=script)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ok = dp.hook_evidence({"_evidence": d / "evidence.jsonl"}, dict(record, trigger="manual"))
        finally:
            dp.sibling = saved
        self.assertFalse(ok)

    @unittest.expectedFailure
    def test_gap_both_ledgers_configured_to_one_file_is_refused(self):
        """Open: `ledger` and `evidence_ledger` pointing at one file interleave deploy rows into the
        hash-chained evidence ledger and break `deploy-evidence verify`; config loading does not refuse it."""
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        cfg = {"envs": [{"name": "dev"}], "deploy": [sys.executable, "-c", "pass"],
               "smoke": [sys.executable, "-c", "pass"], "ledger": "both.jsonl", "evidence_ledger": "both.jsonl"}
        (d / "promote.json").write_text(json.dumps(cfg), encoding="utf-8")
        with self.assertRaises(dp.ConfigError):
            dp.load_config(str(d / "promote.json"))

    # -- the documented limit
    def test_pin_two_asserted_names_for_one_person_count_twice(self):
        """Documented limit: names are what the caller asserts. 'alice' and 'a.smith' may be one person and
        count as two; the gate does not verify who the caller is, and the usage text says so."""
        self.assertTrue(self.gate(["alice", "a.smith"], need=2)[0])
        self.assertIn("does not verify who the caller is", " ".join(dp.__doc__.split()))

    def test_usage_docstring_states_exit_3_for_missing_evidence_module(self):
        doc = " ".join(dp.__doc__.split())
        self.assertIn("evidence: incomplete", doc)
        self.assertIn("3 deployed healthy but the evidence record is incomplete", doc)
        self.assertNotIn("else skipped with a note", doc)

    def test_readme_ledger_schema_lists_the_evidence_row(self):
        """The deploy ledger has no evidence row (removed in the audit round); the README must not list one."""
        with open(str(MODULE / "README.md"), encoding="utf-8") as fh:
            text = " ".join(fh.read().split())
        self.assertNotIn("action: evidence", text)
        self.assertIn("3 deployed healthy but the evidence record is incomplete", text)

    def test_gate_notes_name_the_deployer_and_the_committer(self):
        self.assertIn("deployer ops not counted", self.gate(["ops"], who="ops", need=0)[1])
        self.assertNotIn("not counted", self.gate(["Ops"], who="ops", need=0)[1])
        self.assertIn("committer dev-1 not counted", self.gate(["dev-1"], committer="dev-1", need=0)[1])
        both = self.gate(["ops"], who="ops", committer="ops", need=0)[1]
        self.assertIn("deployer ops not counted", both)
        self.assertNotIn("committer", both)   # one person in both roles is named once


    @unittest.expectedFailure
    def test_gate_note_names_both_a_deployer_and_a_committer_given_with_spaces(self):
        """Third pass at a01e308, Task 11 F3, FIX_REGRESSION (held at d844713). Wanted: with approvers
        "ops " and "dev-1 " (trailing spaces), deployer ops and committer dev-1, the gate refuses and its note
        names both excluded names, as it does when each is given alone. Now: only the committer is named, and
        the deployer's exclusion is not in the note."""
        ok, detail = self.gate(["ops ", "dev-1 "], who="ops", committer="dev-1")
        self.assertFalse(ok, detail)
        self.assertIn("ops", detail)
        self.assertIn("dev-1", detail)


class SuffixSpellingTest(unittest.TestCase):
    """The "@" suffix against committer dev-1, spelling by spelling. `refused` means the apply ends with
    exit 1 (the committer is excluded) or exit 2 (the argument is refused); either way nothing deploys."""

    def setUp(self):
        self._saved = {k: getattr(dp, k) for k in ("read_ledger", "acquire_lock", "release_lock", "append_ledger",
                                                   "deploy_and_smoke")}
        dp.read_ledger = mock.Mock(return_value=[])
        dp.acquire_lock, dp.release_lock, dp.append_ledger = mock.Mock(), mock.Mock(), mock.Mock()
        dp.deploy_and_smoke = mock.Mock(return_value=("healthy", "ok"))
        self.cfg = {"envs": [{"name": "prod", "approvals_required": 1}], "_ledger": Path("none.jsonl"),
                    "deploy": ["x"], "smoke": ["x"], "_lock": Path("l"), "_base": Path("."), "_timeout": 5,
                    "_evidence": Path("e")}

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(dp, k, v)

    def refused(self, approver):
        dp.deploy_and_smoke.reset_mock()
        dp.append_ledger.reset_mock()
        args = dp.build_parser().parse_args([
            "apply", "--config", "unused", "--artifact", "a" * 64, "--to", "prod", "--who", "ops",
            "--committer", "dev-1", "--approved-by", approver, "--apply", "--no-hooks"])
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                rc = dp.cmd_apply(self.cfg, args)
        except dp.ConfigError:
            rc = 2
        return rc in (1, 2) and dp.deploy_and_smoke.call_count == 0 and dp.append_ledger.call_count == 0

    # -- parked at the round cap: the committer still counts as an approver (found in re-review of 7ad7b18)
    def test_gap_arabic_indic_digits_in_the_time(self):
        """Closed by refusing any suffix that starts YYYY-MM-DDT (was open): NFKC does not map Arabic-Indic digits to
        ASCII, so the suffix is neither a time nor only time characters and stays in the name; the committer
        approves. A fix would normalise the whole argument before splitting (NFKC, Unicode decimal digits to
        ASCII, Cc and Cf removed), or refuse any name with a time-shaped tail after an "@"."""
        self.assertTrue(self.refused("dev-1@\u0662\u0660\u0662\u0666-12-28T12:00:00Z"))

    @unittest.expectedFailure
    def test_gap_fullwidth_or_small_commercial_at_separator(self):
        """Open, parked at the round cap by a controller ruling: the argument is split at an ASCII "@" before
        normalization, so U+FF20 and U+FE6B as the separator find none and the whole string is the name.
        A fix would normalise the whole argument before splitting (NFKC, Unicode decimal digits to ASCII, Cc
        and Cf removed), or refuse any name with a time-shaped tail after an "@"."""
        for at in ("\uff20", "\ufe6b"):
            self.assertTrue(self.refused("dev-1" + at + "2026-12-28T12:00:00Z"), repr(at))

    def test_gap_control_character_after_the_time(self):
        """Closed by refusing any suffix that starts YYYY-MM-DDT (was open): the suffix normalisation removes Cf only, so
        a control character (Cc) in or after the time leaves a suffix that is not a time. A fix would
        normalise the whole argument before splitting (NFKC, Unicode decimal digits to ASCII, Cc and Cf
        removed), or refuse any name with a time-shaped tail after an "@"."""
        self.assertTrue(self.refused("dev-1@2026-12-28T12:00:00Z\x01"))

    def test_gap_minus_sign_in_the_time_offset(self):
        """Closed by refusing any suffix that starts YYYY-MM-DDT (was open): an offset written with U+2212 is not
        mapped to "-", so the suffix is not a time. A fix would normalise the whole argument before splitting
        (NFKC, Unicode decimal digits to ASCII, Cc and Cf removed), or refuse any name with a time-shaped
        tail after an "@"."""
        self.assertTrue(self.refused("dev-1@2026-12-28T12:00:00\u221205:00"))

    # -- spellings the re-review confirmed are handled: the committer never passes
    def test_pin_non_breaking_space_inside_the_suffix(self):
        """As at 15a6e0f: the suffix starts YYYY-MM-DDT and does not parse, so it is exit 2, never part of the name."""
        self.assertTrue(self.refused("dev-1@2026-12-28T12:00:00\u00a0Z"))
        with self.assertRaises(dp.ConfigError):
            dp.parse_approval("dev-1@2026-12-28T12:00:00\u00a0Z")

    def test_pin_lowercase_t_and_z(self):
        """As at 15a6e0f: a lowercase `t` does not match YYYY-MM-DDT, so the whole argument is a name, a
        different asserted name from the committer's."""
        self.assertEqual(dp.parse_approval("dev-1@2026-12-28t12:00:00z"), ("dev-1@2026-12-28t12:00:00z", None))
        self.assertFalse(self.refused("dev-1@2026-12-28t12:00:00z"))

    def test_pin_week_date(self):
        """As at 15a6e0f: a week date does not match YYYY-MM-DDT, so the whole argument is a name."""
        self.assertEqual(dp.parse_approval("dev-1@2026-W52-1T12:00:00Z"), ("dev-1@2026-W52-1T12:00:00Z", None))
        self.assertFalse(self.refused("dev-1@2026-W52-1T12:00:00Z"))

    def test_pin_trailing_newline_and_tab(self):
        for tail in ("\n", "\t"):
            self.assertEqual(dp.parse_approval("dev-1@2026-12-28T12:00:00Z" + tail),
                             ("dev-1", "2026-12-28T12:00:00Z"))
            self.assertTrue(self.refused("dev-1@2026-12-28T12:00:00Z" + tail))

    @unittest.skipIf(sys.version_info < (3, 11), "3.9 fromisoformat has no comma fraction")
    def test_pin_comma_fraction_of_a_second(self):
        self.assertEqual(dp.parse_approval("dev-1@2026-12-28T12:00:00,5Z"), ("dev-1", "2026-12-28T12:00:00Z"))
        self.assertTrue(self.refused("dev-1@2026-12-28T12:00:00,5Z"))

    @unittest.skipIf(sys.version_info < (3, 11), "3.9 does not tolerate a trailing NUL")
    def test_pin_trailing_nul(self):
        self.assertEqual(dp.parse_approval("dev-1@2026-12-28T12:00:00Z\x00"), ("dev-1", "2026-12-28T12:00:00Z"))
        self.assertTrue(self.refused("dev-1@2026-12-28T12:00:00Z\x00"))

    # -- the same two on the 3.9 floor: found while writing the pins above, open, not fixed in this pass
    @unittest.skipUnless(sys.version_info < (3, 11), "only the 3.9 floor is affected")
    def test_gap_py39_comma_fraction_and_trailing_nul(self):
        """Closed by refusing any suffix that starts YYYY-MM-DDT (was open on 3.9): fromisoformat there accepts
        neither a comma fraction nor a trailing NUL, so those suffixes stay in the name and the committer
        approves. Same fix direction: normalise the whole argument (Cc and Cf removed, comma to dot) before
        splitting."""
        for tail in ("2026-12-28T12:00:00,5Z", "2026-12-28T12:00:00Z\x00"):
            self.assertTrue(self.refused("dev-1@" + tail), tail)


class RecheckT11Test(unittest.TestCase):
    """Findings of the recheck at 1152f21: two regressions undone, one pre-existing gap pinned."""

    def test_f1_zoned_timestamp_with_region_name_is_refused(self):
        """At 15a6e0f an approval suffix that starts YYYY-MM-DDT and does not parse exited 2; the zoned form
        `...-05:00[America/New_York]` must not become part of the name, or the committer counts as approver."""
        for item in ("dev-1@2026-12-28T12:00:00-05:00[America/New_York]", "dev-1@2026-12-28Tgarbage"):
            with self.assertRaises(dp.ConfigError, msg=item):
                dp.parse_approval(item)

    def test_f3_bom_only_identity_cannot_approve_itself(self):
        """At 15a6e0f an approver exactly equal to the deployer did not count; a lone BOM has an empty
        identity key, which must not let it count."""
        gates = dp.evaluate({"envs": [{"name": "prod", "approvals_required": 1}], "_ledger": Path("none.jsonl")},
                            GOOD, "prod", ["\ufeff"], "\ufeff", "", "")
        ok, detail = dict((g, (ok, d)) for g, ok, d in gates)["approvals"]
        self.assertFalse(ok, detail)
        self.assertIn("0 of 1", detail)
        gates = dp.evaluate({"envs": [{"name": "prod", "approvals_required": 1}], "_ledger": Path("none.jsonl")},
                            GOOD, "prod", ["\ufeff"], "ops", "", "\ufeff")
        self.assertFalse(dict((g, ok) for g, ok, d in gates)["approvals"])

    @unittest.expectedFailure
    def test_f2_unterminated_ledger_is_not_certified_as_recorded(self):
        """Pre-existing (deploy-evidence appends after an unterminated last line; promote then reports
        `evidence: recorded` for a ledger the verifier rejects). Wanted: exit 0 with a readable ledger, or
        exit 3 with `evidence: incomplete`."""
        import subprocess
        from _kitpath import resolve
        evidence = resolve("deploy-evidence", start=MODULE) / "deploy_evidence.py"
        golden = evidence.parent / "tests/golden_ledger.jsonl"
        window = resolve("change-window", start=MODULE) / "change-window.example.json"

        def call(script, *args):
            return subprocess.run([sys.executable, "-B", str(script)] + [str(a) for a in args],
                                  capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))

        with tempfile.TemporaryDirectory() as folder:
            d = Path(folder)
            ledger = d / "evidence.jsonl"
            ledger.write_bytes(golden.read_bytes().splitlines()[0])
            self.assertEqual(call(evidence, "verify", "--ledger", ledger).returncode, 0)
            noop = [sys.executable, "-B", "-c", "pass"]
            config = d / "promote.json"
            config.write_text(json.dumps({"envs": [{"name": "dev", "approvals_required": 0}], "deploy": noop,
                                          "smoke": noop, "evidence_ledger": str(ledger),
                                          "hooks": {"change_window_args": ["--config", str(window)]}}),
                              encoding="utf-8")
            result = call(MODULE / "deploy_promote.py", "apply", "--config", config, "--artifact", "b" * 64,
                          "--to", "dev", "--who", "ops", "--apply")
            after = call(evidence, "verify", "--ledger", ledger)
            if result.returncode == 0:
                self.assertEqual(after.returncode, 0, "certified an unreadable ledger")
            else:
                self.assertEqual(result.returncode, 3)
                self.assertIn("evidence: incomplete", result.stdout)


    @unittest.expectedFailure
    def test_a_ledger_rotated_while_the_record_is_written_still_counts_as_recorded(self):
        """Third pass at a01e308, Task 11 F2, REGRESSION against 15a6e0f. Wanted: when the evidence ledger is
        renamed away (rotated) while deploy-evidence waits for its lock, and the record is then written to the
        new file at the same path, promote reports the release as recorded and exits 0. Now: it finds the
        record missing from the file it read before, reports `evidence: incomplete` and exits 3, although the
        new ledger holds the row and verifies."""
        import subprocess
        import time
        from _kitpath import resolve
        lock_folder = str(resolve("holder-lock", start=MODULE))
        sys.path.insert(0, lock_folder)
        self.addCleanup(sys.path.remove, lock_folder)
        from holder_lock.lock import HolderLock
        evidence = resolve("deploy-evidence", start=MODULE) / "deploy_evidence.py"
        golden = evidence.parent / "tests/golden_ledger.jsonl"
        window = resolve("change-window", start=MODULE) / "change-window.example.json"
        with tempfile.TemporaryDirectory() as folder:
            d = Path(folder).resolve()
            ledger = d / "evidence.jsonl"
            shutil.copyfile(str(golden), str(ledger))
            noop = [sys.executable, "-B", "-c", "pass"]
            cfg = d / "promote.json"
            cfg.write_text(json.dumps({"envs": [{"name": "dev"}], "deploy": noop, "smoke": noop,
                                       "hooks": {"change_window_args": ["--config", str(window)]}}),
                           encoding="utf-8")
            env = dict(os.environ, TMPDIR=str(d), TEMP=str(d), TMP=str(d), PYTHONDONTWRITEBYTECODE="1",
                       PROMOTE_TRIGGER="manual")
            with HolderLock(d / "evidence.jsonl.lock"):
                proc = subprocess.Popen([sys.executable, "-B", str(MODULE / "deploy_promote.py"), "apply",
                                         "--config", str(cfg), "--artifact", "b" * 64, "--to", "dev",
                                         "--who", "ops", "--apply"],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
                deadline = time.monotonic() + 8
                while not list(d.glob("promote-evidence-*.json")):
                    self.assertIsNone(proc.poll(), "promote ended before it reached the evidence step")
                    self.assertLess(time.monotonic(), deadline, "promote never reached the evidence step")
                    time.sleep(0.01)
                ledger.rename(d / "archived.jsonl")
            out, err = proc.communicate(timeout=30)
            self.assertEqual(subprocess.run([sys.executable, "-B", str(evidence), "verify", "--ledger", str(ledger)],
                                            env=env).returncode, 0, out + err)
            row = json.loads(ledger.read_text(encoding="utf-8"))
            self.assertEqual(row["artifacts"][0]["sha256"], "b" * 64)
            self.assertEqual(proc.returncode, 0, out + err)


class AuditT11Test(unittest.TestCase):
    """Audit round at d844713: inputs 15a6e0f accepted that the branch had started to refuse or rewrite."""

    def gate(self, approvers, who="ops", committer="", need=1):
        gates = dp.evaluate({"envs": [{"name": "prod", "approvals_required": need}], "_ledger": Path("none.jsonl")},
                            GOOD, "prod", approvers, who, "", committer)
        return dict((g, (ok, d)) for g, ok, d in gates)["approvals"]

    def test_names_compare_exactly_as_at_base(self):
        self.assertEqual(self.gate(["OPS"], who="ops"), (True, "1 of 1 required: OPS"))
        self.assertEqual(self.gate(["Alice", "alice"], need=2), (True, "2 of 2 required: Alice, alice"))
        self.assertFalse(self.gate(["ops"], who="ops")[0])
        self.assertFalse(self.gate(["dev-1"], committer="dev-1")[0])

    def test_suffixes_the_base_kept_in_the_name(self):
        for item in ("reviewer@10.0.0.7", "dev-1@", "bob@z.t", "alice@20261219T100000Z",
                     "dev-1@2026-12-28T12:00:00Z@20261228T130000Z", "dev-1@2026-12-28t12:00:00z",
                     "dev-1@2026-W52-1T12:00:00Z"):
            self.assertEqual(dp.parse_approval(item), (item, None))

    def test_db1d321_f3_ip_qualified_approver_is_a_name(self):
        import subprocess
        r = subprocess.run([sys.executable, "-B", str(MODULE / "deploy_promote.py"), "plan", "--config",
                            str(MODULE / "promote.example.json"), "--artifact", "a" * 64, "--to", "dev",
                            "--who", "ops", "--approved-by", "reviewer@10.0.0.7"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("reviewer@10.0.0.7", r.stdout)
        self.assertIn("ALLOWED", r.stdout)

    @unittest.skipUnless(hasattr(os, "fork"), "needs a POSIX file-size limit")
    def test_db1d321_f1_storage_limit_leaves_a_readable_ledger(self):
        """A healthy deploy whose row fits the remaining space leaves a ledger `status` can read."""
        import datetime
        import resource
        import subprocess
        script = MODULE / "deploy_promote.py"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ledger = root / "ledger.jsonl"
            config = root / "promote.json"
            noop = [sys.executable, "-B", "-c", "pass"]
            config.write_text(json.dumps({"envs": [{"name": "dev", "approvals_required": 0}],
                                          "deploy": noop, "smoke": noop}))
            start = datetime.datetime(2026, 1, 1)
            with ledger.open("w", encoding="utf-8") as f:
                for i in range(4047):
                    row = {"ledger_version": "0.1.0", "env": "dev", "digest": "%064x" % i, "version": "",
                           "who": "ops", "when": (start + datetime.timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "action": "deploy", "result": "healthy", "detail": "deploy and smoke exit 0"}
                    f.write(json.dumps(row, sort_keys=True) + "\n")
            # The limit leaves room for this deploy's row plus 144 bytes, as in the proof (403 bytes there):
            # the row fits, a second row of any ledger shape (the old evidence row was 243 bytes) does not.
            deploy_row = dp.entry("dev", "a" * 64, "", "ops", "deploy", "healthy", "deploy and smoke exit 0")
            room = len(json.dumps(deploy_row, sort_keys=True) + "\n") + 144
            limit = ledger.stat().st_size + room

            def quota():
                resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))

            run_ = subprocess.run([sys.executable, "-B", str(script), "apply", "--config", str(config),
                                   "--artifact", "a" * 64, "--to", "dev", "--who", "ops", "--no-hooks", "--apply"],
                                  preexec_fn=quota, capture_output=True, text=True)
            self.assertEqual(run_.returncode, 0, run_.stdout + run_.stderr)
            status = subprocess.run([sys.executable, "-B", str(script), "status", "--config", str(config), "--json"],
                                    capture_output=True, text=True)
            self.assertEqual(status.returncode, 0, status.stderr)
            self.assertEqual(json.loads(status.stdout)[0]["current_result"], "healthy")


if __name__ == "__main__":
    unittest.main()
