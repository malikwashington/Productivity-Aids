import unittest

from harness_reachability import (
    PERSONAL_PATH,
    TRACKED_AND_IGNORED,
    UNTRACKED,
    assert_reachable,
    check,
)

REQUIRED = [".githooks/pre-commit", "devtools/run_checks.py"]
TRACKED = frozenset(REQUIRED + ["src/app.py"])


class TrackedAndNotIgnored(unittest.TestCase):
    def test_a_tracked_unignored_harness_is_reachable(self):
        report = check(REQUIRED, tracked=TRACKED)
        self.assertTrue(report.ok)
        self.assertEqual(report.checked, 2)

    def test_an_untracked_file_is_a_finding(self):
        report = check(REQUIRED, tracked={"devtools/run_checks.py"})
        finding = report.of_kind(UNTRACKED)[0]
        self.assertEqual(finding.path, ".githooks/pre-commit")
        self.assertIn("does not exist in any other clone", finding.detail)

    def test_a_tracked_but_ignore_listed_file_is_its_own_finding(self):
        # The defining property: each half looks fine on its own, and the next
        # clean clone drops it.
        report = check(REQUIRED, tracked=TRACKED, ignore_patterns=(".githooks/",))
        finding = report.of_kind(TRACKED_AND_IGNORED)[0]
        self.assertIn("each half looks fine on its own", finding.detail)

    def test_a_bare_directory_pattern_matches_anywhere_in_the_path(self):
        report = check(
            ["tools/devtools/run_checks.py"],
            tracked={"tools/devtools/run_checks.py"},
            ignore_patterns=("devtools",),
        )
        self.assertEqual(len(report.of_kind(TRACKED_AND_IGNORED)), 1)

    def test_a_glob_pattern_matches_the_basename(self):
        report = check(
            ["devtools/run_checks.py"],
            tracked={"devtools/run_checks.py"},
            ignore_patterns=("*.py",),
        )
        self.assertEqual(len(report.of_kind(TRACKED_AND_IGNORED)), 1)

    def test_an_unrelated_ignore_pattern_does_not_match(self):
        self.assertTrue(check(REQUIRED, tracked=TRACKED, ignore_patterns=("build/",)).ok)

    def test_an_untracked_file_is_not_also_reported_as_ignored(self):
        report = check(
            REQUIRED, tracked={"devtools/run_checks.py"}, ignore_patterns=(".githooks/",)
        )
        self.assertEqual(len(report.findings), 1)
        self.assertEqual(report.findings[0].kind, UNTRACKED)


class NoPersonalHomePaths(unittest.TestCase):
    def test_a_tilde_rooted_path_is_a_finding(self):
        report = check(
            REQUIRED,
            tracked=TRACKED,
            contents={"devtools/run_checks.py": "RUNNER = '~/bin/runner'\n"},
        )
        finding = report.of_kind(PERSONAL_PATH)[0]
        self.assertIn("file not found", finding.detail)

    def test_a_users_directory_is_a_finding(self):
        for path in ("/Users/someone/tools/x", "/home/someone/tools/x", "C:\\Users\\someone\\x"):
            with self.subTest(path=path):
                report = check(
                    REQUIRED, tracked=TRACKED, contents={"devtools/run_checks.py": path}
                )
                self.assertEqual(len(report.of_kind(PERSONAL_PATH)), 1)

    def test_a_ci_runner_home_is_not_flagged(self):
        report = check(
            REQUIRED,
            tracked=TRACKED,
            contents={"devtools/run_checks.py": "WORK = '/home/runner/work'\n"},
        )
        self.assertTrue(report.ok)

    def test_the_finding_carries_the_line_number(self):
        report = check(
            REQUIRED,
            tracked=TRACKED,
            contents={"devtools/run_checks.py": "a = 1\nb = '~/bin/x'\n"},
        )
        self.assertEqual(report.of_kind(PERSONAL_PATH)[0].path, "devtools/run_checks.py:2")

    def test_one_finding_per_file_is_enough(self):
        text = "a = '~/one'\nb = '~/two'\n"
        report = check(REQUIRED, tracked=TRACKED, contents={"devtools/run_checks.py": text})
        self.assertEqual(len(report.of_kind(PERSONAL_PATH)), 1)

    def test_ordinary_relative_paths_are_not_flagged(self):
        report = check(
            REQUIRED,
            tracked=TRACKED,
            contents={"devtools/run_checks.py": "RUNNER = './bin/runner'\n"},
        )
        self.assertTrue(report.ok)


class Validation(unittest.TestCase):
    def test_an_empty_required_set_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            check([], tracked=TRACKED)
        self.assertIn("including one that does not exist", str(caught.exception))


class AssertReachable(unittest.TestCase):
    def test_raises_naming_the_path(self):
        with self.assertRaises(ValueError) as caught:
            assert_reachable(REQUIRED, tracked={"src/app.py"})
        message = str(caught.exception)
        self.assertIn("2 of 2 harness path(s)", message)
        self.assertIn(".githooks/pre-commit", message)

    def test_a_reachable_harness_does_not_raise(self):
        assert_reachable(REQUIRED, tracked=TRACKED)


if __name__ == "__main__":
    unittest.main()
