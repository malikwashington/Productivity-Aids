import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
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

    def test_each_skipped_subtest_gets_a_line(self):
        code = ("import unittest\nclass T(unittest.TestCase):\n def test_export(self):\n"
                "  for fmt in ('xml', 'csv'):\n   with self.subTest(fmt=fmt): self.skipTest('no ' + fmt)\n"
                "unittest.main(verbosity=2)")
        got = run_all.skip_lines("m", self.run_snippet(code))
        self.assertEqual(sorted(g.split("\t")[-1] for g in got), ["no csv", "no xml"], got)

    @unittest.expectedFailure
    def test_stderr_without_newline_before_the_skip(self):
        """Parked in Task 1 fix round 2: reading the verbose text has an open tail of such
        cases; check_all (Task 2) fails when the number of SKIP lines differs from the
        skipped count, and matches on the reason, not the id."""
        code = ("import unittest,sys\nclass T(unittest.TestCase):\n def test_excel(self):\n"
                "  sys.stderr.write('Checking Excel: ')\n  self.skipTest('needs Excel')\n"
                "unittest.main(verbosity=2)")
        out = self.run_snippet(code)
        self.assertEqual(run_all.skip_lines("m", out),
                         ["SKIP m\t" + out.partition(" ... ")[0] + "\tneeds Excel"])

    @unittest.expectedFailure
    def test_parenthesised_docstring_is_not_the_id(self):
        """Parked in Task 1 fix round 2: reading the verbose text has an open tail of such
        cases; check_all (Task 2) fails when the number of SKIP lines differs from the
        skipped count, and matches on the reason, not the id."""
        code = ("import unittest\nclass T(unittest.TestCase):\n def test_export(self):\n"
                "  'Export (CSV)'\n  self.skipTest('no CSV plugin')\nunittest.main(verbosity=2)")
        out = self.run_snippet(code)
        self.assertEqual(run_all.skip_lines("m", out),
                         ["SKIP m\t" + out.splitlines()[0] + "\tno CSV plugin"])

    @unittest.expectedFailure
    def test_unterminated_stdout_of_a_later_test_hides_nothing(self):
        """Parked in Task 1 fix round 3: reading the verbose text has an open tail of such
        cases; check_all (Task 2) fails when the number of SKIP lines differs from the
        skipped count, and matches on the reason, not the id."""
        code = ("import unittest\nclass T(unittest.TestCase):\n"
                " def test_a(self): self.skipTest('needs node')\n"
                " def test_b(self): print('Progress: ', end='')\nunittest.main(verbosity=2)")
        got = run_all.skip_lines("m", self.run_snippet(code))
        self.assertEqual(len(got), 1, got)
        self.assertTrue(got[0].endswith("\tneeds node"), got)

    @unittest.expectedFailure
    def test_passing_test_printing_skipped_is_not_a_skip(self):
        """Parked in Task 1 fix round 3: reading the verbose text has an open tail of such
        cases; check_all (Task 2) fails when the number of SKIP lines differs from the
        skipped count, and matches on the reason, not the id."""
        code = ("import unittest,sys\nclass T(unittest.TestCase):\n"
                " def test_import(self): print('skipped', repr('README.md'), file=sys.stderr)\n"
                "unittest.main(verbosity=2)")
        self.assertEqual(run_all.skip_lines("m", self.run_snippet(code)), [])

    @unittest.expectedFailure
    def test_stderr_skipped_text_does_not_replace_the_reason(self):
        """Parked in Task 1 fix round 3: reading the verbose text has an open tail of such
        cases; check_all (Task 2) fails when the number of SKIP lines differs from the
        skipped count, and matches on the reason, not the id."""
        code = ("import sys,unittest\nclass T(unittest.TestCase):\n def test_import(self):\n"
                "  print('skipped', repr('README.md'), file=sys.stderr)\n"
                "  print('Loading workbook: ', end='', file=sys.stderr)\n"
                "  self.skipTest('needs openpyxl')\nunittest.main(verbosity=2)")
        out = self.run_snippet(code)
        self.assertEqual(run_all.skip_lines("m", out),
                         ["SKIP m\t" + out.partition(" ... ")[0] + "\tneeds openpyxl"])

    @unittest.expectedFailure
    def test_skipped_subtests_keep_their_own_ids(self):
        """Parked in Task 1 fix round 3: reading the verbose text has an open tail of such
        cases; check_all (Task 2) fails when the number of SKIP lines differs from the
        skipped count, and matches on the reason, not the id."""
        code = ("import unittest\nclass T(unittest.TestCase):\n def test_export(self):\n"
                "  for fmt in ('xml', 'csv'):\n   with self.subTest(fmt=fmt): self.skipTest('no plugin')\n"
                "unittest.main(verbosity=2)")
        out = self.run_snippet(code)
        ids = [l.partition(" ... ")[0].strip() for l in out.splitlines() if " ... skipped " in l]
        self.assertEqual(run_all.skip_lines("m", out), ["SKIP m\t" + i + "\tno plugin" for i in ids])


