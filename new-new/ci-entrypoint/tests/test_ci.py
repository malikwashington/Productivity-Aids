import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(MODULE))
import ci  # noqa: E402

PY = "{python}"


def run(argv, env=None):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        if env is not None:
            with mock.patch.dict(os.environ, env):
                code = ci.main(argv)
        else:
            code = ci.main(argv)
    return code, out.getvalue(), err.getvalue()


class CiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, cfg):
        p = self.tmp / "ci.json"
        p.write_text(json.dumps(cfg), encoding="utf-8")
        return str(p)

    def base(self):
        return {"stages": {
            "setup": {"steps": [[PY, "-c", "open('setup.done','w').write('1')"]]},
            "lint": {"needs": ["setup"], "steps": [[PY, "-c", "print('lint ok')"]]},
            "test:unit": {"needs": ["setup"], "steps": [[PY, "-c", "import sys; sys.exit(0)"]]},
            "build": {"needs": ["lint", "test:unit"], "steps": [[PY, "-c", "print('built')"]]},
        }, "events": {"pull_request": ["build"], "local": ["lint"]}}

    def test_dependency_order_and_reports(self):
        cfg = self.write(self.base())
        code, out, _ = run(["--config", cfg, "--event", "pull_request", "--quiet"])
        self.assertEqual(code, 0, out)
        self.assertIn("plan: setup -> lint -> test:unit -> build", out)
        self.assertTrue((self.tmp / "setup.done").exists())
        xml = (self.tmp / "ci-reports" / "ci-junit.xml").read_text(encoding="utf-8")
        self.assertIn('tests="4" failures="0"', xml)
        md = (self.tmp / "ci-reports" / "ci-summary.md").read_text(encoding="utf-8")
        self.assertIn("| `build` | passed |", md)

    def test_failure_skips_dependents_and_exit_1(self):
        c = self.base()
        c["stages"]["test:unit"]["steps"] = [[PY, "-c", "print('boom'); import sys; sys.exit(3)"]]
        cfg = self.write(c)
        code, out, _ = run(["--config", cfg, "--event", "pull_request", "--quiet", "--keep-going"])
        self.assertEqual(code, 1)
        self.assertIn("[build] SKIPPED (needs failed stage test:unit)", out)
        self.assertIn("[lint] passed", out)
        xml = (self.tmp / "ci-reports" / "ci-junit.xml").read_text(encoding="utf-8")
        self.assertIn("<failure", xml)
        self.assertIn("boom", xml)
        self.assertIn("<skipped", xml)

    def test_allow_failure(self):
        c = self.base()
        c["stages"]["lint"]["steps"] = [[PY, "-c", "import sys; sys.exit(1)"]]
        c["stages"]["lint"]["allow_failure"] = True
        code, out, _ = run(["--config", self.write(c), "--event", "pull_request", "--quiet"])
        self.assertEqual(code, 0, out)

    def test_timeout(self):
        c = self.base()
        c["stages"]["lint"] = {"steps": [[PY, "-c", "import time; time.sleep(10)"]], "timeout": 1}
        code, out, _ = run(["--config", self.write(c), "--stage", "lint", "--quiet"])
        self.assertEqual(code, 1)
        self.assertIn("timed out", out)

    def test_dry_run_runs_nothing(self):
        code, out, _ = run(["--config", self.write(self.base()), "--event", "pull_request", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertFalse((self.tmp / "setup.done").exists())
        self.assertIn("$ " + sys.executable, out)

    def test_no_deps(self):
        code, out, _ = run(["--config", self.write(self.base()), "--stage", "build", "--no-deps", "--dry-run"])
        self.assertIn("plan: build", out)

    def test_config_errors_exit_2(self):
        cases = [
            {"stages": {"compile": {"steps": [["x"]]}}},                       # not a fixed verb
            {"stages": {"lint": {"steps": ["echo hi"]}}},                      # shell string, not argv
            {"stages": {"lint": {"needs": ["test"], "steps": [["x"]]}, "test": {"needs": ["lint"], "steps": [["x"]]}}},  # cycle
            {"stages": {"lint": {"needs": ["nope"]}}},
            {"stages": {"lint": {"step": []}}},                                # unknown key
            {"stages": {"lint": {"os": {"solaris": {}}}}},
        ]
        for c in cases:
            code, _, err = run(["--config", self.write(c), "--stage", "lint"])
            self.assertEqual(code, 2, (c, err))
        code, _, err = run(["--config", self.write(self.base()), "--event", "nope"])
        self.assertEqual(code, 2)
        code, _, err = run(["--config", self.write(self.base()), "--stage", "deploy"])
        self.assertEqual(code, 2)

    def test_env_is_stripped_to_allowlist(self):
        c = self.base()
        c["env_allowlist"] = ["KEEP_ME", "RUNNER_*", "EXACT_TOKEN"]
        c["env"] = {"FIXED": "{os}"}
        c["stages"]["lint"]["steps"] = [[PY, "-c",
            "import os, json; open('env.json','w').write(json.dumps(sorted(os.environ)))"]]
        env = {"KEEP_ME": "1", "DROP_ME": "1", "RUNNER_OS": "x", "RUNNER_TOKEN": "s", "EXACT_TOKEN": "t"}
        code, out, _ = run(["--config", self.write(c), "--stage", "lint", "--no-deps", "--quiet"], env)
        self.assertEqual(code, 0, out)
        keys = {k.upper() for k in json.loads((self.tmp / "env.json").read_text())}
        self.assertIn("KEEP_ME", keys)
        self.assertIn("RUNNER_OS", keys)
        self.assertIn("FIXED", keys)
        self.assertIn("EXACT_TOKEN", keys)          # listed by exact name: allowed
        self.assertNotIn("RUNNER_TOKEN", keys)      # matched only by a glob: dropped
        self.assertNotIn("DROP_ME", keys)

    def test_os_override(self):
        c = self.base()
        c["stages"]["lint"]["os"] = {ci.os_key(): {"steps": [[PY, "-c", "print('from-override')"]]}}
        code, out, _ = run(["--config", self.write(c), "--stage", "lint", "--no-deps"])
        self.assertEqual(code, 0)
        self.assertIn("from-override", out)

    def test_empty_stage_rejected(self):
        for cfg in ({"stages": {"test": {"steps": []}}}, {"stages": {"test": {}}}):
            code, _, err = run(["--config", self.write(cfg), "--stage", "test"])
            self.assertEqual(code, 2, err)
            self.assertIn("has no steps", err)

    def test_os_override_to_empty_rejected(self):
        c = {"stages": {"test": {"steps": [[PY, "-c", "print(1)"]], "os": {ci.os_key(): {"steps": []}}}}}
        code, _, err = run(["--config", self.write(c), "--stage", "test"])
        self.assertEqual(code, 2, err)
        self.assertIn("test", err)
        self.assertIn(ci.os_key(), err)

    def test_os_needs_override_selects_and_checks_the_right_stages(self):
        host = ci.os_key()
        step = [[PY, "-c", "pass"]]
        for before, after, expected in (([], ["test"], 2), (["test"], [], 0)):
            c = {"stages": {
                "build": {"steps": step, "needs": before, "os": {host: {"needs": after}}},
                "test": {"steps": step, "os": {host: {"steps": []}}},
            }}
            code, _, err = run(["--config", self.write(c), "--stage", "build", "--reports-dir", str(self.tmp / "r")])
            self.assertEqual(code, expected, (before, after, err))
            if expected == 2:
                self.assertIn("test", err)
                self.assertIn(host, err)

    def test_malformed_values_are_config_errors_not_crashes(self):
        host = ci.os_key()
        good = [["x"]]
        cases = [
            ({"test": {"steps": [], "os": {host: None}}}, "stage 'test' has no steps"),
            ({"test": {"steps": good, "os": {host: None}}}, "'test'"),
            ({"test": {"steps": good, "os": "linux"}}, "'test'"),
            ({"test": "nope"}, "'test'"),
            ({"test": {"steps": "echo hi"}}, "'test'"),
            ({"test": {"steps": good, "needs": "setup"}}, "'test'"),
            ({"test": {"steps": good, "needs": [3]}}, "'test'"),
            ({"test": {"steps": good, "os": {host: {"needs": "x"}}}}, "'test'"),
            ({"test": {"steps": good, "os": {host: {"needs": ["nope"]}}}}, "'test'"),
        ]
        for stages, want in cases:
            with self.assertRaises(ci.ConfigError, msg=stages) as cm:
                ci.validate({"stages": stages})
            self.assertIn(want, str(cm.exception))

    def test_doctor_is_a_valid_dependency(self):
        host = ci.os_key()
        for stage in ({"steps": [[PY, "--version"]], "needs": ["doctor"]},
                      {"steps": [[PY, "--version"]], "os": {host: {"needs": ["doctor"]}}}):
            c = {"stages": {"test": stage}, "events": {"pr": ["test"]}}
            code, out, err = run(["--config", self.write(c), "--event", "pr", "--dry-run"])
            self.assertEqual(code, 0, err)
            self.assertIn("doctor -> test", out)

    def test_deep_os_dependency_chain_exits_2_not_recursion_error(self):
        host = ci.os_key()
        n = sys.getrecursionlimit() + 1
        stages = {}
        for i in range(n):
            override = {"needs": [f"test:{i + 1}"] if i + 1 < n else []}
            if i == 0:
                override["steps"] = []
            stages[f"test:{i}"] = {"steps": [["x"]], "os": {host: override}}
        code, _, err = run(["--config", self.write({"stages": stages}), "--stage", "test:0", "--dry-run"])
        self.assertEqual(code, 2, err[-300:])
        self.assertIn("test:0", err)
        self.assertIn(host, err)

    def test_list_shows_the_needs_that_will_run_on_this_os(self):
        step = [["x"]]
        c = {"stages": {
            "build": {"steps": step, "needs": ["lint"], "os": {ci.os_key(): {"needs": ["deploy"]}}},
            "lint": {"steps": step}, "deploy": {"steps": step}}}
        _, out, _ = run(["--config", self.write(c), "--list"])
        row = next(l for l in out.splitlines() if l.split()[0] == "build")
        self.assertIn("needs: deploy", row)
        self.assertEqual(row.split("needs: ")[1], "deploy")
        _, plan, _ = run(["--config", self.write(c), "--stage", "build", "--dry-run"])
        self.assertTrue(plan.split("plan: ")[1].startswith("deploy -> build"))

    def test_cycle_is_found_on_every_host(self):
        step = [["x"]]
        here = ci.os_key()
        hidden = {"stages": {"test": {"steps": step, "needs": ["build"], "os": {here: {"needs": []}}},
                             "build": {"steps": step, "needs": ["test"]}}}
        code, _, err = run(["--config", self.write(hidden), "--stage", "build", "--dry-run"])
        self.assertEqual(code, 2, err)
        self.assertIn("dependency cycle (base)", err)
        other = next(o for o in ("windows", "linux", "darwin") if o != here)
        only_there = {"stages": {"test": {"steps": step, "os": {other: {"needs": ["build"]}}},
                                 "build": {"steps": step, "needs": ["test"]}}}
        code, _, err = run(["--config", self.write(only_there), "--stage", "build", "--dry-run"])
        self.assertEqual(code, 2, err)
        self.assertIn(f"dependency cycle (os {other})", err)

    def test_explicit_empty_event_is_not_ignored(self):
        # adversary 78427d3 F1: `--event ""` was dropped by `if args.event:`, so the stages mapped to
        # the "" event were never selected and their empty-on-this-OS check never ran (exit 0).
        host = ci.os_key()
        cfg = {"stages": {"test": {"steps": [["x"]], "os": {host: {"steps": []}}}, "build": {"steps": [["x"]]}},
               "events": {"": ["test"]}}
        code, _, err = run(["--config", self.write(cfg), "--stage", "build", "--event=", "--dry-run"])
        self.assertEqual(code, 2, err)
        # and a config that names an event "" is invalid whatever is selected
        code, _, err = run(["--config", self.write(cfg), "--stage", "build", "--dry-run"])
        self.assertEqual(code, 2, err)
        self.assertIn("event ''", err)
        # with a valid config, an explicit empty --event is an unknown event, not "no event"
        code, out, err = run(["--config", self.write(self.base()), "--stage", "lint", "--event=", "--dry-run"])
        self.assertEqual(code, 2, out)
        self.assertIn("--event", err)

    def test_supplied_empty_arguments_are_not_treated_as_absent(self):
        cfg = self.write(self.base())
        for argv in (["--config=", "--preset", "python", "--list"],
                     ["--config", cfg, "--preset=", "--list"],
                     ["--config", cfg, "--stage", "lint", "--reports-dir=", "--dry-run"],
                     ["--config", cfg, "--stage", "lint", "--event", "  ", "--dry-run"]):
            code, out, err = run(argv)
            self.assertEqual(code, 2, (argv, out, err))
            self.assertIn("must not be empty", err, argv)

    def test_malformed_event_value_is_a_config_error(self):
        # adversary 78427d3 F2: an event mapped to null crashed validate with a TypeError (exit 1)
        host = ci.os_key()
        cfg = {"stages": {"test": {"steps": [["x"]], "os": {host: {"steps": []}}}}, "events": {"unused": None}}
        code, _, err = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
        self.assertEqual(code, 2, err)
        self.assertIn("event 'unused'", err)

    def test_any_malformed_config_exits_2_without_a_traceback(self):
        ok = {"steps": [["x"]]}
        stage = lambda **kw: {"stages": {"test": dict(ok, **kw)}}  # noqa: E731
        cases = [
            ({"stages": None}, "stages must be an object"),
            ({"stages": [ok]}, "stages must be an object"),
            ({"stages": {}}, "no stages"),
            ({"stages": {"": ok}}, "empty"),
            (dict(stage(), events=["test"]), "events"),
            (dict(stage(), events={"": ["test"]}), "event ''"),
            (dict(stage(), events={"  ": ["test"]}), "event '  '"),
            (dict(stage(), events={"e": None}), "event 'e'"),
            (dict(stage(), events={"e": "test"}), "event 'e'"),
            (dict(stage(), events={"e": [1]}), "event 'e'"),
            (dict(stage(), events={"e": [""]}), "event 'e'"),
            (dict(stage(), events={"e": ["nope"]}), "event 'e'"),
            (dict(stage(), env=["A=1"]), "env"),
            (dict(stage(), env={"A": None}), "env"),
            (dict(stage(), env={"A": [1]}), "env"),
            (dict(stage(), env={"": "1"}), "env"),
            (dict(stage(), env_allowlist="PATH"), "env_allowlist"),
            (dict(stage(), env_allowlist=[1]), "env_allowlist"),
            (dict(stage(), preset=5), "preset"),
            (dict(stage(), preset=""), "preset"),
            (dict(stage(), preset=["python"]), "preset"),
            (dict(stage(), reports_dir=5), "reports_dir"),
            (dict(stage(), reports_dir=""), "reports_dir"),
            (dict(stage(), default_timeout="x"), "default_timeout"),
            (dict(stage(), default_timeout=-1), "default_timeout"),
            (dict(stage(), default_timeout=True), "default_timeout"),
            (dict(stage(), default_timeout=float("nan")), "default_timeout"),
            (dict(stage(), default_timeout=float("inf")), "default_timeout"),
            (dict(stage(), default_timeout=10 ** 400), "default_timeout"),
            (stage(cwd=5), "'test': cwd"),
            (stage(cwd=""), "'test': cwd"),
            (stage(timeout="x"), "'test': timeout"),
            (stage(timeout="0"), "'test': timeout"),
            (stage(timeout="-5"), "'test': timeout"),
            (stage(timeout="nan"), "'test': timeout"),
            (dict(stage(), default_timeout="inf"), "default_timeout"),
            (stage(allow_failure=2), "'test': allow_failure"),
            (stage(allow_failure="false"), "'test': allow_failure"),
            (stage(timeout=0), "'test': timeout"),
            (stage(timeout=float("inf")), "'test': timeout"),
            (stage(env={"A": {}}), "'test': env"),
            (stage(env="A=1"), "'test': env"),
            (stage(env_allowlist="X"), "'test': env_allowlist"),
            (stage(allow_failure="yes"), "'test': allow_failure"),
            (stage(description=["a"]), "'test': description"),
            (stage(os={"linux": {"cwd": 5}, "darwin": {"cwd": 5}, "windows": {"cwd": 5}}), "os."),
            (stage(os={"linux": {"timeout": None}}), "os.linux: timeout"),
            (stage(os=[]), "'test': os"),
            ({"stages": {"test": {"steps": [["x\0"]]}}}, "'test': steps"),
            (stage(env={"A=B": "1"}), "'test': env"),
            (stage(env={"A": "x\0"}), "'test': env"),
            # a preset is merged before validation: the layer must be checked first
            ({"preset": "python", "stages": [ok]}, "stages"),
            ({"preset": "python", "stages": {"test": "x"}}, "'test'"),
            ({"preset": "python", "events": ["x"]}, "events"),
            ({"preset": "python", "events": {"push": None}}, "event 'push'"),
            ({"preset": "python", "env": ["A"]}, "env"),
            ({"preset": "python", "env_allowlist": 5}, "env_allowlist"),
        ]
        for cfg, want in cases:
            try:
                code, out, err = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
            except Exception as e:  # noqa: BLE001 - the point is that nothing escapes main
                self.fail(f"{cfg!r} raised {e!r}")
            self.assertEqual(code, 2, (cfg, out, err))
            self.assertIn("config error", err, cfg)
            self.assertIn(want, err, cfg)
        # an existing file where the reports folder should go is bad input, not a crash
        (self.tmp / "taken").write_text("", encoding="utf-8")
        code, _, err = run(["--config", self.write(dict(stage(), reports_dir="taken")), "--stage", "test"])
        self.assertEqual(code, 2, err)
        self.assertIn("reports_dir", err)
        p = self.tmp / "deep.json"
        p.write_text("[" * 200000 + "]" * 200000, encoding="utf-8")  # deeper than the JSON parser recurses
        code, _, err = run(["--config", str(p), "--stage", "test"])
        self.assertEqual(code, 2, err)
        self.assertIn("config error", err)

    def test_nul_in_a_path_argv_or_env_string_is_a_config_error(self):
        # review of 9d56f70: reports_dir "a\0b" passed validation and mkdir raised ValueError (traceback)
        ok = {"steps": [[PY, "-c", "pass"]]}
        stage = lambda **kw: {"stages": {"test": dict(ok, **kw)}}  # noqa: E731
        cases = [
            (dict(stage(), reports_dir="a\0b"), "reports_dir"),
            (stage(cwd="a\0b"), "'test': cwd"),
            (dict(stage(), preset="py\0thon"), "preset"),
            ({"stages": {"test": {"steps": [[PY, "-c", "pass", "a\0"]]}}}, "'test': steps"),
            (stage(os={ci.os_key(): {"steps": [["a\0"]]}}), "'test': os."),
            (dict(stage(), env={"A\0": "1"}), "env"),
            (dict(stage(), env={"A": "1\0"}), "env"),
            (stage(env={"A": "1\0"}), "'test': env"),
            (dict(stage(), env_allowlist=["A\0"]), "env_allowlist"),
            (stage(env_allowlist=["A\0"]), "'test': env_allowlist"),
            (dict(stage(), events={"e\0": ["test"]}), "event"),
            ({"stages": {"test\0": ok}}, "stage"),
        ]
        for cfg, want in cases:
            for extra in ([], ["--dry-run"]):  # the dry run and the real run must agree
                try:
                    code, out, err = run(["--config", self.write(cfg), "--stage", "test", "--quiet"] + extra)
                except Exception as e:  # noqa: BLE001
                    self.fail(f"{cfg!r} {extra} raised {e!r}")
                self.assertEqual(code, 2, (cfg, extra, out, err))
                self.assertIn(want, err, (cfg, extra))
        # a NUL on the command line (main(argv) is also an API) is bad input too
        for extra in ([], ["--dry-run"]):
            code, _, err = run(["--config", self.write(stage()), "--stage", "test", "--reports-dir", "a\0b"] + extra)
            self.assertEqual(code, 2, err)
        # the same checks apply to a preset file
        presets = self.tmp / "mod" / "presets"
        presets.mkdir(parents=True)
        for name, bad in (("p1", {"reports_dir": "r\0"}), ("p2", {"env_allowlist": ["A\0"]}),
                          ("p3", {"stages": {"test": dict(ok, cwd="c\0")}})):
            (presets / f"{name}.json").write_text(json.dumps(dict(stage(), **bad)), encoding="utf-8")
            with mock.patch.object(ci, "HERE", self.tmp / "mod"):
                code, _, err = run(["--preset", name, "--stage", "test", "--quiet"])
            self.assertEqual(code, 2, (name, err))

    def test_shapes_that_ran_before_still_run(self):
        # review of 9d56f70: these ran at 15a6e0f and must keep running, read as they were read then
        fail = [[PY, "-c", "import sys; sys.exit(3)"]]
        good = [[PY, "-c", "pass"]]
        show_a = [[PY, "-c", "import os, sys; sys.exit(0 if os.environ.get('A') == 'base' else 4)"]]
        lacks_a = [[PY, "-c", "import os, sys; sys.exit(0 if 'A' not in os.environ else 4)"]]
        host = ci.os_key()
        cases = [
            ({"stages": {"test": {"steps": good, "timeout": "10"}}}, 0),
            ({"default_timeout": "10", "stages": {"test": {"steps": good}}}, 0),
            ({"default_timeout": " 2.5 ", "stages": {"test": {"steps": good}}}, 0),
            ({"stages": {"test": {"steps": fail, "allow_failure": 1}}}, 0),
            ({"stages": {"test": {"steps": fail, "allow_failure": 0}}}, 1),
            ({"stages": {"test": {"steps": fail, "allow_failure": None}}}, 1),
            ({"env": None, "env_allowlist": None, "events": None, "preset": None,
              "stages": {"test": {"steps": good, "env": None, "env_allowlist": None, "os": None,
                                  "description": 5}}}, 0),
            ({"stages": {"test": {"steps": show_a, "env": {"A": "base"}, "os": {host: {}}}}}, 0),
            # an os override's null env cleared the stage env on that OS, as `or {}` read it
            ({"stages": {"test": {"steps": lacks_a, "env": {"A": "base"}, "os": {host: {"env": None}}}}}, 0),
        ]
        for cfg, want in cases:
            code, out, err = run(["--config", self.write(cfg), "--stage", "test", "--quiet"])
            self.assertEqual(code, want, (cfg, out, err))
        # and with a preset, whose own env/allowlist/events must survive a null in ci.json
        cfg = {"preset": "python", "env": None, "env_allowlist": None, "events": None}
        code, out, err = run(["--config", self.write(cfg), "--list"])
        self.assertEqual(code, 0, err)
        self.assertIn("pull_request", out)
        conf, _ = ci.load_config(self.write(cfg), None)
        self.assertIn("PYTHONUTF8", conf["env"])

    def test_github_step_summary_appended(self):
        summary = self.tmp / "summary.md"
        summary.write_text("# before\n", encoding="utf-8")
        code, _, _ = run(["--config", self.write(self.base()), "--event", "local", "--quiet"],
                         {"GITHUB_STEP_SUMMARY": str(summary)})
        self.assertEqual(code, 0)
        text = summary.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# before"))
        self.assertIn("## ci (local): passed", text)

    def test_doctor_reports_missing_tool(self):
        c = self.base()
        c["stages"]["scan"] = {"steps": [["definitely-not-a-tool-xyz", "--version"]]}
        code, out, _ = run(["--config", self.write(c), "--stage", "doctor", "--quiet"])
        self.assertEqual(code, 1)
        self.assertIn("MISSING  definitely-not-a-tool-xyz", out)

    def test_presets_and_example_validate(self):
        for p in sorted((MODULE / "presets").glob("*.json")):
            code, out, err = run(["--preset", p.stem, "--list"])
            self.assertEqual(code, 0, (p.name, err))
        self.assertEqual({p.stem for p in (MODULE / "presets").glob("*.json")},
                         {"python", "node", "dotnet", "java", "sql-only"})
        code, out, err = run(["--config", str(MODULE / "ci.example.json"), "--list"])
        self.assertEqual(code, 0, err)
        for verb in ci.VERBS:
            if verb != "doctor":
                self.assertRegex(out, r"\n  %s[: ]" % re.escape(verb))

    def test_preset_override_and_removal(self):
        stages = {"build": None, "lint": {"steps": [[PY, "-c", "print(1)"]]}}
        events = {"pull_request": ["lint", "test"], "push": ["lint"]}
        code, _, err = run(["--config", self.write({"preset": "python", "stages": stages, "events": events}), "--list"])
        self.assertEqual(code, 2)  # package still needs the removed build stage
        self.assertIn("'build'", err)
        stages["package"] = None
        code, out, err = run(["--config", self.write({"preset": "python", "stages": stages, "events": events}), "--list"])
        self.assertEqual(code, 0, err)
        self.assertNotIn("  build ", out)
        self.assertIn("  scan ", out)

    def _spawner_script(self, pidfile):
        return (
            "import subprocess, sys, time\n"
            "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open({str(pidfile)!r}, 'w').write(str(c.pid))\n"
            "time.sleep(60)\n"
        )

    def _wait_for_pid(self, pidfile, limit=10):
        deadline = time.time() + limit
        while time.time() < deadline:
            try:
                text = pidfile.read_text()
                if text:
                    return int(text)
            except (OSError, ValueError):
                pass
            time.sleep(0.05)
        return None

    def _gone(self, pid, limit=6):
        deadline = time.time() + limit
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
            except OSError:
                return True
            time.sleep(0.1)
        return False

    def _kill_on_cleanup(self, pidfile):
        def cleanup():
            try:
                os.kill(int(pidfile.read_text()), 9)
            except (OSError, ValueError):
                pass
        self.addCleanup(cleanup)

    @unittest.skipIf(os.name == "nt", "POSIX process groups")
    def test_timeout_kills_grandchildren(self):
        pidfile = self.tmp / "child.pid"
        self._kill_on_cleanup(pidfile)
        res = ci.run_step([sys.executable, "-c", self._spawner_script(pidfile)], self.tmp,
                          dict(os.environ), 3, True)
        self.assertTrue(res["timed_out"])
        pid = self._wait_for_pid(pidfile, 1)
        self.assertIsNotNone(pid)
        self.assertTrue(self._gone(pid), "grandchild still running after timeout")

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_sigterm_to_ci_kills_step_group(self):
        import signal
        import subprocess
        pidfile = self.tmp / "child.pid"
        self._kill_on_cleanup(pidfile)
        script = self.tmp / "spawner.py"
        script.write_text(self._spawner_script(pidfile), encoding="utf-8")
        cfg = self.write({"stages": {"test": {"steps": [[sys.executable, str(script)]]}}, "events": {}})
        proc = subprocess.Popen([sys.executable, "-B", str(MODULE / "ci.py"), "--config", cfg, "--stage", "test"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        pid = self._wait_for_pid(pidfile)
        self.assertIsNotNone(pid, "step never started")
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=10), 128 + signal.SIGTERM)
        self.assertTrue(self._gone(pid), "grandchild survived SIGTERM to ci.py")

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_second_interrupt_during_grace_does_not_spare_group(self):
        import signal
        import threading
        pidfile = self.tmp / "child.pid"
        self._kill_on_cleanup(pidfile)
        script = (
            "import signal, subprocess, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "c = subprocess.Popen([sys.executable, '-c', 'import signal, time; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)'])\n"
            f"open({str(pidfile)!r}, 'w').write(str(c.pid))\n"
            "time.sleep(60)\n"
        )
        # timeout 1 s -> SIGTERM (ignored) -> 5 s grace; the second Ctrl-C lands at 2.5 s
        timer = threading.Timer(2.5, lambda: os.kill(os.getpid(), signal.SIGINT))
        timer.start()
        self.addCleanup(timer.cancel)
        res = ci.run_step([sys.executable, "-c", script], self.tmp, dict(os.environ), 1, True)
        self.assertTrue(res["timed_out"])
        pid = self._wait_for_pid(pidfile, 1)
        self.assertIsNotNone(pid)
        self.assertTrue(self._gone(pid, 2), "grandchild survived a second interrupt")


class WrapperTests(unittest.TestCase):
    """Vendor YAML is not executed here; these line scans pin the properties that matter."""

    def read(self, rel):
        return (MODULE / rel).read_text(encoding="utf-8")

    def test_every_wrapper_only_calls_ci(self):
        for rel in ("github-actions/ci-reusable.yml", "azure-devops/ci-template.yml", "gitlab/ci-template.yml",
                    "jenkins/Jenkinsfile", "Makefile", "ci.sh", "ci.ps1"):
            text = self.read(rel)
            self.assertRegex(text, r"ci\.(sh|ps1|py)", rel)

    def test_github_actions_hardening(self):
        for rel in ("github-actions/ci-reusable.yml", "github-actions/ci.yml"):
            text = self.read(rel)
            self.assertRegex(text, r"(?m)^permissions:\n  contents: read$", rel)
            for line in text.splitlines():
                m = re.search(r"uses:\s*(\S+)", line)
                if m and not m.group(1).startswith("./"):
                    self.assertRegex(m.group(1), r"^actions/[\w.-]+@[0-9a-f]{40}$", line)
                    self.assertIn("# v", line)
                if "run:" in line:
                    self.assertNotIn("${{", line, "event data must go through env:")
        reusable = self.read("github-actions/ci-reusable.yml")
        self.assertEqual(reusable.count("timeout-minutes:"), 2)
        self.assertEqual(reusable.count("persist-credentials: false"), reusable.count("actions/checkout@"))
        self.assertIn("workflow_call:", reusable)
        self.assertIn("matrix:", reusable)
        self.assertIn("environment: ${{ inputs.environment }}", reusable)

    def test_other_vendors(self):
        ado = self.read("azure-devops/ci-template.yml")
        self.assertIn("persistCredentials: false", ado)
        self.assertIn("timeoutInMinutes:", ado)
        self.assertIn("extends:", self.read("azure-devops/azure-pipelines.yml"))
        gl = self.read("gitlab/ci-template.yml")
        self.assertRegex(gl, r"image: \S+@sha256:")
        self.assertIn("local: ci/gitlab/ci-template.yml", self.read("gitlab/.gitlab-ci.yml"))
        jf = self.read("jenkins/Jenkinsfile")
        self.assertIn("pipeline {", jf)
        self.assertNotRegex(jf, r'sh\s+"[^"]*\$\{params\.', "no Groovy interpolation of params into sh")

    def test_makefile_targets_cover_verbs(self):
        mk = self.read("Makefile")
        for verb in ci.VERBS:
            self.assertIn(verb, mk)
        self.assertIn("\t$(CI) --stage $@", mk)


if __name__ == "__main__":
    unittest.main()
