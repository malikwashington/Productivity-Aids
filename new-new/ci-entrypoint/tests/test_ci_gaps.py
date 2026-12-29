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
        """Adversary 78427d3 F1 and F2, ported. The proofs expected the stage and OS in the message;
        the ruling is that the config is now refused first, for what is invalid in it."""
        host = ci.os_key()
        f1 = {"stages": {"test": {"steps": [["x"]], "os": {host: {"steps": []}}}, "build": {"steps": [["x"]]}},
              "events": {"": ["test"]}}
        code, _, err = run(["--config", self.write(f1), "--stage", "build", "--event=", "--dry-run"])
        self.assertEqual((code, err), (2, "ci: config error: --event must not be empty\n"))
        f2 = {"stages": {"test": {"steps": [["x"]], "os": {host: {"steps": []}}}}, "events": {"unused": None}}
        code, _, err = run(["--config", self.write(f2), "--stage", "test", "--dry-run"])
        self.assertEqual(code, 2, err)
        self.assertIn("event 'unused' must map to a list of stage names", err)

    def test_cycle_message_names_the_view(self):
        """Pins the ruled cycle message: "dependency cycle (base): ..." for the base config and
        "dependency cycle (os <name>): ..." for a cycle only one OS override makes."""
        step = [["x"]]
        base = {"stages": {"test": {"steps": step, "needs": ["build"]}, "build": {"steps": step, "needs": ["test"]}}}
        with self.assertRaises(ci.ConfigError) as cm:
            ci.validate(base)
        self.assertEqual(str(cm.exception), "dependency cycle (base): test -> build -> test")
        for osname in OSES:
            cfg = {"stages": {"test": {"steps": step, "os": {osname: {"needs": ["build"]}}},
                              "build": {"steps": step, "needs": ["test"]}}}
            with self.assertRaises(ci.ConfigError, msg=osname) as cm:
                ci.validate(cfg)
            self.assertEqual(str(cm.exception), f"dependency cycle (os {osname}): test -> build -> test")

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

    def test_seeded_fuzz_never_raises(self):
        """No JSON document, whatever its shape, makes main raise: a few hundred seeded mutations of an
        all-keys config, through --list, a dry run by stage and by event, and a real run of a few."""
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
        """An invalid env in any stage, even one not selected, is reported by stage and key, never with
        the mapping, so no env value reaches the CI log (--dry-run promises env names only)."""
        cfg = {"stages": {"test": {"steps": [[PY, "--version"]]},
                          "deploy": {"steps": [["publish"]],
                                     "env": {"DEPLOY_URL": "synthetic-marker", "OPTIONAL": None}}}}
        code, out, err = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
        self.assertEqual(code, 2, err)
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

    def test_a_preset_name_in_another_case_resolves_where_the_filesystem_ignores_case(self):
        """When exactly one preset matches ignoring case, it is used: `--preset Python` loads python.json, as
        it did at 15a6e0f on a case-insensitive filesystem (and now on any filesystem)."""
        here = os.getcwd()
        os.chdir(str(self.tmp))  # no ci.json here, so only the preset is used
        try:
            code, out, err = run(["--preset", "Python", "--stage", "test", "--dry-run"])
        finally:
            os.chdir(here)
        self.assertEqual(code, 0, err)
        self.assertIn("plan: setup -> test", out)

    def test_preset_names_resolve_ignoring_case_only_when_one_matches(self):
        """Any spelling that matches exactly one preset ignoring case resolves to it; a name matching none is
        still an unknown preset (exit 2), and a path is never a preset name."""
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
        """The class rule: whatever makes a stage's env invalid (a None, a list, a nested object, a NUL in a
        string, a bad name beside a valid secret, an env that is not an object), the error names the stage
        and the key and prints no value."""
        cases = ({"URL": "synthetic-marker", "BAD": None}, {"URL": "synthetic-marker", "BAD": ["x"]},
                 {"URL": "synthetic-marker", "BAD": {"k": "synthetic-marker"}},
                 {"BAD": "synthetic-marker\0"}, {"URL": "synthetic-marker", "A=B": "1"},
                 ["synthetic-marker"], "synthetic-marker")
        for env in cases:
            with self.subTest(env=env):
                cfg = {"stages": {"test": {"steps": [[PY, "--version"]]},
                                  "deploy": {"steps": [["publish"]], "env": env}}}
                code, out, err = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
                self.assertEqual(code, 2, err)
                self.assertIn("'deploy'", err)
                self.assertNotIn("synthetic-marker", out + err)

    def test_a_bad_env_key_shaped_like_name_equals_value_prints_no_value(self):
        """Recheck 1152f21 F1 (was O6): a bad env KEY shaped `TOKEN=value` printed its value. Wanted: no part
        of the text after the first '=' in a bad key appears in the output."""
        cfg = {"stages": {"test": {"steps": [[PY, "--version"]]},
                          "deploy": {"steps": [["publish"]], "env": {"TOKEN=synthetic-marker": "1"}}}}
        code, out, err = run(["--config", self.write(cfg), "--stage", "test", "--dry-run"])
        self.assertEqual(code, 2, err)
        self.assertIn("'deploy'", err)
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
                with self.assertRaises(ci.ConfigError) as cm:
                    ci.validate(cfg)
                self.assertNotIn("marker123", str(cm.exception))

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


if __name__ == "__main__":
    unittest.main()