import unittest

import _libpath  # noqa: F401
from ground_rules.errors import EmptyInput, InputError, Unsatisfied
from ground_rules.verdict import FAIL, INCONCLUSIVE
from testgate.check_executed import (
    VERDICT_OF,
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


def passing(name, commit=COMMIT, at=100.0):
    return Run(name, commit, COMPLETED, at, SUCCESS)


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
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, IN_PROGRESS, 100.0)]
        report = audit(runs, required=REQUIRED, commit=COMMIT)
        self.assertIn("not yet failed is not", report.of_kind(NOT_COMPLETED)[0].detail)

    def test_a_queued_check_is_a_defect(self):
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, QUEUED, 100.0)]
        self.assertEqual(len(audit(runs, required=REQUIRED, commit=COMMIT).of_kind(NOT_COMPLETED)), 1)


class SkippedAndCancelledAreNotSuccess(unittest.TestCase):
    def test_a_skipped_check_is_a_defect(self):
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, COMPLETED, 100.0, SKIPPED)]
        report = audit(runs, required=REQUIRED, commit=COMMIT)
        defect = report.of_kind(NOT_SUCCESSFUL)[0]
        self.assertIn("without a failure", defect.detail)

    def test_a_cancelled_check_is_a_defect(self):
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, COMPLETED, 100.0, CANCELLED)]
        self.assertEqual(
            len(audit(runs, required=REQUIRED, commit=COMMIT).of_kind(NOT_SUCCESSFUL)), 1
        )

    def test_a_failed_check_is_a_defect(self):
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, COMPLETED, 100.0, FAILURE)]
        self.assertFalse(audit(runs, required=REQUIRED, commit=COMMIT).ok)

    def test_a_completed_run_with_no_conclusion_is_a_defect(self):
        runs = [passing("unit"), passing("lint"), Run("security", COMMIT, COMPLETED, 100.0, "")]
        self.assertFalse(audit(runs, required=REQUIRED, commit=COMMIT).ok)


class SeveralRunsPerCheck(unittest.TestCase):
    def test_a_successful_rerun_on_the_commit_satisfies(self):
        runs = [
            passing("unit"),
            passing("lint"),
            Run("security", COMMIT, COMPLETED, 100.0, FAILURE),
            passing("security", at=200.0),
        ]
        self.assertTrue(audit(runs, required=REQUIRED, commit=COMMIT).ok)

    def test_a_successful_run_on_another_commit_does_not_satisfy(self):
        runs = [
            passing("unit"),
            passing("lint"),
            Run("security", COMMIT, COMPLETED, 100.0, FAILURE),
            passing("security", commit="def456", at=200.0),
        ]
        self.assertFalse(audit(runs, required=REQUIRED, commit=COMMIT).ok)


class InputRequirements(unittest.TestCase):
    def test_the_commit_must_be_named(self):
        with self.assertRaises(InputError) as caught:
            audit([], required=REQUIRED, commit="")
        self.assertIn("not a check that ran on this one", str(caught.exception))

    def test_an_empty_required_set_is_refused(self):
        # Deriving the required set from the runs that exist would make the assertion tautological.
        with self.assertRaises(EmptyInput) as caught:
            audit([passing("unit")], required=[], commit=COMMIT)
        self.assertIn("required", str(caught.exception))

    def test_extra_runs_for_unrequired_checks_are_ignored(self):
        runs = [passing(name) for name in REQUIRED] + [passing("optional")]
        self.assertTrue(audit(runs, required=REQUIRED, commit=COMMIT).ok)


class AssertExecuted(unittest.TestCase):
    def test_raises_naming_the_check_and_the_commit(self):
        with self.assertRaises(Unsatisfied) as caught:
            assert_executed([passing("unit")], required=REQUIRED, commit=COMMIT)
        message = str(caught.exception)
        self.assertIn("2 of 3 required check(s)", message)
        self.assertIn(COMMIT, message)

    def test_a_satisfied_set_does_not_raise(self):
        assert_executed([passing(name) for name in REQUIRED], required=REQUIRED, commit=COMMIT)


