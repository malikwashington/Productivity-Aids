import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_all  # noqa: E402


class SkipLinesTest(unittest.TestCase):
    def test_run_all_prints_skip_lines(self):
        out = ("test_a (t.T.test_a) ... ok\n"
               "test_b (t.T.test_b) ... skipped 'needs node'\n"
               "test_b (t.T) ... skipped 'needs node'\n"
               "\nRan 3 tests in 0.0s\n\nOK (skipped=2)\n")
        self.assertEqual(run_all.skip_lines("m", out), [
            "SKIP m\ttest_b (t.T.test_b)\tneeds node",
            "SKIP m\ttest_b (t.T)\tneeds node"])

    def test_tab_and_newline_in_a_reason_become_one_space_each(self):
        out = "test_b (t.T) ... skipped 'a\\tb\\nc'\n"
        self.assertEqual(run_all.skip_lines("m", out), ["SKIP m\ttest_b (t.T)\ta b c"])

    def test_reason_with_quotes_and_non_ascii(self):
        out = 'test_b (t.T) ... skipped "it\'s \u00e9"\n'
        self.assertEqual(run_all.skip_lines("m", out), ["SKIP m\ttest_b (t.T)\tit's \u00e9"])

    def test_no_skips_no_lines(self):
        self.assertEqual(run_all.skip_lines("m", "test_a (t.T) ... ok\n"), [])

    def test_unittest_commands_run_verbose(self):
        argv = run_all.py_cmd("python -m unittest discover -s tests")
        self.assertEqual(argv[argv.index("discover") + 1], "-v")
        self.assertEqual(run_all.py_cmd("python -m unittest x")[-2:], ["-v", "x"])
        self.assertEqual(run_all.py_cmd("python -m unittest -v x").count("-v"), 1)

    def run_snippet(self, code, **env):
        e = dict(os.environ, **{"PYTHON_COLORS": "0", **env})
        p = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True,
                           env=e, timeout=60)
        return p.stdout + p.stderr

    SUITE = ("import unittest,logging\nclass T(unittest.TestCase):\n"
             " def test_excel(self):\n  %s\n  self.skipTest('needs Excel')\n"
             "unittest.main(verbosity=2)")

    def test_stderr_noise_between_id_and_status(self):
        out = self.run_snippet(self.SUITE % 'logging.warning("Excel driver unavailable")')
        self.assertEqual(run_all.skip_lines("m", out),
                         ["SKIP m\t" + out.partition(" ... ")[0] + "\tneeds Excel"])
        self.assertIn("test_excel", out.partition(" ... ")[0])

    def test_docstring_does_not_replace_the_id(self):
        code = ("import unittest\nclass T(unittest.TestCase):\n def test_doc(self):\n"
                "  '''First docstring line.'''\n  self.skipTest('why')\nunittest.main(verbosity=2)")
        got = run_all.skip_lines("m", self.run_snippet(code))
        self.assertEqual(len(got), 1, got)
        self.assertRegex(got[0], r"^SKIP m\ttest_doc \([^)]*\)\twhy$")

    def test_colour_codes_around_skipped(self):
        out = self.run_snippet(self.SUITE % "pass", PYTHON_COLORS="1")
        self.assertEqual(run_all.skip_lines("m", out),
                         ["SKIP m\t" + out.partition(" ... ")[0] + "\tneeds Excel"])
        coloured = "test_b (t.T.test_b) ... \x1b[1;33mskipped 'x'\x1b[0m\n"
        self.assertEqual(run_all.skip_lines("m", coloured), ["SKIP m\ttest_b (t.T.test_b)\tx"])


if __name__ == "__main__":
    unittest.main()
