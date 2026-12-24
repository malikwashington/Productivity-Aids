import unittest

from owner_sweep import (
    LIVE_OWNER,
    NO_MARKER,
    TOO_YOUNG,
    Candidate,
    apply,
    plan,
    require_clean,
)

ALIVE = frozenset({101})


def is_alive(pid):
    return pid in ALIVE


class LivenessBeatsAge(unittest.TestCase):
    def test_a_live_owner_is_never_removed_however_old(self):
        # The defining property: age is the wrong proxy for in-use, and a sweep
        # keyed on it deletes a running job's working set.
        decided = plan(
            [Candidate("work-1", 101, 86_400.0)], max_age_seconds=60, is_alive=is_alive
        )
        self.assertEqual(decided.removable, ())
        self.assertEqual(decided.reason_for("work-1"), LIVE_OWNER)
        self.assertIn("age is not evidence", decided.retained[0].detail)

    def test_a_dead_owner_past_the_window_is_removable(self):
        decided = plan(
            [Candidate("work-2", 999, 120.0)], max_age_seconds=60, is_alive=is_alive
        )
        self.assertEqual(decided.removable, ("work-2",))

    def test_a_dead_owner_inside_the_window_is_retained(self):
        decided = plan(
            [Candidate("work-2", 999, 30.0)], max_age_seconds=60, is_alive=is_alive
        )
        self.assertEqual(decided.reason_for("work-2"), TOO_YOUNG)

    def test_the_window_boundary_retains(self):
        decided = plan(
            [Candidate("work-2", 999, 60.0)], max_age_seconds=60, is_alive=is_alive
        )
        self.assertEqual(decided.removable, ())


class TheMarkerIsTheEvidence(unittest.TestCase):
    def test_an_unmarked_directory_is_retained_by_default(self):
        # Removing what cannot be shown to be abandoned is the destructive
        # direction of the guess.
        decided = plan(
            [Candidate("work-3", None, 86_400.0)], max_age_seconds=60, is_alive=is_alive
        )
        self.assertEqual(decided.reason_for("work-3"), NO_MARKER)
        self.assertIn("only evidence of abandonment", decided.retained[0].detail)

    def test_removing_unmarked_directories_can_be_opted_into(self):
        decided = plan(
            [Candidate("work-3", None, 86_400.0)],
            max_age_seconds=60,
            is_alive=is_alive,
            remove_unmarked=True,
        )
        self.assertEqual(decided.removable, ("work-3",))

    def test_an_unmarked_directory_inside_the_window_survives_even_then(self):
        decided = plan(
            [Candidate("work-3", None, 10.0)],
            max_age_seconds=60,
            is_alive=is_alive,
            remove_unmarked=True,
        )
        self.assertEqual(decided.removable, ())

    def test_the_marker_is_never_created_here(self):
        # Writing it at creation time is the caller's half of the contract; plan
        # takes candidates and no writer.
        decided = plan([], max_age_seconds=60, is_alive=is_alive)
        self.assertEqual((decided.removable, decided.retained), ((), ()))


class ALeakIsANamedFailure(unittest.TestCase):
    def test_a_removal_that_raises_comes_back_as_a_leak(self):
        # A failure must not be an omission from a success list: nobody counts a
        # list they did not write.
        decided = plan(
            [Candidate("a", 999, 120.0), Candidate("b", 999, 120.0)],
            max_age_seconds=60,
            is_alive=is_alive,
        )

        def remove(name):
            if name == "b":
                raise PermissionError("held open")

        outcome = apply(decided, remove=remove)
        self.assertEqual(outcome.removed, ("a",))
        self.assertEqual(len(outcome.leaked), 1)
        self.assertEqual(outcome.leaked[0].name, "b")
        self.assertIn("held open", outcome.leaked[0].error)
        self.assertFalse(outcome.ok)

    def test_a_clean_sweep_reports_no_leaks(self):
        decided = plan([Candidate("a", 999, 120.0)], max_age_seconds=60, is_alive=is_alive)
        outcome = apply(decided, remove=lambda name: None)
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.removed, ("a",))

    def test_only_the_planned_removals_are_attempted(self):
        attempted = []
        decided = plan(
            [Candidate("live", 101, 999.0), Candidate("dead", 999, 999.0)],
            max_age_seconds=60,
            is_alive=is_alive,
        )
        apply(decided, remove=attempted.append)
        self.assertEqual(attempted, ["dead"])


class InputValidation(unittest.TestCase):
    def test_a_negative_window_is_refused(self):
        with self.assertRaises(ValueError):
            plan([], max_age_seconds=-1, is_alive=is_alive)


class RequireClean(unittest.TestCase):
    def test_raises_with_both_counts(self):
        decided = plan([Candidate("a", 999, 120.0)], max_age_seconds=60, is_alive=is_alive)

        def remove(name):
            raise OSError("busy")

        with self.assertRaises(ValueError) as caught:
            require_clean(apply(decided, remove=remove))
        message = str(caught.exception)
        self.assertIn("1 directory(ies) leaked", message)
        self.assertIn("after removing 0", message)

    def test_a_clean_outcome_does_not_raise(self):
        decided = plan([Candidate("a", 999, 120.0)], max_age_seconds=60, is_alive=is_alive)
        require_clean(apply(decided, remove=lambda name: None))


if __name__ == "__main__":
    unittest.main()
