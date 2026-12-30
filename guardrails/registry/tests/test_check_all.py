import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

import check_all  # noqa: E402


def run_cli(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = check_all.main(list(args))
    return code, out.getvalue()


class CheckAllTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def module(self, rel, name, test_body=None):
        folder = self.root / rel
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "module.json").write_text(json.dumps({"name": name}), encoding="utf-8")
        if test_body:
            (folder / "tests").mkdir()
            (folder / "tests" / "test_it.py").write_text(test_body, encoding="utf-8")
        return folder

    def write_registry(self, modules):
        (self.root / "registry.json").write_text(json.dumps({"version": 1, "modules": modules}), encoding="utf-8")

    def test_stale_registry_fails_check_all(self):
        self.module("alpha", "alpha")
        self.write_registry({})
        code, out = run_cli("--root", str(self.root), "--only", "registry")
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)

    def test_skip_counts_as_failure_with_flag(self):
        self.module("alpha", "alpha", (
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_passes(self):\n        pass\n"
            "    def test_skips(self):\n        self.skipTest('not here')\n"))
        self.write_registry({"alpha": {"path": "alpha", "exports": {}, "depends_on": [],
                                       "optional_depends_on": []}})
        code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out)
        code, out = run_cli("--root", str(self.root), "--only", "tests", "--fail-on-skip")
        self.assertEqual(code, 1, out)
        self.assertIn("tests 1", out)

    LEAKY = ("import unittest\n"
             "class T(unittest.TestCase):\n"
             "    def test_leaks(self):\n        f = open(__file__)\n        self.assertTrue(f)\n")
    CLEAN = "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n"

    def entry(self, rel):
        return {"path": rel, "exports": {}, "depends_on": [], "optional_depends_on": []}

    def listed(self, body, line="alpha  # reason"):
        self.module("alpha", "alpha", body)
        self.write_registry({"alpha": self.entry("alpha")})
        f = self.root / "guardrails" / "registry"
        f.mkdir(parents=True)
        (f / "known-resource-leaks.txt").write_text(line + "\n", encoding="utf-8")

    def test_unlisted_leak_fails(self):
        self.module("alpha", "alpha", self.LEAKY)
        self.write_registry({"alpha": self.entry("alpha")})
        code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 1, out)

    def test_listed_leak_warns_not_fails(self):
        self.listed(self.LEAKY)
        code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out)
        self.assertIn("known leak: alpha", out)

    def test_listed_module_that_no_longer_leaks_is_a_finding(self):
        self.listed(self.CLEAN)
        with mock.patch.object(check_all, "STRICT_LEAKS", True):
            code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 1, out)
        self.assertIn("remove alpha from known-resource-leaks.txt", out)

    def test_no_longer_leaking_is_not_enforced_before_3_10(self):
        # I7: 3.9 raises fewer ResourceWarnings, so a listed module can run clean there and still leak
        self.listed(self.CLEAN)
        with mock.patch.object(check_all, "STRICT_LEAKS", False):
            code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out)
        self.assertIn("known leak: alpha", out)
        self.assertEqual(check_all.STRICT_LEAKS, sys.version_info >= (3, 10))

    def test_unknown_name_in_leak_list_is_exit_2(self):
        self.listed(self.CLEAN, "nosuch  # reason")
        with contextlib.redirect_stderr(io.StringIO()):
            code, _ = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 2)

    def test_all_skipped_suite_counts_as_skips(self):
        self.module("alpha", "alpha", (
            "import unittest\nclass T(unittest.TestCase):\n"
            "    def test_skips(self):\n        self.skipTest('x')\n"))
        self.write_registry({"alpha": self.entry("alpha")})
        code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out)
        self.assertIn("tests 1", out)
        code, _ = run_cli("--root", str(self.root), "--only", "tests", "--fail-on-skip")
        self.assertEqual(code, 1)

    def test_tools_are_found_by_registry_name(self):
        modules = json.loads((REPO_ROOT / "registry.json").read_text(encoding="utf-8"))["modules"]
        for name, rel in ((check_all.RUNNER, "run_all.py"), ("devtools", "run_tests.py"),
                          ("markdown-checks", "check-body-links.py"), ("registry", "path_lint.py")):
            self.assertEqual(check_all.tool(name, rel), REPO_ROOT / modules[name]["path"] / rel)
            self.assertTrue(check_all.tool(name, rel).is_file())
        with self.assertRaises(SystemExit):
            check_all.tool("no-such-module", "x.py")

    def test_integration_suite_is_not_run_twice(self):
        self.module(check_all.RUNNER, check_all.RUNNER, self.CLEAN)
        self.module("alpha", "alpha", self.CLEAN)
        self.write_registry({check_all.RUNNER: self.entry(check_all.RUNNER), "alpha": self.entry("alpha")})
        code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out)
        self.assertIn("tests: alpha", out)
        self.assertNotIn("tests: " + check_all.RUNNER, out)

    def test_tests_step_skips_the_runner_by_its_registry_name_not_by_the_step_name(self):
        # RUNNER is the runner's registry name; "integration" is only the step's name, so a module that happens
        # to be called "integration" is an ordinary suite once the runner has another name
        self.module("runner-home", "runner-home", self.CLEAN)
        self.module("integration", "integration", self.CLEAN)
        self.write_registry({"runner-home": self.entry("runner-home"), "integration": self.entry("integration")})
        with mock.patch.object(check_all, "RUNNER", "runner-home"):
            code, out = run_cli("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out)
        self.assertIn("tests: integration", out)
        self.assertNotIn("tests: runner-home", out)



def run_cli_both(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = check_all.main(list(args))
    return code, out.getvalue(), err.getvalue()


def profile(steps=("tests",), suites="*"):
    return {"os": "ubuntu-latest", "python": ["3.14"], "pip": [], "steps": list(steps), "suites": suites}


class ProfileTests(unittest.TestCase):
    PASS_AND_SKIP = ("import unittest\nclass T(unittest.TestCase):\n"
                     "    def test_passes(self):\n        pass\n"
                     "    def test_skips(self):\n        self.skipTest(%r)\n")
    CLEAN = "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n"
    ONLY_SKIPS = ("import unittest\nclass T(unittest.TestCase):\n"
                  "    def test_skips(self):\n        self.skipTest('not here')\n")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.modules = {}
        self.profiles_file = self.root / "profiles.json"
        self.allow_file = self.root / "allowed.txt"
        self.allow("")

    def module(self, name, body):
        folder = self.root / name
        (folder / "tests").mkdir(parents=True)
        (folder / "module.json").write_text(json.dumps({"name": name}), encoding="utf-8")
        (folder / "tests" / "test_it.py").write_text(body, encoding="utf-8")
        self.modules[name] = {"path": name, "exports": {}, "depends_on": [], "optional_depends_on": []}
        (self.root / "registry.json").write_text(json.dumps({"version": 1, "modules": self.modules}),
                                                 encoding="utf-8")

    def profiles(self, **named):
        self.profiles_file.write_text(json.dumps({"profiles": named, "commands": {}}), encoding="utf-8")

    def allow(self, text):
        self.allow_file.write_text(text, encoding="utf-8")

    def cli(self, name="p", *extra):
        return run_cli_both("--root", str(self.root), "--profile", name, "--profiles", str(self.profiles_file),
                            "--allowed-skips", str(self.allow_file), *extra)

    def test_profile_runs_only_its_suites(self):
        self.module("a", self.CLEAN)
        self.module("b", self.CLEAN)
        self.profiles(p=profile(suites=["a"]))
        code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)
        self.assertIn("tests: a", out)
        self.assertNotIn("tests: b", out)

    def test_profile_with_unknown_suite_is_exit_2(self):
        self.module("a", self.CLEAN)
        self.profiles(p=profile(suites=["nope"]))
        code, out, err = self.cli()
        self.assertEqual(code, 2, out + err)
        self.assertIn("nope", err)

    def test_profile_suite_without_tests_folder_is_exit_2(self):
        self.module("a", self.CLEAN)
        (self.root / "c").mkdir()
        self.modules["c"] = dict(self.modules["a"], path="c")
        (self.root / "registry.json").write_text(json.dumps({"version": 1, "modules": self.modules}),
                                                 encoding="utf-8")
        self.profiles(p=profile(suites=["a", "c"]))
        code, out, err = self.cli()
        self.assertEqual(code, 2, out + err)
        self.assertIn("c", err)

    def test_unknown_profile_is_exit_2(self):
        self.module("a", self.CLEAN)
        self.profiles(p=profile())
        code, out, err = self.cli("q")
        self.assertEqual(code, 2, out + err)
        self.assertIn("q", err)

    def test_malformed_profiles_file_is_exit_2(self):
        self.module("a", self.CLEAN)
        for doc in ("{", "[]", '{"profiles": {}}', json.dumps({"profiles": {"p": {"steps": ["tests"]}}, "commands": {}}),
                    json.dumps({"profiles": {"p": dict(profile(), steps=["nope"])}, "commands": {}}),
                    json.dumps({"profiles": {"p": dict(profile(), suites=[])}, "commands": {}}),
                    json.dumps({"profiles": {"p": dict(profile(), python="3.14")}, "commands": {}}),
                    json.dumps({"profiles": {"p": dict(profile(), extra=1)}, "commands": {}}),
                    json.dumps({"profiles": {"p": profile()}, "commands": {"c": {"os": "x"}}})):
            with self.subTest(doc=doc):
                self.profiles_file.write_text(doc, encoding="utf-8")
                code, out, err = self.cli()
                self.assertEqual(code, 2, out + err)

    def test_suite_list_without_tests_step_is_exit_2(self):
        """A profile that names suites but never runs them would exempt them in every other job."""
        self.module("a", self.ONLY_SKIPS)
        self.profiles(core=profile(), p=profile(steps=["links"], suites=["a"]))
        for name in ("core", "p"):
            with self.subTest(profile=name):
                code, out, err = self.cli(name)
                self.assertEqual(code, 2, out + err)
                self.assertIn('needs the "tests" step', err)

    def test_unlisted_skip_fails_under_profile(self):
        self.module("a", self.PASS_AND_SKIP % "not here")
        self.profiles(p=profile())
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)
        line = [l for l in out.splitlines() if "not here" in l and "test_skips" in l]
        self.assertTrue(line, out)
        self.assertRegex(line[0], r": a  \S*\.T\.test_skips  not here$")

    def test_allowed_skip_passes_under_profile(self):
        self.module("a", self.PASS_AND_SKIP % "not here")
        self.profiles(p=profile())
        self.allow("p | a | not here | fixture\n")
        code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)

    def test_fail_on_skip_with_profile_lets_allowed_skips_pass(self):
        self.module("a", self.PASS_AND_SKIP % "not here")
        self.profiles(p=profile())
        self.allow("p | a | not here | fixture\n")
        code, out, err = self.cli("p", "--fail-on-skip")
        self.assertEqual(code, 0, out + err)

    def test_prefix_reason_matches(self):
        self.module("a", self.PASS_AND_SKIP % "needs openpyxl")
        self.profiles(p=profile())
        self.allow("p | a | needs * | fixture\n")
        code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)
        self.allow("p | a | needs | fixture\n")
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)

    def test_reason_with_newline_tab_pipe_and_hash(self):
        self.module("a", self.PASS_AND_SKIP % "needs\tthe\nthing | or # not")
        self.profiles(p=profile())
        self.allow("p | a | needs the thing * | listed by its stable start  # the rest has | and #\n")
        code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)

    def test_star_profile_allows_in_every_profile(self):
        self.module("a", self.PASS_AND_SKIP % "not here")
        self.profiles(p=profile())
        self.allow("* | a | not here | never runs in CI: fixture\n")
        code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)

    def test_entry_for_another_profile_does_not_allow(self):
        self.module("a", self.PASS_AND_SKIP % "not here")
        self.profiles(p=profile(), q=profile())
        self.allow("q | a | not here | fixture\n")
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)

    def test_allowed_skip_that_did_not_happen_fails_under_profile(self):
        self.module("a", self.CLEAN)
        self.profiles(p=profile())
        self.allow("p | a | gone | fixture\n")
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)
        self.assertIn("remove from allowed-skips.txt: p | a | gone | fixture", out)
        self.allow("* | a | gone | never runs in CI: fixture\n")
        code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)

    def test_entry_for_a_suite_whose_tests_folder_is_gone_is_stale(self):
        # adversary F3 at 6795aa8: the whole tests step ran, but `a` has no tests/ folder, so no row
        self.module("a", self.CLEAN)
        self.module("b", self.CLEAN)
        (self.root / "a" / "tests").rename(self.root / "a" / "old_tests")
        self.profiles(p=profile())
        self.allow("p | a | needs node | optional runtime\n")
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)
        self.assertIn("remove from allowed-skips.txt: p | a | needs node | optional runtime", out)

    def test_entry_for_a_suite_that_did_not_run_is_not_stale(self):
        # --only leaves the tests step out, so nothing could have matched
        self.module("a", self.CLEAN)
        self.profiles(p=profile(steps=["tests", "registry"]))
        self.allow("p | a | gone | fixture\n")
        with mock.patch.object(check_all, "simple_step", lambda step, cmd, root, timeout=None: check_all.Result(step, True)):
            code, out, err = self.cli("p", "--only", "registry")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("tests: a", out)

    def test_only_naming_no_step_of_the_profile_is_exit_2(self):
        self.module("a", self.CLEAN)
        self.profiles(p=profile())
        code, out, err = self.cli("p", "--only", "registry")
        self.assertEqual(code, 2, out + err)

    def test_listed_suite_whose_tests_folder_vanishes_fails(self):
        # the folder is checked before the run and can be gone by the time the suite would run
        self.module("a", self.CLEAN)
        results = check_all.tests_step(self.root, ["a"])
        self.assertTrue(results[0].ok, results)
        (self.root / "a" / "tests" / "test_it.py").unlink()
        (self.root / "a" / "tests").rmdir()
        results = check_all.tests_step(self.root, ["a"])
        self.assertEqual([(r.step, r.ok) for r in results], [("tests: a", False)])

    def test_profile_suite_with_nothing_executed_fails(self):
        self.module("a", self.ONLY_SKIPS)
        self.profiles(p=profile(suites=["a"]))
        self.allow("p | a | not here | fixture\n")
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)
        self.assertTrue([l for l in out.splitlines() if "no test executed" in l and "a" in l], out)

    def test_star_profile_suite_with_nothing_executed_fails(self):
        # adversary F1 at 8f84ede: every test skipped for an allowed reason, and no other profile names the suite
        self.module("a", self.ONLY_SKIPS)
        self.profiles(p=profile())
        self.allow("p | a | not here | fixture\n")
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)
        self.assertTrue([l for l in out.splitlines() if "no test executed" in l and " a " in l], out)

    def test_star_profile_leaves_a_suite_named_by_another_profile_to_that_job(self):
        self.module("a", self.ONLY_SKIPS)
        self.profiles(p=profile(), q=profile(suites=["a"]))
        self.allow("p | a | not here | q runs it with what it needs\n")
        code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)
        code, out, err = self.cli("q")
        self.assertEqual(code, 1, out + err)     # where it is named, it must execute

    def test_empty_or_blank_profile_is_exit_2(self):
        # adversary F3 at 8f84ede: --profile "" ran with no profile enforcement and exited 0
        self.module("a", self.PASS_AND_SKIP % "not here")
        self.profiles(p=profile())
        for name in ("", "  "):
            with self.subTest(name=name):
                code, out, err = self.cli(name)
                self.assertEqual(code, 2, out + err)
                code, out, err = run_cli_both("--root", str(self.root), "--profile", name, "--only", "tests")
                self.assertEqual(code, 2, out + err)
        code, out, err = run_cli_both("--root", str(self.root), "--profile", "p", "--profiles", "",
                                      "--allowed-skips", str(self.allow_file))
        self.assertEqual(code, 2, out + err)
        code, out, err = run_cli_both("--root", str(self.root), "--profile", "p", "--allowed-skips", "",
                                      "--profiles", str(self.profiles_file))
        self.assertEqual(code, 2, out + err)

    def test_malformed_allowlist_line_is_exit_2(self):
        self.module("a", self.PASS_AND_SKIP % "not here")
        self.profiles(p=profile())
        for text in ("p | a | not here\n", "p | a | not here |  \n", "p | a | not here | x | y\n",
                     "p | a | * | everything\n", "nope | a | not here | x\n", "p | zzz | not here | x\n"):
            with self.subTest(text=text):
                self.allow(text)
                code, out, err = self.cli()
                self.assertEqual(code, 2, out + err)
                self.assertIn(text.strip(), err)

    def test_missing_allowlist_is_exit_2(self):
        self.module("a", self.CLEAN)
        self.profiles(p=profile())
        self.allow_file.unlink()
        code, out, err = self.cli()
        self.assertEqual(code, 2, out + err)

    def test_files_default_to_the_registry_module_folder(self):
        self.module("a", self.PASS_AND_SKIP % "not here")
        folder = self.root / "guardrails" / "registry"
        folder.mkdir(parents=True)
        (folder / "ci-profiles.json").write_text(json.dumps({"profiles": {"p": profile()}, "commands": {}}),
                                                 encoding="utf-8")
        (folder / "allowed-skips.txt").write_text("p | a | not here | fixture\n", encoding="utf-8")
        code, out, err = run_cli_both("--root", str(self.root), "--profile", "p")
        self.assertEqual(code, 0, out + err)

    def test_files_need_profile(self):
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
            check_all.main(["--root", str(self.root), "--profiles", str(self.profiles_file)])
        self.assertEqual(cm.exception.code, 2)

    # The integration step, with a stub run_all.py in place of the real one.
    def stub_run_all(self, *lines):
        stub = self.root / "stub_run_all.py"
        stub.write_text("import sys\nfor line in %r:\n    print(line)\n" % (list(lines),), encoding="utf-8")
        real = check_all.tool
        patcher = mock.patch.object(check_all, "tool", lambda name, rel: stub if name == check_all.RUNNER else real(name, rel))
        patcher.start()
        self.addCleanup(patcher.stop)

    def integration_root(self):
        self.module(check_all.RUNNER, self.CLEAN)
        self.profiles(p=profile(steps=["integration"]))

    def test_integration_step_runs_the_runner_registered_under_runner(self):
        self.module("runner-home", self.CLEAN)
        self.profiles(p=profile(steps=["integration"]))
        asked = []
        stub = self.root / "stub_run_all.py"
        stub.write_text("print('SKIPS python=0'); print('TOTAL  3 0 0 0.1')\n", encoding="utf-8")

        def fake_tool(name, rel):
            asked.append((name, rel))
            return stub
        with mock.patch.object(check_all, "RUNNER", "runner-home"), mock.patch.object(check_all, "tool", fake_tool):
            code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)
        self.assertEqual([n for n, rel in asked if rel == "run_all.py"], ["runner-home"])
        self.assertIn("integration", out)

    def test_profile_listing_the_runner_among_its_suites_is_refused(self):
        self.module("runner-home", self.CLEAN)
        self.profiles(p=profile(suites=["runner-home"]))
        with mock.patch.object(check_all, "RUNNER", "runner-home"):
            code, out, err = self.cli()
        self.assertEqual(code, 2, out + err)
        self.assertIn("runner-home", err)

    def test_star_profile_leaves_the_runner_out_by_its_registry_name(self):
        # "integration" is only the step's name here; the module of that name is an ordinary suite
        for name in ("runner-home", "integration", "alpha"):
            self.module(name, self.CLEAN)
        self.profiles(p=profile())
        asked = []
        real = check_all.judge

        def spy(results, name, profiles, allowed, asked_suites=()):
            asked.extend(asked_suites)
            return real(results, name, profiles, allowed, asked_suites)
        with mock.patch.object(check_all, "RUNNER", "runner-home"), mock.patch.object(check_all, "judge", spy):
            code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(sorted(asked), ["alpha", "integration"])
        self.assertIn("tests: integration", out)
        self.assertIn("tests: alpha", out)
        self.assertNotIn("tests: runner-home", out)

    def test_integration_skips_are_checked(self):
        self.integration_root()
        self.stub_run_all("ok   x   3 passed   0 failed   1 skipped", "SKIP _integration\tt.T.test_x\tneeds node",
                          "SKIPS python=1", "TOTAL  3 0 1 0.1")
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)
        self.assertTrue([l for l in out.splitlines() if "integration" in l and "t.T.test_x" in l
                         and "needs node" in l], out)
        self.allow("p | integration | needs node | no node on this runner\n")
        code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)

    def test_integration_skip_of_any_module_is_matched_under_integration(self):
        self.integration_root()
        self.module("redact", self.CLEAN)
        self.stub_run_all("SKIP redact\tt.T.test_x\tneeds node", "SKIPS python=1", "TOTAL  3 0 1 0.1")
        self.allow("* | redact | needs node | not the suite the integration step reports under\n")
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)
        self.allow("p | integration | needs node | fixture\n")
        code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)

    def test_integration_fails_when_skip_lines_and_count_differ(self):
        self.integration_root()
        self.allow("p | integration | needs node | fixture\n")
        self.stub_run_all("SKIP _integration\tt.T.test_x\tneeds node", "SKIP _integration\tt.T.test_y\tneeds node",
                          "SKIPS python=1", "TOTAL  3 0 1 0.1")
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)
        self.assertIn("integration: 1 skipped, 2 reasons read", out)

    def test_integration_fails_without_the_skips_count_line(self):
        self.integration_root()
        self.allow("p | integration | needs node | fixture\n")
        self.stub_run_all("SKIP _integration\tt.T.test_x\tneeds node", "TOTAL  3 0 1 0.1")
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)
        self.assertIn("integration: ", out)
        self.assertIn("1 reasons read", out)

    def test_node_skip_lines_are_checked_and_not_counted_as_python(self):
        self.integration_root()
        self.stub_run_all("SKIP example\t(node) live export\tneeds API token", "SKIP example\t(node)\tnode: reason not read",
                          "SKIPS python=0", "TOTAL  3 0 2 0.1")
        code, out, err = self.cli()
        self.assertEqual(code, 1, out + err)
        self.assertTrue([l for l in out.splitlines() if "live export" in l and "needs API token" in l], out)
        self.assertTrue([l for l in out.splitlines() if "node: reason not read" in l], out)
        self.assertNotIn("reasons read", out)       # the count line matched: 0 Python skips
        self.allow("p | integration | needs API token | fixture\np | integration | node: reason not read | fixture\n")
        code, out, err = self.cli()
        self.assertEqual(code, 0, out + err)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_real_run_all_reports_an_unallowed_node_skip(self):
        # adversary F2 at 8f84ede, as its proof: a forge module's node test skips, run through the real run_all.py
        root = self.root / "f2"
        root.mkdir()
        shutil.copy(REPO_ROOT / "check_all.py", root)
        for name in ("registry", check_all.RUNNER, "golden-run", "example"):
            (root / name).mkdir()
            manifest = {"name": name}
            if name == "example":
                manifest.update({"forge": True, "tests": "python -m unittest discover -s tests"})
            (root / name / "module.json").write_text(json.dumps(manifest), encoding="utf-8")
        for filename in ("run_all.py", "_kitpath.py"):
            shutil.copy(REPO_ROOT / "new-new" / "_integration" / filename, root / check_all.RUNNER)
        (root / "example" / "tests").mkdir()
        (root / "example" / "tests" / "test_basic.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_basic(self): pass\n", encoding="utf-8")
        (root / "example" / "export.test.js").write_text(
            "const test = require('node:test');\ntest('status', () => {});\n"
            "test('live export', {skip: 'needs API token'}, () => {});\n", encoding="utf-8")
        subprocess.run([sys.executable, "-B", str(REPO_ROOT / "guardrails" / "registry" / "build_registry.py"),
                        "--root", str(root), "--write"], check=True, capture_output=True)
        (root / "registry" / "ci-profiles.json").write_text(json.dumps({"profiles": {"p": dict(
            profile(steps=["integration"]))}, "commands": {}}), encoding="utf-8")
        (root / "registry" / "allowed-skips.txt").write_text("", encoding="utf-8")
        p = subprocess.run([sys.executable, "-B", str(root / "check_all.py"), "--profile", "p"],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("live export", p.stdout)
        self.assertIn("needs API token", p.stdout)

    def test_no_profile_prints_skips_by_reason_and_keeps_exit(self):
        self.module("a", self.PASS_AND_SKIP % "not\there")
        code, out, err = run_cli_both("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out + err)
        self.assertIn("skips by reason", out)
        self.assertIn("a: 1 x not here", out)
        code, out, err = run_cli_both("--root", str(self.root), "--only", "tests", "--fail-on-skip")
        self.assertEqual(code, 1, out + err)

    def test_reason_outside_the_console_code_page_is_printed_escaped(self):
        """Windows runners write redirected output in cp1252; a reason it cannot encode must not crash."""
        self.module("a", self.PASS_AND_SKIP % "needs \u2192 \u65e5\u672c")
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        p = subprocess.run([sys.executable, "-B", str(REPO_ROOT / "check_all.py"), "--root", str(self.root),
                            "--only", "tests"], capture_output=True, env=env, timeout=300)
        out = p.stdout.decode("cp1252")
        self.assertEqual(p.returncode, 0, out + p.stderr.decode("cp1252", "replace"))
        self.assertIn("a: 1 x needs \\u2192 \\u65e5\\u672c", out)

    def test_known_leak_rerun_does_not_count_skips_twice(self):
        self.module("a", self.PASS_AND_SKIP % "not here" + "    def test_leaks(self):\n        self.f = open(__file__)\n")
        folder = self.root / "guardrails" / "registry"
        folder.mkdir(parents=True)
        (folder / "known-resource-leaks.txt").write_text("a  # reason\n", encoding="utf-8")
        with mock.patch.object(check_all, "STRICT_LEAKS", True):
            code, out, err = run_cli_both("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out + err)
        self.assertIn("known leak: a", out)     # so the suite did run twice
        self.assertIn("a: 1 x not here", out)


class TimeoutTests(unittest.TestCase):
    CLEAN = "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n"
    # Starts a detached grandchild that holds this suite's stdout open for up to 120 s (its own hard
    # stop) and writes its pid to a file, then returns: the run_tests process ends, the pipe does not.
    HOLDS_THE_PIPE = (
        "import os, sys, time, unittest\n"
        "PIDFILE = %r\n"
        "CODE = 'import os, time\\nopen(%%r, \"w\").write(str(os.getpid()))\\ntime.sleep(120)' %% PIDFILE\n"
        "class T(unittest.TestCase):\n"
        "    def test_holds_the_pipe(self):\n"
        "        os.spawnl(os.P_NOWAIT, sys.executable, sys.executable, '-c', CODE)\n"
        "        for _ in range(100):\n"
        "            if os.path.exists(PIDFILE) and open(PIDFILE).read():\n"
        "                break\n"
        "            time.sleep(0.1)\n")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.modules = {}

    def module(self, name, body):
        folder = self.root / name
        (folder / "tests").mkdir(parents=True)
        (folder / "module.json").write_text(json.dumps({"name": name}), encoding="utf-8")
        (folder / "tests" / "test_it.py").write_text(body, encoding="utf-8")
        self.modules[name] = {"path": name, "exports": {}, "depends_on": [], "optional_depends_on": []}
        (self.root / "registry.json").write_text(
            json.dumps({"version": 1, "modules": self.modules}), encoding="utf-8")

    def usage_error(self, *args):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            check_all.main(list(args))
        self.assertEqual(raised.exception.code, 2)
        return err.getvalue()

    def test_a_normal_suite_passes_under_a_timeout(self):
        self.module("a", self.CLEAN)
        code, out, err = run_cli_both("--root", str(self.root), "--only", "tests", "--suite-timeout", "5")
        self.assertEqual(code, 0, out + err)

    def test_the_timeout_is_not_a_usage_error_when_fractional(self):
        self.assertEqual(check_all.seconds("0.5"), 0.5)

    def test_zero_negative_and_non_numeric_timeouts_are_exit_2(self):
        for bad in ("0", "-3", "x", "", " ", "nan", "inf"):
            with self.subTest(bad=bad):
                self.assertIn("--suite-timeout", self.usage_error("--suite-timeout", bad))

    @unittest.skipIf(sys.platform == "win32", "checks the pid with a POSIX signal")
    def test_a_suite_that_leaves_a_process_holding_the_pipe_times_out_and_is_cleaned_up(self):
        pidfile = self.root / "grandchild.pid"
        self.module("hang", self.HOLDS_THE_PIPE % str(pidfile))
        self.module("fine", self.CLEAN)

        def stop_grandchild():          # if check_all is broken, do not leave it for the 120 s stop
            try:
                os.kill(int(pidfile.read_text()), 9)
            except (OSError, ValueError):
                pass
        self.addCleanup(stop_grandchild)
        began = time.monotonic()
        code, out, err = run_cli_both("--root", str(self.root), "--only", "tests", "--suite-timeout", "5")
        self.assertLess(time.monotonic() - began, 60)
        self.assertEqual(code, 1, out + err)
        self.assertRegex(out, r"tests: hang\s+FAIL")
        self.assertRegex(out, r"tests: fine\s+ok")
        # run_tests.py ended (and removed current-test.txt); its grandchild kept the pipe open.
        self.assertIn("timed out after 5 s; the run had finished", out)
        self.assertIn("[1/2] tests: fine: started", err)
        self.assertRegex(err, r"tests: hang: FAIL \(\d")
        pid = int(pidfile.read_text())
        for _ in range(50):             # the kill is sent; init may take a moment to reap it
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            self.fail("the grandchild %d is still running" % pid)

    def test_a_suite_that_hangs_in_a_test_names_that_test(self):
        self.module("hang", "import time, unittest\nclass T(unittest.TestCase):\n"
                            "    def test_a(self):\n        pass\n"
                            "    def test_b_sleeps(self):\n        time.sleep(60)\n")
        code, out, err = run_cli_both("--root", str(self.root), "--only", "tests", "--suite-timeout", "3")
        self.assertEqual(code, 1, out + err)
        # The module's tests/ has no __init__.py, so ids are relative to tests/ itself.
        self.assertIn("timed out after 3 s in test_it.T.test_b_sleeps", out)

    def test_a_suite_that_hangs_before_any_test_says_none_had_started(self):
        self.module("hang", "import time, unittest\ntime.sleep(60)\n" + self.CLEAN)
        code, out, err = run_cli_both("--root", str(self.root), "--only", "tests", "--suite-timeout", "3")
        self.assertEqual(code, 1, out + err)
        self.assertIn("timed out after 3 s; no test had started", out)

    def test_running_test_reads_one_line_and_treats_an_empty_file_as_none(self):
        audit = self.root / "audit"
        audit.mkdir()
        self.assertEqual(check_all.running_test(audit), "; no test had started")
        (audit / "current-test.txt").write_text("", encoding="utf-8")
        self.assertEqual(check_all.running_test(audit), "; no test had started")
        (audit / "current-test.txt").write_text("a.T.test_x\tline\nmore\n", encoding="utf-8")
        self.assertEqual(check_all.running_test(audit), " in a.T.test_x line more")

    def test_progress_lines_name_each_suite_before_and_after_it_runs(self):
        self.module("a", self.CLEAN)
        self.module("b", self.CLEAN)
        code, out, err = run_cli_both("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 0, out + err)
        lines = err.splitlines()
        self.assertEqual(len(lines), 4, err)
        self.assertEqual(lines[0], "[1/2] tests: a: started")
        self.assertRegex(lines[1], r"^\[1/2\] tests: a: ok \(\d+\.\d s\)$")
        self.assertEqual(lines[2], "[2/2] tests: b: started")
        self.assertRegex(lines[3], r"^\[2/2\] tests: b: ok \(\d+\.\d s\)$")
        self.assertNotIn("started", out)    # the table on stdout is unchanged

    def test_a_failing_step_is_marked_fail_in_the_progress_line(self):
        self.module("a", "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.fail('no')\n")
        code, _, err = run_cli_both("--root", str(self.root), "--only", "tests")
        self.assertEqual(code, 1)
        self.assertRegex(err, r"\[1/1\] tests: a: FAIL \(")

    def test_run_kills_a_child_that_ignores_nothing_and_reports_its_output(self):
        done = check_all.run([sys.executable, "-c", "import time; print('partial', flush=True); time.sleep(60)"],
                             self.root, timeout=2)
        self.assertTrue(done.timed_out)
        self.assertIn("partial", done.stdout)
        self.assertTrue(check_all.detail_of(done).startswith("timed out after 2 s\npartial"))


class AllowlistApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_load_profiles_and_read_allowed_skips(self):
        f = self.dir / "p.json"
        f.write_text(json.dumps({"profiles": {"p": profile()}, "commands": {
            "c": {"os": "ubuntu-latest", "node": "22", "run": ["true"]}}}), encoding="utf-8")
        doc = check_all.load_profiles(f)
        self.assertEqual(list(doc["profiles"]), ["p"])
        a = self.dir / "a.txt"
        a.write_text("# comment\n\np | a | x* | why  # trailing\n", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()):
            entries = check_all.read_allowed_skips(a, doc["profiles"], {"a": {"path": "a"}})
        self.assertEqual([(e.profile, e.suite, e.reason, e.why) for e in entries], [("p", "a", "x*", "why")])
        self.assertTrue(entries[0].allows("xyz"))
        with self.assertRaises(ValueError):
            f.write_text("{}", encoding="utf-8")
            check_all.load_profiles(f)

    def test_the_committed_leak_list_is_empty(self):
        registry = json.loads((REPO_ROOT / "registry.json").read_text(encoding="utf-8"))["modules"]
        self.assertEqual(check_all.read_known_leaks(REPO_ROOT, registry), {})

    def test_read_allowed_skips_returns_none_on_unknown_suite(self):
        a = self.dir / "a.txt"
        a.write_text("p | b | x | why\n", encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(check_all.read_allowed_skips(a, {"p": profile()}, {"a": {"path": "a"}}))
        self.assertIn("p | b | x | why", err.getvalue())

    def test_allowed_skips_accept_the_integration_step_without_a_module_of_that_name(self):
        # "integration" in the suite field is the step's name; the runner may be registered as anything
        a = self.dir / "a.txt"
        a.write_text("* | integration | x | why\n", encoding="utf-8")
        reg = {"a": {"path": "a"}, "runner-home": {"path": "r"}}
        self.assertNotIn("integration", reg)
        self.assertIsNotNone(check_all.read_allowed_skips(a, {"p": profile(steps=["integration"])}, reg))

    def test_entry_naming_a_suite_its_profile_does_not_run_is_rejected(self):
        a = self.dir / "a.txt"
        a.write_text("p | b | x | why\n", encoding="utf-8")
        reg = {"a": {"path": "a"}, "b": {"path": "b"}, "integration": {"path": "i"}}
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(check_all.read_allowed_skips(a, {"p": profile(suites=["a"])}, reg))
            a.write_text("p | integration | x | why\n", encoding="utf-8")
            self.assertIsNone(check_all.read_allowed_skips(a, {"p": profile(suites=["a"])}, reg))
            self.assertIsNotNone(check_all.read_allowed_skips(a, {"p": profile(steps=["integration"])}, reg))
            a.write_text("* | b | x | why\n", encoding="utf-8")
            self.assertIsNotNone(check_all.read_allowed_skips(a, {"p": profile(suites=["a"])}, reg))


class TestCommandTopTests(unittest.TestCase):
    """The value after `-t` in the command test_command builds."""

    def top(self, folder_rel, folder_is_package, tests_is_package):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        module_dir = root / folder_rel
        (module_dir / "tests").mkdir(parents=True)
        if folder_is_package:
            (module_dir / "__init__.py").write_text("", encoding="utf-8")
        if tests_is_package:
            (module_dir / "tests" / "__init__.py").write_text("", encoding="utf-8")
        cmd = check_all.test_command(root, "m", module_dir, root / "audit")
        return root, module_dir, cmd[cmd.index("-t") + 1]

    def test_package_suite_in_a_package_folder_two_levels_down_runs_from_the_folders_parent(self):
        root, module_dir, top = self.top("group/pkg", True, True)
        self.assertEqual(top, str(module_dir.parent))

    def test_package_suite_in_a_lib_runs_from_the_repository_root(self):
        root, module_dir, top = self.top("libs/lib", False, True)
        self.assertEqual(top, str(root))

    def test_suite_that_is_not_a_package_runs_from_its_tests_folder(self):
        root, module_dir, top = self.top("group/pkg", True, False)
        self.assertEqual(top, str(module_dir / "tests"))

    @unittest.expectedFailure
    def test_symlinked_module_folder_runs_from_a_folder_that_holds_the_real_tests(self):
        """Parked gap from P-01's adversary pass (symlinked module folder, real package elsewhere),
        below the severity floor: `-t` is the symlink's parent, which does not hold the real tests."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        real = root / "finkit"
        (real / "tests").mkdir(parents=True)
        (real / "__init__.py").write_text("", encoding="utf-8")
        (real / "tests" / "__init__.py").write_text("", encoding="utf-8")
        link = root / "finance" / "finkit"
        link.parent.mkdir()
        try:
            link.symlink_to("../finkit", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.fail("cannot create a symlink here")
        cmd = check_all.test_command(root, "m", link, root / "audit")
        resolved_top = Path(cmd[cmd.index("-t") + 1]).resolve()
        resolved_tests = (link / "tests").resolve()
        self.assertTrue(resolved_tests == resolved_top or resolved_top in resolved_tests.parents,
                        f"-t {resolved_top} does not contain {resolved_tests}")


if __name__ == "__main__":
    unittest.main()
