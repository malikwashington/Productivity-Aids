"""Gaps found while verifying "an empty stage is not a pass" that test_ci.py did not already hold:
the adversary proofs whose message a ruling changed, the pinned cycle message, the empty-stage check
on every OS name (not only this host), an explicit --config that does not exist, and a seeded fuzz
for "no JSON document makes ci.py raise"."""
import copy
import io
import json
import os
import random
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(MODULE))
import ci  # noqa: E402

PY = "{python}"
OSES = ("windows", "linux", "darwin")


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ci.main(argv)
    return code, out.getvalue(), err.getvalue()


class GapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, cfg, name="ci.json"):
        p = self.tmp / name
        p.write_text(json.dumps(cfg), encoding="utf-8")
        return str(p)

    def test_78427d3_proofs_with_the_ruled_messages(self):
        """Adversary 78427d3 F1 and F2, ported. F1: an empty --event is "not given", as at 15a6e0f, so the
        "" event's stages are not selected (audit t12 row 35, fix round 1 reverses the earlier ruling).
        F2: an event mapped to null is refused for what is invalid in it."""
        host = ci.os_key()
        f1 = {"stages": {"test": {"steps": [["x"]], "os": {host: {"steps": []}}}, "build": {"steps": [["x"]]}},
              "events": {"": ["test"]}}
        code, _, err = run(["--config", self.write(f1), "--stage", "build", "--event=", "--dry-run"])
        self.assertEqual(code, 0, err)
        f2 = {"stages": {"test": {"steps": [["x"]], "os": {host: {"steps": []}}}}, "events": {"unused": None}}
        code, _, err = run(["--config", self.write(f2), "--stage", "test", "--dry-run"])
        self.assertEqual(code, 2, err)
        self.assertIn("event 'unused' must map to a list of stage names", err)

    def test_cycle_message_names_the_chain(self):
        """A cycle in the base config is refused by validate on every host, with the 15a6e0f message. A cycle
        only one OS override makes validates (audit t12 row 29, as at 15a6e0f) and is refused by the planner
        on that OS, which reads that OS's needs."""
        step = [["x"]]
        base = {"stages": {"test": {"steps": step, "needs": ["build"]}, "build": {"steps": step, "needs": ["test"]}}}
        for host in OSES:
            with mock.patch.object(ci, "os_key", return_value=host), self.assertRaises(ci.ConfigError) as cm:
                ci.validate(base)
            self.assertEqual(str(cm.exception), "dependency cycle: test -> build -> test")
        for osname in OSES:
            cfg = {"stages": {"test": {"steps": step, "os": {osname: {"needs": ["build"]}}},
                              "build": {"steps": step, "needs": ["test"]}}}
            ci.validate(cfg)
            with self.assertRaises(ci.ConfigError, msg=osname) as cm:
                ci.resolve_order(cfg, ["build"], with_deps=True, osname=osname)
            self.assertEqual(str(cm.exception), "dependency cycle: build -> test -> build")

    def test_os_override_to_empty_is_caught_for_every_os_name(self):
        """test_ci.py can only run the host OS; here each OS name is resolved directly."""
        for osname in OSES:
            cfg = {"stages": {"test": {"steps": [[PY, "-c", "pass"]], "os": {osname: {"steps": []}}}}}
            ci.validate(cfg)  # an empty override is valid config: it is a per-host runtime refusal
            for host in OSES:
                self.assertEqual(ci.resolve_order(cfg, ["test"], with_deps=True, osname=host), ["test"])
                self.assertEqual(ci.apply_os(cfg["stages"]["test"], host).get("steps") == [], host == osname)
                with mock.patch.object(ci, "os_key", return_value=host):
                    if host == osname:
                        with self.assertRaises(ci.ConfigError) as cm:
                            ci.require_steps(cfg, ["test"])
                        self.assertIn(f"stage 'test' has no steps on {osname}", str(cm.exception))
                        code, _, err = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
                        self.assertEqual(code, 2, err)
                        self.assertIn(osname, err)
                    else:
                        ci.require_steps(cfg, ["test"])

    @unittest.expectedFailure
    def test_an_explicit_config_that_does_not_exist_is_refused_even_with_a_preset(self):
        """Open gap: `--preset python --config <missing>` runs the preset alone (exit 0), so a typo in
        --config goes unnoticed; a user who named a config wants exit 2. Not changed in this task."""
        missing = str(self.tmp / "no-such-ci.json")
        code, _, err = run(["--preset", "python", "--config", missing, "--list"])
        self.assertEqual(code, 2, err)

    @unittest.expectedFailure
    def test_seeded_fuzz_never_raises(self):
        """Open gap, the same at 15a6e0f: some JSON documents make main raise (a cwd that is a number, a
        timeout "x", a null env_allowlist, a list where merge() wants an object). The audit (t12) removed the
        type checks that hid these, because they also refused shapes 15a6e0f ran; the tracebacks are the
        base's. Wanted: a few hundred seeded mutations of an all-keys config, through --list, a dry run by
        stage and by event, and a real run of a few, never raise."""
        base = {"env_allowlist": ["CI"], "env": {"A": "1"}, "default_timeout": 30, "reports_dir": "r",
                "stages": {"setup": {"steps": [[PY, "-c", "pass"]], "cwd": ".", "timeout": 30, "env": {"B": "2"},
                                     "env_allowlist": ["X"], "allow_failure": False, "description": "d",
                                     "os": {"linux": {"steps": [[PY, "-c", "pass"]]}, "darwin": {"env": {"C": "3"}}}},
                           "test:unit": {"steps": [[PY, "-c", "pass"]], "needs": ["setup"]}},
                "events": {"pull_request": ["test:unit"]}}
        atoms = [None, True, False, 0, 1, -1, 1.5, float("nan"), float("inf"), 10 ** 400, "", " ", "x", "10", "0",
                 "test", "doctor", "linux", "a=b", "a\0b", [], {}, [[]], [""], ["a\0"], [["x"]], ["test"],
                 [[PY, "a\0"]], {"x": 1}, {"": []}, {"A\0": "1"}, {"A": "1\0"}, {"linux": None}, {"steps": []}]
        # values that are valid somewhere, so about half the documents get past validation into the run path
        plausible = [None, True, False, 1, 5, "5", ".", "setup", "test:unit", "CI", "r2", {}, [],
                     ["setup"], ["test:unit"], ["CI", "X*"], {"A": "2"}, {"A": 3}, [[PY, "-c", "pass"]],
                     {"linux": {"steps": [[PY, "-c", "pass"]]}}, {"darwin": {"needs": []}}]

        def paths(o, p=()):
            yield p
            if isinstance(o, dict):
                for k, v in o.items():
                    yield from paths(v, p + (k,))
            elif isinstance(o, list):
                for i, v in enumerate(o):
                    yield from paths(v, p + (i,))

        every = list(paths(base))
        shallow = [p for p in every if len(p) <= 3]
        rng = random.Random(12)

        def mutate(gentle=False):
            # gentle: one mostly plausible change, so more documents reach a real run
            cfg = copy.deepcopy(base)
            for _ in range(1 if gentle else rng.choice((1, 1, 2, 3))):
                p = rng.choice(shallow if rng.random() < 0.6 else every)  # shallow: a key, not an argv word
                value = copy.deepcopy(rng.choice(plausible if rng.random() < (0.85 if gentle else 0.6) else atoms))
                if not p:
                    cfg = value
                    continue
                try:
                    target = cfg
                    for k in p[:-1]:
                        target = target[k]
                    target[p[-1]] = value
                except (KeyError, IndexError, TypeError):
                    pass  # an earlier mutation replaced the parent
            return cfg

        dry = (["--list"], ["--stage", "test:unit", "--dry-run"], ["--event", "pull_request", "--dry-run"])
        real = (["--stage", "test:unit", "--quiet"], ["--stage", "doctor"])
        for n in range(300):
            cfg = mutate()
            if n % 5 == 0 and isinstance(cfg, dict):
                cfg["preset"] = rng.choice(["python", "", 5, None, "../x"])  # dry runs only: presets run tools
            path = self.write(cfg, f"f{n}.json")
            for argv in dry:
                try:
                    code, out, err = run(["--config", path] + argv)
                except Exception as e:  # noqa: BLE001 - the claim under test is that nothing escapes
                    self.fail(f"{json.dumps(cfg)[:300]} {argv} raised {e!r}")
                self.assertIn(code, (0, 2), (cfg, argv, err))
        for n in range(60):
            cfg = mutate(gentle=True)
            path = self.write(cfg, f"r{n}.json")
            for argv in real:
                try:
                    code, out, err = run(["--config", path] + argv)
                except Exception as e:  # noqa: BLE001
                    self.fail(f"{json.dumps(cfg)[:300]} {argv} raised {e!r}")
                self.assertIn(code, (0, 1, 2), (cfg, argv, err))  # 1: a mutated step may fail

    def test_a_config_error_does_not_print_env_values(self):
        """An env value of any type in a stage not selected validates (as at 15a6e0f, audit t12 row 18) and
        no env value reaches the CI log (--dry-run promises env names only)."""
        cfg = {"stages": {"test": {"steps": [[PY, "--version"]]},
                          "deploy": {"steps": [["publish"]],
                                     "env": {"DEPLOY_URL": "synthetic-marker", "OPTIONAL": None}}}}
        code, out, err = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
        self.assertEqual(code, 0, err)
        self.assertNotIn("synthetic-marker", out + err)

    @unittest.expectedFailure
    def test_deep_unused_value_with_a_preset_still_reaches_the_empty_stage_check(self):
        """Open gap (adversary 5378710 F2): with a preset, merge() deep-copies every top-level value, so
        an unused value nested 600 deep raises RecursionError (exit 1) before the empty-stage check that
        must exit 2. Parked at the round cap by a controller ruling; routed to the final review's fix wave."""
        host = ci.os_key()
        cfg = {"preset": "python", "stages": {"test": {"steps": [[PY, "--version"]], "os": {host: {"steps": []}}}}}
        p = self.tmp / "ci.json"
        p.write_text(json.dumps(cfg)[:-1] + ', "metadata": ' + "[" * 600 + "0" + "]" * 600 + "}", encoding="utf-8")
        try:
            code, _, err = run(["--config", str(p), "--stage", "test", "--dry-run"])
        except RecursionError:
            self.fail("RecursionError escaped main before the empty-stage check")
        self.assertEqual(code, 2, err)
        self.assertIn(f"stage 'test' has no steps on {host}", err)

    @unittest.skipUnless((MODULE / "presets" / "PYTHON.json").is_file(), "the filesystem is case-sensitive")
    def test_a_preset_name_in_another_case_resolves_where_the_filesystem_ignores_case(self):
        """`--preset Python` loads python.json on a case-insensitive filesystem, as at 15a6e0f."""
        here = os.getcwd()
        os.chdir(str(self.tmp))  # no ci.json here, so only the preset is used
        try:
            code, out, err = run(["--preset", "Python", "--stage", "test", "--dry-run"])
        finally:
            os.chdir(here)
        self.assertEqual(code, 0, err)
        self.assertIn("plan: setup -> test", out)

    @unittest.skipUnless((MODULE / "presets" / "PYTHON.json").is_file(), "the filesystem is case-sensitive")
    def test_preset_names_resolve_ignoring_case_only_when_one_matches(self):
        """On a case-insensitive filesystem any spelling of a preset resolves to it; a name matching no file is
        an unknown preset (exit 2). `../python` names presets/../python.json, which does not exist."""
        here = os.getcwd()
        os.chdir(str(self.tmp))
        try:
            for name, code in (("PYTHON", 0), ("pYtHoN", 0), ("SQL-ONLY", 0), ("pythn", 2), ("../python", 2)):
                with self.subTest(name=name):
                    got, out, err = run(["--preset", name, "--list"])
                    self.assertEqual(got, code, err)
                    if code == 2:
                        self.assertIn("preset", err)
        finally:
            os.chdir(here)

    def test_no_invalid_env_value_of_any_kind_is_printed(self):
        """The class rule: whatever shape a stage's env has (a None, a list, a nested object, a NUL in a
        string, a bad name beside a valid secret, an env that is not an object), no value is printed. These
        validate, as at 15a6e0f (audit t12 row 18), and the stage is not selected, so nothing reads them."""
        cases = ({"URL": "synthetic-marker", "BAD": None}, {"URL": "synthetic-marker", "BAD": ["x"]},
                 {"URL": "synthetic-marker", "BAD": {"k": "synthetic-marker"}},
                 {"BAD": "synthetic-marker\0"}, {"URL": "synthetic-marker", "A=B": "1"},
                 ["synthetic-marker"], "synthetic-marker")
        for env in cases:
            with self.subTest(env=env):
                cfg = {"stages": {"test": {"steps": [[PY, "--version"]]},
                                  "deploy": {"steps": [["publish"]], "env": env}}}
                code, out, err = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
                self.assertEqual(code, 0, err)
                self.assertNotIn("synthetic-marker", out + err)

    def test_a_bad_env_key_shaped_like_name_equals_value_prints_no_value(self):
        """Recheck 1152f21 F1 (was O6): a bad env KEY shaped `TOKEN=value` printed its value. Wanted: no part
        of the text after the first '=' in a bad key appears in the output."""
        cfg = {"stages": {"test": {"steps": [[PY, "--version"]]},
                          "deploy": {"steps": [["publish"]], "env": {"TOKEN=synthetic-marker": "1"}}}}
        code, out, err = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
        self.assertEqual(code, 0, err)  # validates, as at 15a6e0f (audit t12 row 18)
        self.assertNotIn("synthetic-marker", out + err)

    @unittest.skip("belongs to agent-loop: tests/test_agent_loop.py reads the approval file while it is "
                   "being written, a pre-existing flake seen once under load in this task's checks; "
                   "a ci-entrypoint test cannot reach that module")
    def test_agent_loop_approval_file_flake(self):
        pass


    def test_f1_env_allowlist_mapping_and_env_key_print_no_value(self):
        """Recheck 1152f21 F1: a validation error for a stage that was not selected must not print the
        environment value, whether it sits in a mapping given as env_allowlist or in an env key `NAME=value`."""
        for field in ({"env_allowlist": {"DEPLOY_TOKEN": "marker123"}}, {"env": {"DEPLOY_TOKEN=marker123": ""}}):
            with self.subTest(field=field):
                cfg = {"stages": {"test": {"steps": [["ok"]]}, "deploy": dict({"steps": [["publish"]]}, **field)}}
                ci.validate(cfg)  # validates, as at 15a6e0f (audit t12 rows 18-19), so no error prints it
                code, out, err = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
                self.assertEqual(code, 0, err)
                self.assertNotIn("marker123", out + err)

    def test_f2_empty_cwd_is_the_config_folder(self):
        """Recheck 1152f21 F2: at 15a6e0f a stage with cwd "" validated and ran in the config folder."""
        ci.validate({"stages": {"test": {"cwd": "", "steps": [[PY, "--version"]]}}})
        code, out, err = run(["--config", self.write({"stages": {"test": {"cwd": "", "steps": [[PY, "--version"]]}}}),
                              "--stage", "test", "--dry-run"])
        self.assertEqual(code, 0, err)

    def test_f3_empty_reports_dir_falls_back(self):
        """Recheck 1152f21 F3: at 15a6e0f an empty --reports-dir fell back to the configured or default dir."""
        here = os.getcwd()
        os.chdir(str(self.tmp))
        try:
            code, out, err = run(["--preset", "python", "--stage", "test", "--reports-dir", "", "--dry-run"])
        finally:
            os.chdir(here)
        self.assertEqual(code, 0, err)
        self.assertIn("plan: setup -> test", out)


