import unittest

from check_executed import (
    CANCELLED,
    COMPLETED,
    FAILURE,
    IN_PROGRESS,
    NEVER_RAN,
    NOT_COMPLETED,
    NOT_SUCCESSFUL,
    QUEUED,
    SKIPPED,
    SUCCESS,
    WRONG_COMMIT,
    Run,
    assert_executed,
    audit,
)

COMMIT = "abc123"
REQUIRED = ["unit", "lint", "security"]


def passing(name, commit=COMMIT):
    return Run(name, commit, COMPLETED, SUCCESS)


class EveryWayGreenIsProduced(unittest.TestCase):
    def test_all_required_checks_passing_on_the_commit_is_clean(self):
        report = audit([passing(name) for name in REQUIRED], required=REQUIRED, commit=COMMIT)
        self.assertTrue(report.ok)
        self.assertEqual(len(report.satisfied), 3)

    def test_a_check_that_never_ran_is_a_defect(self):
        runs = [passing("unit"), passing("lint")]
        report = audit(runs, required=REQUIRED, commit=COMMIT)
        defect = report.of_kind(NEVER_RAN)[0]
        self.assertEqual(defect.check, "security")
        self.assertIn("no failing status to report", defect.detail)

    def test_a_check_that_ran_on_another_commit_is_a_defect(self):
        # The defining property: a run against other code is a run about other
        # code.
        runs = [passing("unit"), passing("lint"), passing("security", commit="def456")]
        report = audit(runs, required=REQUIRED, commit=COMMIT)
        defect = report.of_kind(WRONG_COMMIT)[0]
        self.assertIn("def456", defect.detail)
        self.assertIn(COMMIT, defect.detail)

    def test_a_check_still_in_progress_is_a_defect(self):
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, IN_PROGRESS)]
        report = audit(runs, required=REQUIRED, commit=COMMIT)
        self.assertIn("not yet failed is not", report.of_kind(NOT_COMPLETED)[0].detail)

    def test_a_queued_check_is_a_defect(self):
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, QUEUED)]
        self.assertEqual(len(audit(runs, required=REQUIRED, commit=COMMIT).of_kind(NOT_COMPLETED)), 1)


class SkippedAndCancelledAreNotSuccess(unittest.TestCase):
    def test_a_skipped_check_is_a_defect(self):
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, COMPLETED, SKIPPED)]
        report = audit(runs, required=REQUIRED, commit=COMMIT)
        defect = report.of_kind(NOT_SUCCESSFUL)[0]
        self.assertIn("without a failure", defect.detail)

    def test_a_cancelled_check_is_a_defect(self):
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, COMPLETED, CANCELLED)]
        self.assertEqual(
            len(audit(runs, required=REQUIRED, commit=COMMIT).of_kind(NOT_SUCCESSFUL)), 1
        )

    def test_a_failed_check_is_a_defect(self):
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, COMPLETED, FAILURE)]
        self.assertFalse(audit(runs, required=REQUIRED, commit=COMMIT).ok)

    def test_a_completed_run_with_no_conclusion_is_a_defect(self):
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, COMPLETED, "")]
        self.assertFalse(audit(runs, required=REQUIRED, commit=COMMIT).ok)


class SeveralRunsPerCheck(unittest.TestCase):
    def test_a_successful_rerun_on_the_commit_satisfies(self):
        runs = [
            passing("unit"),
            passing("lint"),
            Run("security", COMMIT, COMPLETED, FAILURE),
            passing("security"),
        ]
        self.assertTrue(audit(runs, required=REQUIRED, commit=COMMIT).ok)

    def test_a_successful_run_on_another_commit_does_not_satisfy(self):
        runs = [
            passing("unit"),
            passing("lint"),
            Run("security", COMMIT, COMPLETED, FAILURE),
            passing("security", commit="def456"),
        ]
        self.assertFalse(audit(runs, required=REQUIRED, commit=COMMIT).ok)


class InputRequirements(unittest.TestCase):
    def test_the_commit_must_be_named(self):
        with self.assertRaises(ValueError) as caught:
            audit([], required=REQUIRED, commit="")
        self.assertIn("not a check that ran on this one", str(caught.exception))

    def test_an_empty_required_set_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            audit([passing("unit")], required=[], commit=COMMIT)
        self.assertIn("tautological", str(caught.exception))

    def test_extra_runs_for_unrequired_checks_are_ignored(self):
        runs = [passing(name) for name in REQUIRED] + [passing("optional")]
        self.assertTrue(audit(runs, required=REQUIRED, commit=COMMIT).ok)


class AssertExecuted(unittest.TestCase):
    def test_raises_naming_the_check_and_the_commit(self):
        with self.assertRaises(ValueError) as caught:
            assert_executed([passing("unit")], required=REQUIRED, commit=COMMIT)
        message = str(caught.exception)
        self.assertIn("2 of 3 required check(s)", message)
        self.assertIn(COMMIT, message)

    def test_a_satisfied_set_does_not_raise(self):
        assert_executed([passing(name) for name in REQUIRED], required=REQUIRED, commit=COMMIT)


if __name__ == "__main__":
    unittest.main()