class TheLatestRunDecides(unittest.TestCase):
    """Ruling 3: `started_at` orders the runs of one check on the commit, and the latest one decides."""

    def history(self, *security):
        return [passing("unit"), passing("lint")] + list(security)

    def test_ruling_3_a_later_failure_overrides_an_earlier_success(self):
        runs = self.history(passing("security", at=100.0), Run("security", COMMIT, COMPLETED, 200.0, FAILURE))
        report = audit(runs, required=REQUIRED, commit=COMMIT)
        self.assertEqual([d.check for d in report.of_kind(NOT_SUCCESSFUL)], ["security"])
        self.assertEqual(report.verdict, FAIL)

    def test_ruling_3_the_order_the_runs_are_listed_in_does_not_matter(self):
        later_failure = Run("security", COMMIT, COMPLETED, 200.0, FAILURE)
        for security in ([passing("security"), later_failure], [later_failure, passing("security")]):
            with self.subTest(order=[r.started_at for r in security]):
                self.assertFalse(audit(self.history(*security), required=REQUIRED, commit=COMMIT).ok)

    def test_ruling_3_an_in_progress_rerun_gives_not_completed(self):
        runs = self.history(passing("security", at=100.0), Run("security", COMMIT, IN_PROGRESS, 200.0))
        report = audit(runs, required=REQUIRED, commit=COMMIT)
        self.assertEqual([d.check for d in report.of_kind(NOT_COMPLETED)], ["security"])
        self.assertEqual(report.verdict, INCONCLUSIVE)

    def test_ruling_3_an_older_unfinished_run_does_not_hide_a_later_success(self):
        runs = self.history(Run("security", COMMIT, QUEUED, 100.0), passing("security", at=200.0))
        self.assertTrue(audit(runs, required=REQUIRED, commit=COMMIT).ok)

    def test_ruling_3_runs_that_began_together_must_all_succeed(self):
        runs = self.history(passing("security", at=100.0), Run("security", COMMIT, COMPLETED, 100.0, FAILURE))
        self.assertEqual(len(audit(runs, required=REQUIRED, commit=COMMIT).of_kind(NOT_SUCCESSFUL)), 1)

    def test_ruling_3_a_later_run_on_another_commit_does_not_displace_this_commits_run(self):
        runs = self.history(passing("security"), Run("security", "def456", COMPLETED, 900.0, FAILURE))
        self.assertTrue(audit(runs, required=REQUIRED, commit=COMMIT).ok)

    def test_a_start_time_that_is_not_a_finite_number_is_refused(self):
        for bad in (None, float("nan"), float("inf"), True, "100"):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    audit([Run("unit", COMMIT, COMPLETED, bad, SUCCESS)], required=["unit"], commit=COMMIT)

    def test_a_run_that_starts_after_now_is_refused_when_now_is_given(self):
        runs = [Run("unit", COMMIT, COMPLETED, 500.0, SUCCESS)]
        with self.assertRaises(InputError):
            audit(runs, required=["unit"], commit=COMMIT, now=400.0)
        self.assertTrue(audit(runs, required=["unit"], commit=COMMIT, now=500.0).ok)
        with self.assertRaises(InputError):
            audit(runs, required=["unit"], commit=COMMIT, now=float("nan"))


class VerdictsAndInputs(unittest.TestCase):
    def test_an_empty_history_is_inconclusive_never_pass(self):
        report = audit([], required=REQUIRED, commit=COMMIT)
        self.assertEqual((report.ok, report.verdict), (False, INCONCLUSIVE))

    def test_each_defect_kind_has_its_verdict(self):
        self.assertEqual(VERDICT_OF[NEVER_RAN], INCONCLUSIVE)
        self.assertEqual(VERDICT_OF[NOT_COMPLETED], INCONCLUSIVE)
        self.assertEqual(VERDICT_OF[WRONG_COMMIT], FAIL)
        self.assertEqual(VERDICT_OF[NOT_SUCCESSFUL], FAIL)

    def test_a_proven_failure_outranks_a_check_that_never_ran(self):
        report = audit([Run("unit", COMMIT, COMPLETED, 1.0, FAILURE)], required=["unit", "lint"], commit=COMMIT)
        self.assertEqual(report.verdict, FAIL)

    def test_assert_executed_carries_the_verdict_and_the_report(self):
        with self.assertRaises(Unsatisfied) as caught:
            assert_executed([], required=REQUIRED, commit=COMMIT)
        self.assertEqual(caught.exception.verdict, INCONCLUSIVE)
        self.assertEqual(len(caught.exception.result.defects), 3)

    def test_bad_input_is_an_input_error_and_nothing_else(self):
        run = passing("unit")
        for kwargs in ({"runs": "unit", "required": ["unit"]}, {"runs": None, "required": ["unit"]},
                       {"runs": [("unit", COMMIT)], "required": ["unit"]},
                       {"runs": [run], "required": "unit"}, {"runs": [run], "required": ["unit", "unit"]},
                       {"runs": [run], "required": [""]}, {"runs": [Run(None, COMMIT, COMPLETED, 1.0)],
                                                           "required": ["unit"]}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(InputError):
                    audit(commit=COMMIT, **kwargs)
        for commit in ("", "  ", None, 7):
            with self.subTest(commit=commit):
                with self.assertRaises(InputError):
                    audit([run], required=["unit"], commit=commit)


if __name__ == "__main__":
    unittest.main()