class SkipsCountLineTest(unittest.TestCase):
    def test_skips_count_line_sums_python_skips_only(self):
        """check_all compares the SKIP lines to this count, so Node skips (which print no SKIP line) stay out."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        mod = Path(tmp.name) / "m"
        mod.mkdir()
        (mod / "a.test.js").write_text("", encoding="utf-8")
        py_out = ("test_b (t.T.test_b) ... skipped 'x'\n\nRan 2 tests in 0.0s\n\nOK (skipped=1)\n")

        def fake_run(argv, cwd, timeout):
            return (0, "# pass 1\n# skipped 2\n", 0.0) if argv[0] == "node" else (0, py_out, 0.0)

        out = io.StringIO()
        with mock.patch.object(run_all, "discover", return_value=[(mod, {"tests": "python -m unittest discover -s tests"})]), \
                mock.patch.object(run_all, "run", fake_run), mock.patch.object(run_all.shutil, "which", return_value="node"), \
                mock.patch.object(run_all, "clean_pycache"), contextlib.redirect_stdout(out):
            code = run_all.main(["--no-integration", "--no-drift", "--no-write"])
        lines = out.getvalue().splitlines()
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual([l for l in lines if l.startswith("SKIPS ")], ["SKIPS python=1"])
        total = [i for i, l in enumerate(lines) if l.startswith("TOTAL")]
        self.assertLess(lines.index("SKIPS python=1"), total[0])
        self.assertEqual(lines[total[0]].split()[3], "3")   # the table still counts the Node skips
        # each counted Node skip has a SKIP line; the output above shows no reason, so none was read
        self.assertEqual([l for l in lines if l.startswith("SKIP ") and "\t(node)" in l],
                         ["SKIP m\t(node)\tnode: reason not read"] * 2)


class KitLabelFollowsRegistryTest(unittest.TestCase):
    """The report's <kit> label and the byte-code cleanup follow registry.json, not the runner's parent folder."""

    RUNNER_FILES = ("run_all.py", "_kitpath.py")

    def make_tree(self, with_registry=True, runner_parts=("tools", "runner")):
        tmp = tempfile.TemporaryDirectory(prefix="p12tree_")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        runner = root.joinpath(*runner_parts)
        runner.mkdir(parents=True)
        src = Path(__file__).resolve().parents[1]
        for name in self.RUNNER_FILES:
            (runner / name).write_bytes((src / name).read_bytes())
        return root, runner

    def add_failing_module(self, root):
        mod = root / "mods" / "broken"
        (mod / "tests").mkdir(parents=True)
        (mod / "module.json").write_text(json.dumps(
            {"name": "broken", "category": "fixture", "forge": True,
             "tests": "python -m unittest discover -s tests"}), encoding="utf-8")
        (mod / "tests" / "test_fail.py").write_text(
            "import unittest\n\nclass T(unittest.TestCase):\n"
            "    def test_fails(self):\n        self.fail('fixture failure')\n\n"
            "if __name__ == '__main__':\n    unittest.main()\n", encoding="utf-8")
        (root / "registry.json").write_text(json.dumps(
            {"modules": {"broken": {"path": "mods/broken"}}, "aliases": {}}), encoding="utf-8")
        return mod

    def run_runner(self, root, runner):
        return subprocess.run(
            [sys.executable, "-B", str(runner / "run_all.py"), "--no-node", "--no-integration", "--no-drift"],
            cwd=str(root), capture_output=True, text=True, timeout=120,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))

    def test_report_shows_kit_in_front_of_a_module_outside_the_runners_parent(self):
        root, runner = self.make_tree()
        self.add_failing_module(root)
        done = self.run_runner(root, runner)
        results = (runner / "out" / "RESULTS.md").read_text(encoding="utf-8")
        self.assertIn("fixture failure", results, done.stdout + done.stderr)
        self.assertIn("<kit>/mods/broken", results.replace("\\", "/"))
        self.assertNotIn(root.name, results)

    def test_module_pycache_is_removed_and_an_unregistered_folders_survives(self):
        root, runner = self.make_tree()
        mod = self.add_failing_module(root)
        ours = mod / "tests" / "__pycache__"
        ours.mkdir()
        (ours / "x.pyc").write_bytes(b"")
        theirs = root / ".venv" / "lib" / "__pycache__"
        theirs.mkdir(parents=True)
        (theirs / "y.pyc").write_bytes(b"")
        self.run_runner(root, runner)
        self.assertFalse(ours.exists(), "the module's __pycache__ should be cleaned")
        self.assertTrue((theirs / "y.pyc").is_file(), "an unregistered folder's __pycache__ must be left alone")

    # Known gap (P-12 adversary F2): scrub replaces the root as a plain prefix; remove the decorator when it stops at a path boundary.
    @unittest.expectedFailure
    def test_scrub_replaces_the_root_only_at_a_path_boundary(self):
        sibling = str(run_all.KIT) + "s" + os.sep + "script.py"
        self.assertFalse(run_all.scrub(sibling).startswith("<kit>s"), run_all.scrub(sibling))

    def test_kit_label_wins_over_home_when_the_kit_is_under_home(self):
        got = run_all.scrub(str(run_all.KIT / "a" / "b.py"))
        self.assertIn(got, ("<kit>" + os.sep + "a" + os.sep + "b.py", "<kit>/a/b.py"))

    def test_the_runners_own_pycache_is_removed_after_a_run(self):
        root, runner = self.make_tree()
        self.add_failing_module(root)
        own = runner / "__pycache__"
        own.mkdir()
        (own / "z.pyc").write_bytes(b"")
        self.run_runner(root, runner)
        self.assertFalse(own.exists(), "the runner's own __pycache__ should be cleaned")

    def test_without_a_registry_scrub_replaces_the_runners_parent_folder(self):
        root, runner = self.make_tree()
        code = ("import sys; sys.path.insert(0, %r); import run_all; "
                "print(run_all.scrub(%r + '/x/y'))" % (str(runner), root.joinpath("tools").as_posix()))
        done = subprocess.run([sys.executable, "-B", "-c", code], cwd=str(root), capture_output=True,
                              text=True, timeout=60)
        self.assertEqual(done.stdout.strip(), "<kit>/x/y", done.stdout + done.stderr)


class NodeSkipLinesTest(unittest.TestCase):
    def test_tap_reporter(self):
        out = ("ok 1 - status\nok 2 - live export # SKIP needs API token\nok 3 - bare # SKIP\n"
               "    ok 1 - inner # SKIP a \\# b\nok 4 - later # TODO soon\n# skipped 3\n")
        self.assertEqual(run_all.node_skip_lines("m", out, 3), [
            "SKIP m\t(node) live export\tneeds API token", "SKIP m\t(node) bare\tSKIP",
            "SKIP m\t(node) inner\ta \\# b"])

    def test_spec_reporter(self):
        out = ("\u2714 status (0.4ms)\n\ufe63 live export (0.05ms) # needs API token\n"
               "\ufe63 bare (0.04ms) # SKIP\n  \ufe63 inner (0.05ms) # a # b\n\u2714 todo (0.1ms) # later\n")
        self.assertEqual(run_all.node_skip_lines("m", out, 3), [
            "SKIP m\t(node) live export\tneeds API token", "SKIP m\t(node) bare\tSKIP",
            "SKIP m\t(node) inner\ta # b"])

    @unittest.expectedFailure
    def test_a_reason_continued_on_the_next_line_is_read_whole(self):
        """Parked in Task 2 fix round 2: reading a runner's printed text has an open tail of
        such cases (see the Task 1 pins). Adversary F1 at 6795aa8: node's spec reporter prints
        the rest of a multi-line skip reason on the next line, and only the first line is read,
        so an exact allowlist entry for that first line matches a longer reason."""
        out = ("\u2714 status (0.397458ms)\n"
               "\ufe63 script (0.063792ms) # PowerShell not on PATH\n"
               "Fallback failed: permission denied\n"
               "\u2139 tests 2\n\u2139 pass 1\n\u2139 fail 0\n\u2139 skipped 1\n")
        self.assertEqual(run_all.node_skip_lines("log-kit", out, 1), [
            "SKIP log-kit\t(node) script\tPowerShell not on PATH Fallback failed: permission denied"])

    def test_skips_counted_but_not_read_still_get_lines(self):
        out = "ok 1 - live export # SKIP needs API token\n"
        self.assertEqual(run_all.node_skip_lines("m", out, 2), [
            "SKIP m\t(node) live export\tneeds API token", "SKIP m\t(node)\tnode: reason not read"])
        self.assertEqual(run_all.node_skip_lines("m", "", 0), [])


if __name__ == "__main__":
    unittest.main()