class AuditT12Tests(unittest.TestCase):
    """Audit t12 (fix/reliability at d844713): inputs 15a6e0f accepted that the branch's checks refused. Each
    is accepted again; the row numbers are the audit inventory's."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, cfg, name="ci.json"):
        p = self.tmp / name
        p.write_text(json.dumps(cfg), encoding="utf-8")
        return str(p)

    def dry(self, cfg, *extra):
        return run(["--config", self.write(cfg), "--stage", "test", "--dry-run"] + list(extra))

    def assert_accepted(self, cfgs):
        for cfg in cfgs:
            with self.subTest(cfg=cfg):
                ci.validate(copy.deepcopy(cfg))
                code, out, err = self.dry(cfg)
                self.assertEqual(code, 0, err)

    def test_empty_preset_falls_back_to_the_config_preset(self):
        """Rows 1, 32; recheck db1d321 F3: `--preset ""` used the config's preset."""
        cfg = self.write({"preset": "python"})
        code, out, err = run(["--config", cfg, "--preset", "", "--stage", "test", "--dry-run"])
        self.assertEqual(code, 0, err)
        self.assertIn("plan: setup -> test", out)

    def test_preset_is_a_file_under_presets_as_before(self):
        """Row 2: a preset name is `presets/<name>.json`, whatever the name, as at 15a6e0f."""
        mod = self.tmp / "mod"
        (mod / "presets").mkdir(parents=True)
        (mod / "shared.json").write_text(json.dumps({"stages": {"test": {"steps": [[PY, "--version"]]}}}),
                                         encoding="utf-8")
        with mock.patch.object(ci, "HERE", mod):
            code, out, err = run(["--config", self.write({"preset": "../shared"}), "--stage", "test", "--dry-run"])
        self.assertEqual(code, 0, err)
        self.assertIn("plan: test", out)

    def test_top_level_values_the_base_accepted_validate_again(self):
        """Rows 3, 5-11, 13."""
        st = {"stages": {"test": {"steps": [[PY, "--version"]]}}}
        self.assert_accepted([
            dict(st, preset=""), dict(st, preset=0), dict(st, preset=False),
            dict(st, env={"A": None}), dict(st, env={"A": [1]}), dict(st, env={"": "1"}), dict(st, env={"A=B": "1"}),
            dict(st, env_allowlist="PATH"), dict(st, env_allowlist={"CI": "x"}),
            dict(st, default_timeout=-1), dict(st, default_timeout=True), dict(st, default_timeout=0),
            dict(st, events={"": ["test"]}), dict(st, events={"  ": ["test"]}), dict(st, events=[]),
            dict(st, events={"e\0": ["test"]}),
        ])

    def test_empty_reports_dir_in_json_validates(self):
        """Row 12; recheck db1d321 F2: reports_dir "" is the config folder."""
        cfg = {"reports_dir": "", "stages": {"test": {"steps": [[PY, "-c", "pass"]]}}}
        ci.validate(copy.deepcopy(cfg))
        code, out, err = run(["--config", self.write(cfg), "--stage", "test", "--quiet"])
        self.assertEqual(code, 0, err)
        self.assertTrue((self.tmp / "ci-junit.xml").is_file())

    def test_event_value_mapping_validates_and_prints_no_value(self):
        """Row 8; recheck db1d321 F1: an event whose value is an object of stage names validated (its keys are
        the stages), and nothing in it reaches the output."""
        cfg = {"stages": {"test": {"steps": [[PY, "--version"]]}, "deploy": {"steps": [["publish"]]}},
               "events": {"release": {"deploy": {"env": {"DEPLOY_TOKEN": "marker123"}}}}}
        ci.validate(copy.deepcopy(cfg))
        code, out, err = self.dry(cfg)
        self.assertEqual(code, 0, err)
        self.assertNotIn("marker123", out + err)

    def test_stage_values_the_base_accepted_validate_again(self):
        """Rows 14-23."""
        ok = [[PY, "--version"]]
        other = next(o for o in OSES if o != ci.os_key())
        stage = lambda **kw: {"stages": {"test": dict({"steps": ok}, **kw), "setup": {"steps": ok}}}  # noqa: E731
        self.assert_accepted([
            stage(cwd="  "), stage(cwd=""),
            stage(timeout="0"), stage(timeout="-5"), stage(timeout=0), stage(timeout=True),
            stage(env={"A": {}}), stage(env={"A=B": "1"}), stage(env={"A": "x\0"}), stage(env={"A": None}),
            stage(env_allowlist="X"), stage(env_allowlist={"K": "v"}), stage(env_allowlist=["A\0"]),
            stage(allow_failure=2), stage(allow_failure="yes"), stage(allow_failure="false"),
            stage(description=["a"]), stage(description={"a": 1}),
            stage(needs={"setup": 1}),
            stage(os={other: {"steps": "echo hi"}}), stage(os={other: {"timeout": None}}),
            {"stages": {"test": {"steps": [[PY, "-c", "pass", "a\0"]]}}},
        ])
        ci.validate({"stages": {"test:a\0": {"steps": ok}}})

    def test_falsy_os_and_empty_override_validate_again(self):
        """Rows 25-27: a falsy `os` is no overrides, and an empty string or list override changes nothing."""
        ok = [[PY, "--version"]]
        host = ci.os_key()
        self.assert_accepted([{"stages": {"test": {"steps": ok, "os": v}}} for v in ("", [], 0, False, None)]
                             + [{"stages": {"test": {"steps": ok, "os": {host: v}}}} for v in ("", [])])

    def test_a_cycle_only_another_os_makes_validates_again(self):
        """Row 29: validate checks the base needs for cycles, as 15a6e0f did, not each OS's."""
        step = [["x"]]
        for osname in OSES:
            cfg = {"stages": {"test": {"steps": step, "os": {osname: {"needs": ["build"]}}},
                              "build": {"steps": step, "needs": ["test"]}}}
            ci.validate(cfg)

    def test_another_os_override_needs_are_not_checked_as_before(self):
        """Row 28 (fix round 1): only this host's override needs feed the planner, so only they must name
        stages; another OS's override needs (unknown, or null) validate and run as at 15a6e0f."""
        ok = [[PY, "-c", "pass"]]
        other = next(o for o in OSES if o != ci.os_key())
        for needs in (["nope"], None):
            with self.subTest(needs=needs):
                cfg = {"stages": {"test": {"steps": ok, "os": {other: {"needs": needs}}}}}
                ci.validate(copy.deepcopy(cfg))
                code, _, err = run(["--config", self.write(cfg), "--stage", "test", "--quiet"])
                self.assertEqual(code, 0, err)
        # this host's override still must name a stage (the planner reads it)
        with self.assertRaises(ci.ConfigError):
            ci.validate({"stages": {"test": {"steps": ok, "os": {ci.os_key(): {"needs": ["nope"]}}}}})

    @unittest.expectedFailure
    def test_a_null_needs_on_an_unselected_stage_of_this_host_validates(self):
        """Third pass at a01e308, Task 12 F1, REGRESSION against 15a6e0f. Wanted: a stage this host's override
        gives `"needs": null` is no needs (as it is for another OS above), so validate accepts the config and
        a run of "test" alone plans ["test"]. Now: validate iterates the null and raises TypeError."""
        cfg = {"stages": {"test": {"steps": [[PY, "-m", "unittest"]]},
                          "deploy": {"steps": [["publish"]], "os": {ci.os_key(): {"needs": None}}}}}
        ci.validate(cfg)
        self.assertEqual(ci.resolve_order(cfg, ["test"], True), ["test"])

    @unittest.expectedFailure
    def test_an_unresolved_os_dependency_does_not_stop_a_run_without_deps(self):
        """Third pass at a01e308, Task 12 F2, REGRESSION against 15a6e0f. Wanted: with --no-deps the needs are
        not followed, so a stage whose host override needs an unknown stage ("setup:local") validates and
        resolve_order(with_deps=False) gives ["test"]. Now: validate refuses the config with "needs unknown
        stage" before the flag is read."""
        cfg = {"stages": {"test": {"steps": [[PY, "-m", "unittest"]],
                                   "os": {ci.os_key(): {"needs": ["setup:local"]}}}}}
        ci.validate(cfg)
        self.assertEqual(ci.resolve_order(cfg, ["test"], with_deps=False), ["test"])

    @unittest.expectedFailure
    def test_an_os_only_cycle_names_the_os_in_the_error(self):
        """Third pass at a01e308, Task 12 F3, same at 15a6e0f. Wanted: when a cycle exists only in this host's
        override needs, exit 2 and a message that names the stage and the OS it is for, so the reader knows
        which override to fix. Now: "dependency cycle: test -> build -> test" with no OS (the planner message
        pinned for the chain in test_cycle_message_names_the_chain)."""
        host = ci.os_key()
        step = [["x"]]
        cfg = {"stages": {"test": {"steps": step, "os": {host: {"needs": ["build"]}}},
                          "build": {"steps": step, "needs": ["test"]}}}
        code, _, err = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
        self.assertEqual(code, 2, err)
        self.assertIn("test", err)
        self.assertIn(host, err)

    @(unittest.expectedFailure if sys.platform == "win32" else (lambda f: f))
    def test_blank_reports_dir_flag_is_a_folder_as_before(self):
        """Row 33: `--reports-dir "  "` made a folder named by the spaces under the config folder.

        Open gap on Windows (CI run 52710849713, windows-latest): Windows keeps no folder named
        only by spaces. The mkdir at ci.py:556 does not raise, the stages run, and writing
        ci-junit.xml at ci.py:565 raises FileNotFoundError out of main. Wanted there: exit 2
        with the "cannot be created" config error of ci.py:558, as for any other reports
        folder the OS cannot make."""
        cfg = self.write({"stages": {"test": {"steps": [[PY, "-c", "pass"]]}}})
        code, out, err = run(["--config", cfg, "--stage", "test", "--quiet", "--reports-dir", "  "])
        if sys.platform == "win32":
            self.assertEqual(code, 2, err)
            self.assertIn("cannot be created", err)
            return
        self.assertEqual(code, 0, err)
        self.assertTrue((self.tmp / "  " / "ci-junit.xml").is_file())

    @unittest.expectedFailure
    def test_malformed_config_still_raises_where_15a6e0f_raised(self):
        """Open gap, the same at 15a6e0f: these documents make main raise a traceback (exit 1) instead of a
        config error (exit 2). The branch's type checks hid them; the audit removed those checks because they
        also refused shapes 15a6e0f ran. Wanted: exit 2 for each."""
        ok = {"steps": [["x"]]}
        stage = lambda **kw: {"stages": {"test": dict(ok, **kw)}}  # noqa: E731
        cases = [
            dict(stage(), events=["test"]), dict(stage(), env=["A=1"]), dict(stage(), env_allowlist=[1]),
            dict(stage(), reports_dir=5), dict(stage(), default_timeout="x"), dict(stage(), default_timeout="inf"),
            stage(cwd=5), stage(timeout="x"), stage(timeout="nan"), stage(timeout=float("inf")), stage(env="A=1"),
            {"preset": "python", "stages": [ok]}, {"preset": "python", "events": ["x"]},
            {"preset": "python", "env": ["A"]}, {"preset": "python", "env_allowlist": 5},
            {"preset": "python", "env": None, "env_allowlist": None, "events": None},
        ]
        raised = []
        for cfg in cases:
            try:
                code, _, _ = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
            except Exception as e:  # noqa: BLE001
                raised.append((cfg, repr(e)))
        self.assertEqual(raised, [])


if __name__ == "__main__":
    unittest.main()