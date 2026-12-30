import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

from devtools import run_tests

SCRIPT = os.path.abspath(run_tests.__file__)

PASSING = """
import unittest
class T(unittest.TestCase):
    def test_ok(self):
        self.assertTrue(True)
"""


class RunTestsTest(unittest.TestCase):
    """Each case builds a throwaway project in a temp dir and runs the script on it in a
    fresh interpreter, so its imports and audit files never touch this repo."""

    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.project = os.path.join(self.dir, "project")
        self.audit = os.path.join(self.dir, "audit")
        os.makedirs(self.project)

    def write(self, relpath, text=""):
        path = os.path.join(self.project, relpath)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(text))

    def run_script(self, *args):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run([sys.executable, SCRIPT, *args, "-t", self.project,
                               "--audit-dir", self.audit],
                              cwd=self.project, capture_output=True, text=True, env=env, timeout=60)
        return proc.returncode, proc.stderr

    def lines(self, name):
        path = os.path.join(self.audit, name)
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def test_passing_run_is_logged(self):
        self.write("tests/__init__.py")
        self.write("tests/test_a.py", PASSING)
        code, err = self.run_script("tests")
        self.assertEqual(code, 0, err)
        [run] = self.lines("runs.jsonl")
        self.assertEqual((run["tests"], run["failed"], run["passed"], run["interrupted"]), (1, 0, True, False))
        self.assertEqual(run["start_dir"], "tests")
        self.assertIn("commit", run)
        self.assertIn("uncommitted_changes", run)
        self.assertEqual(self.lines("failures.jsonl"), [])

        self.run_script("tests")
        self.assertEqual(len(self.lines("runs.jsonl")), 2)

    def test_zero_tests_fails(self):
        self.write("tests/__init__.py")
        self.write("tests/test_empty.py", "import unittest\n")
        code, err = self.run_script("tests")
        self.assertEqual(code, 1)
        self.assertIn("no test ran", err)
        self.assertFalse(self.lines("runs.jsonl")[0]["passed"])

    def test_all_skipped_fails(self):
        self.write("tests/__init__.py")
        self.write("tests/test_skip.py", """
            import unittest
            class T(unittest.TestCase):
                @unittest.skip("not here")
                def test_x(self):
                    pass
            """)
        code, _ = self.run_script("tests")
        self.assertEqual(code, 1)
        run = self.lines("runs.jsonl")[0]
        self.assertEqual((run["tests"], run["skipped"], run["passed"]), (1, 1, False))

    def test_skips_are_recorded_with_reasons(self):
        self.write("tests/__init__.py")
        self.write("tests/test_s.py", """
            import unittest
            class T(unittest.TestCase):
                def test_a(self):
                    pass
                def test_b(self):
                    self.skipTest('needs openpyxl')
            """)
        self.run_script("tests")
        [row] = self.lines("skips.jsonl")
        self.assertTrue(row["test"].endswith("test_b"), row)
        self.assertEqual(row["reason"], "needs openpyxl")
        self.assertEqual(row["run"], self.lines("runs.jsonl")[-1]["run"])

    def test_no_skips_writes_no_rows(self):
        self.write("tests/__init__.py")
        self.write("tests/test_a.py", PASSING)
        self.run_script("tests")
        self.assertEqual(self.lines("skips.jsonl"), [])

    def test_class_level_skip_is_recorded_per_test(self):
        self.write("tests/__init__.py")
        self.write("tests/test_c.py", """
            import unittest
            @unittest.skip('nt')
            class T(unittest.TestCase):
                def test_x(self):
                    pass
                def test_y(self):
                    pass
            """)
        self.run_script("tests")
        rows = self.lines("skips.jsonl")
        self.assertEqual(sorted(r["test"].rsplit(".", 1)[1] for r in rows), ["test_x", "test_y"])
        self.assertEqual({r["reason"] for r in rows}, {"nt"})

    def test_long_skip_reason_is_kept_whole(self):
        reason = "HttpListener could not start: " + "x" * 330
        self.write("tests/__init__.py")
        self.write("tests/test_l.py", f"""
            import unittest
            class T(unittest.TestCase):
                def test_ok(self):
                    pass
                def test_listener(self):
                    self.skipTest({reason!r})
            """)
        self.run_script("tests")
        [row] = self.lines("skips.jsonl")
        self.assertEqual(row["reason"], reason)

    def test_file_in_folder_without_init_is_not_loaded(self):
        self.write("tests/__init__.py")
        self.write("tests/test_a.py", PASSING)
        self.write("tests/sub/test_hidden.py", PASSING)
        code, err = self.run_script("tests")
        self.assertEqual(code, 1)
        self.assertIn("NOT LOADED: tests/sub/test_hidden.py", err)
        [row] = self.lines("failures.jsonl")
        self.assertEqual((row["test"], row["kind"]), ("tests/sub/test_hidden.py", "not_loaded"))
        run = self.lines("runs.jsonl")[0]
        self.assertEqual((run["tests"], run["failed"], run["passed"]), (1, 1, False))

    def test_start_folder_that_is_not_a_package_is_not_loaded(self):
        self.write("tests/test_a.py", PASSING)
        code, err = self.run_script("tests")
        self.assertEqual(code, 1)
        self.assertIn("NOT LOADED: tests", err)

    def test_missing_start_folder_fails(self):
        code, err = self.run_script("nowhere")
        self.assertEqual(code, 1)
        self.assertIn("NOT LOADED: nowhere (folder not found)", err)
        self.assertFalse(self.lines("runs.jsonl")[0]["passed"])

    def test_failing_test_logs_exception_line(self):
        self.write("tests/__init__.py")
        self.write("tests/test_bad.py", """
            import unittest
            class T(unittest.TestCase):
                def test_fails(self):
                    self.assertEqual([1, 2], [1, 3])
                def test_errors(self):
                    raise KeyError("missing")
                def test_ok(self):
                    pass
            """)
        code, _ = self.run_script("tests")
        self.assertEqual(code, 1)
        rows = {row["test"]: row for row in self.lines("failures.jsonl")}
        fails = rows["tests.test_bad.T.test_fails"]
        self.assertEqual(fails["kind"], "failure")
        self.assertTrue(fails["message"].startswith("AssertionError: Lists differ"), fails["message"])
        errors = rows["tests.test_bad.T.test_errors"]
        self.assertEqual((errors["kind"], errors["message"]), ("error", "KeyError: 'missing'"))
        run = self.lines("runs.jsonl")[0]
        self.assertEqual((run["tests"], run["failed"], run["passed"]), (3, 2, False))
        self.assertEqual({row["run"] for row in rows.values()}, {run["run"]})

    def test_paths_in_messages_are_relative_to_the_top_level_folder(self):
        self.write("tests/__init__.py")
        self.write("tests/test_path.py", """
            import os, unittest
            class T(unittest.TestCase):
                def test_opens_a_missing_file(self):
                    open(os.path.join(os.path.dirname(__file__), "missing.txt"))
            """)
        self.run_script("tests")
        [row] = self.lines("failures.jsonl")
        self.assertNotIn(self.project, row["message"])
        self.assertTrue(row["message"].endswith("'tests/missing.txt'"), row["message"])

    def test_import_error_is_an_error_not_also_not_loaded(self):
        self.write("tests/__init__.py")
        self.write("tests/test_broken.py", "import no_such_module_here\n")
        code, err = self.run_script("tests")
        self.assertEqual(code, 1)
        self.assertNotIn("NOT LOADED", err)
        [row] = self.lines("failures.jsonl")
        self.assertEqual(row["kind"], "error")
        self.assertIn("No module named", row["message"])

    def test_interrupted_run_is_still_logged(self):
        self.write("tests/__init__.py")
        self.write("tests/test_stop.py", """
            import unittest
            class T(unittest.TestCase):
                def test_a(self):
                    pass
                def test_b(self):
                    raise KeyboardInterrupt
            """)
        code, err = self.run_script("tests")
        self.assertEqual(code, 1)
        self.assertIn("INTERRUPTED", err)
        run = self.lines("runs.jsonl")[0]
        self.assertEqual((run["interrupted"], run["passed"]), (True, False))

    def test_current_test_file_names_the_running_test_and_is_gone_after(self):
        seen = os.path.join(self.dir, "seen.txt")
        self.write("tests/__init__.py")
        self.write("tests/test_watch.py", f"""
            import unittest
            def record():
                with open({os.path.join(self.audit, "current-test.txt")!r}, encoding="utf-8") as fh:
                    text = fh.read()
                with open({seen!r}, "a", encoding="utf-8") as out:
                    out.write(text)
            class T(unittest.TestCase):
                def test_a(self):
                    record()
                def test_b(self):
                    record()
            """)
        code, err = self.run_script("tests")
        self.assertEqual(code, 0, err)
        with open(seen, encoding="utf-8") as fh:
            self.assertEqual(fh.read().splitlines(),
                             ["tests.test_watch.T.test_a", "tests.test_watch.T.test_b"])
        self.assertFalse(os.path.exists(os.path.join(self.audit, "current-test.txt")))

    def test_a_killed_run_leaves_the_running_test_named(self):
        # os._exit stands in for a kill from outside: no finally block runs.
        self.write("tests/__init__.py")
        self.write("tests/test_hang.py", """
            import os, unittest
            class T(unittest.TestCase):
                def test_a(self):
                    pass
                def test_b_hangs(self):
                    os._exit(3)
            """)
        code, _ = self.run_script("tests", "--fail-on-resource-warning")
        self.assertEqual(code, 3)
        with open(os.path.join(self.audit, "current-test.txt"), encoding="utf-8") as fh:
            self.assertEqual(fh.read().strip(), "tests.test_hang.T.test_b_hangs")

    def test_append_after_torn_line_starts_a_fresh_line(self):
        os.makedirs(self.audit)
        with open(os.path.join(self.audit, "runs.jsonl"), "w", encoding="utf-8") as fh:
            fh.write('{"run": "torn')
        self.write("tests/__init__.py")
        self.write("tests/test_a.py", PASSING)
        self.run_script("tests")
        with open(os.path.join(self.audit, "runs.jsonl"), encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(json.loads(lines[1])["passed"])

    @unittest.skipIf(shutil.which("git") is None, "no git")
    def test_audit_folder_inside_repo_is_not_an_uncommitted_change(self):
        self.write("tests/__init__.py")
        self.write("tests/test_a.py", PASSING)

        def git(*args):
            subprocess.run(["git", "-C", self.project, "-c", "user.name=t", "-c", "user.email=t@t",
                            "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)
        git("init", "-q")
        git("add", "-A")
        git("commit", "-q", "-m", "tests")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        for _ in range(2):
            subprocess.run([sys.executable, SCRIPT, "tests"], cwd=self.project, env=env,
                           capture_output=True, timeout=60)
        with open(os.path.join(self.project, "audit", "tests", "runs.jsonl"), encoding="utf-8") as fh:
            runs = [json.loads(line) for line in fh]
        self.assertEqual([r["uncommitted_changes"] for r in runs], [False, False])
        self.assertTrue(runs[0]["commit"])

    LEAKY = """
        import unittest
        class T(unittest.TestCase):
            def test_leaks_a_file(self):
                fh = open(__file__)
                del fh
            def test_ok(self):
                pass
        """

    def test_leak_passes_without_the_flag(self):
        self.write("tests/__init__.py")
        self.write("tests/test_leak.py", self.LEAKY)
        code, err = self.run_script("tests")
        self.assertEqual(code, 0, err)
        self.assertIsNone(self.lines("runs.jsonl")[0]["resource_warnings"])

    def test_leak_fails_with_the_flag_and_names_the_test(self):
        self.write("tests/__init__.py")
        self.write("tests/test_leak.py", self.LEAKY)
        code, err = self.run_script("tests", "--fail-on-resource-warning")
        self.assertEqual(code, 1)
        self.assertIn("LEAKED during tests.test_leak.T.test_leaks_a_file: ResourceWarning: unclosed file", err)
        [row] = self.lines("failures.jsonl")
        self.assertEqual((row["test"], row["kind"]), ("tests.test_leak.T.test_leaks_a_file", "resource_warning"))
        run = self.lines("runs.jsonl")[0]
        self.assertEqual((run["tests"], run["failed"], run["resource_warnings"], run["passed"]), (2, 1, 1, False))

    def test_leak_in_a_cycle_is_found_by_the_final_collection(self):
        self.write("tests/__init__.py")
        self.write("tests/test_cycle.py", """
            import gc, unittest
            class T(unittest.TestCase):
                def test_cycle(self):
                    gc.disable()
                    self.addCleanup(gc.enable)
                    box = {"fh": open(__file__)}
                    box["self"] = box
                    del box
            """)
        code, err = self.run_script("tests", "--fail-on-resource-warning")
        self.assertEqual(code, 1, err)
        [row] = self.lines("failures.jsonl")
        self.assertEqual(row["kind"], "resource_warning")
        self.assertIn("unclosed file", row["message"])

    def test_leak_is_caught_even_under_an_error_filter(self):
        self.write("tests/__init__.py")
        self.write("tests/test_leak.py", self.LEAKY)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run([sys.executable, "-W", "error::ResourceWarning", SCRIPT, "tests",
                               "-t", self.project, "--audit-dir", self.audit, "--fail-on-resource-warning"],
                              cwd=self.project, capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual([r["kind"] for r in self.lines("failures.jsonl")], ["resource_warning"])

    def test_clean_run_passes_with_the_flag(self):
        self.write("tests/__init__.py")
        self.write("tests/test_a.py", PASSING)
        code, err = self.run_script("tests", "--fail-on-resource-warning")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.lines("runs.jsonl")[0]["resource_warnings"], 0)

    def test_exception_line(self):
        trace = ("Traceback (most recent call last):\n  File \"x.py\", line 1, in f\n"
                 "    raise ValueError('a')\nValueError: a\n\nDuring handling of the above "
                 "exception, another exception occurred:\n\nTraceback (most recent call last):\n"
                 "RuntimeError: b\n")
        self.assertEqual(run_tests.exception_line(trace), "RuntimeError: b")
        self.assertEqual(run_tests.exception_line("Traceback\nBoom: odd name\n"), "Boom: odd name")
        self.assertEqual(run_tests.exception_line(""), "")


if __name__ == "__main__":
    unittest.main()
