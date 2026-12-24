import unittest

from deploy_certify import (
    CERTIFIED,
    EMPTY,
    FAILED,
    NOT_SETTLED,
    TIMED_OUT,
    UNCHANGED,
    UNREADABLE,
    Observation,
    certify,
)

SUBMITTED = 1000.0
GOOD = ("ready",)
BAD = ("failed",)


def healthy(at, changed=SUBMITTED + 5, elements=3, state="ready"):
    return Observation(at, state, changed, elements, False)


def poll_sequence(start, count, step=15.0, **kwargs):
    return [healthy(start + index * step, **kwargs) for index in range(count)]


class TheStateMustHoldContinuously(unittest.TestCase):
    def test_a_state_held_through_the_settle_window_certifies(self):
        result = certify(
            poll_sequence(SUBMITTED + 15, 8),
            submitted_at=SUBMITTED,
            terminal_good=GOOD,
            settle_seconds=90,
        )
        self.assertEqual(result.status, CERTIFIED)
        self.assertGreaterEqual(result.settled_for, 90)

    def test_one_good_sample_is_not_enough(self):
        result = certify(
            [healthy(SUBMITTED + 15)],
            submitted_at=SUBMITTED,
            terminal_good=GOOD,
            settle_seconds=90,
        )
        self.assertEqual(result.status, NOT_SETTLED)

    def test_any_transition_restarts_the_settle_clock(self):
        observations = poll_sequence(SUBMITTED + 15, 5)
        observations.append(Observation(SUBMITTED + 90, "progressing", SUBMITTED + 5, 3))
        observations.extend(poll_sequence(SUBMITTED + 105, 3))
        result = certify(
            observations,
            submitted_at=SUBMITTED,
            terminal_good=GOOD,
            settle_seconds=90,
            deadline_seconds=1020,
        )
        self.assertEqual(result.status, NOT_SETTLED)

    def test_a_good_to_good_transition_also_restarts_the_clock(self):
        # Usually means a new attempt began.
        observations = poll_sequence(SUBMITTED + 15, 5) + poll_sequence(
            SUBMITTED + 90, 2, state="ready-again"
        )
        result = certify(
            observations,
            submitted_at=SUBMITTED,
            terminal_good=("ready", "ready-again"),
            settle_seconds=90,
            deadline_seconds=1020,
        )
        self.assertEqual(result.status, NOT_SETTLED)


class ItMustHaveChangedInThisRun(unittest.TestCase):
    def test_a_healthy_object_that_predates_the_submission_is_unchanged(self):
        # The defining property: it was fine already, and this run has not been
        # shown to have changed anything.
        result = certify(
            poll_sequence(SUBMITTED + 15, 8, changed=SUBMITTED - 86400),
            submitted_at=SUBMITTED,
            terminal_good=GOOD,
            settle_seconds=90,
        )
        self.assertEqual(result.status, UNCHANGED)
        self.assertIn("fine already", result.reason)

    def test_a_missing_change_time_is_also_unchanged(self):
        observations = [
            Observation(SUBMITTED + 15 + index * 15, "ready", None, 3) for index in range(8)
        ]
        result = certify(
            observations, submitted_at=SUBMITTED, terminal_good=GOOD, settle_seconds=90
        )
        self.assertEqual(result.status, UNCHANGED)

    def test_unchanged_can_be_allowed_and_then_says_so(self):
        result = certify(
            poll_sequence(SUBMITTED + 15, 8, changed=SUBMITTED - 10),
            submitted_at=SUBMITTED,
            terminal_good=GOOD,
            settle_seconds=90,
            allow_unchanged=True,
        )
        self.assertEqual(result.status, CERTIFIED)
        self.assertIn("NOT shown to have changed", result.reason)


class EmptyObjectsDoNotCertify(unittest.TestCase):
    def test_an_object_with_no_elements_is_empty(self):
        result = certify(
            poll_sequence(SUBMITTED + 15, 8, elements=0),
            submitted_at=SUBMITTED,
            terminal_good=GOOD,
            settle_seconds=90,
        )
        self.assertEqual(result.status, EMPTY)
        self.assertIn("serves nothing", result.reason)

    def test_a_scaffolding_only_object_is_empty(self):
        observations = [
            Observation(SUBMITTED + 15 + index * 15, "ready", SUBMITTED + 5, 2, True)
            for index in range(8)
        ]
        result = certify(
            observations, submitted_at=SUBMITTED, terminal_good=GOOD, settle_seconds=90
        )
        self.assertEqual(result.status, EMPTY)


class UnreadableStatesKeepPolling(unittest.TestCase):
    def test_an_unreadable_sample_breaks_continuity_rather_than_failing(self):
        observations = (
            poll_sequence(SUBMITTED + 15, 4)
            + [Observation(SUBMITTED + 75, None)]
            + poll_sequence(SUBMITTED + 90, 3)
        )
        result = certify(
            observations,
            submitted_at=SUBMITTED,
            terminal_good=GOOD,
            settle_seconds=90,
            deadline_seconds=1020,
        )
        self.assertEqual(result.status, NOT_SETTLED)

    def test_an_entirely_unreadable_sequence_can_never_certify(self):
        observations = [Observation(SUBMITTED + index * 15, None) for index in range(4)]
        result = certify(
            observations, submitted_at=SUBMITTED, terminal_good=GOOD, settle_seconds=90
        )
        self.assertEqual(result.status, UNREADABLE)
        self.assertIn("absence of an observation", result.reason)


class TerminalFailure(unittest.TestCase):
    def test_a_terminal_bad_state_fails_immediately(self):
        observations = poll_sequence(SUBMITTED + 15, 2) + [
            Observation(SUBMITTED + 45, "failed", SUBMITTED + 5, 3)
        ]
        result = certify(
            observations,
            submitted_at=SUBMITTED,
            terminal_good=GOOD,
            terminal_bad=BAD,
            settle_seconds=90,
        )
        self.assertEqual(result.status, FAILED)


class Deadline(unittest.TestCase):
    def test_a_sequence_past_the_deadline_times_out(self):
        observations = [
            Observation(SUBMITTED + index * 15, "progressing") for index in range(80)
        ]
        result = certify(
            observations,
            submitted_at=SUBMITTED,
            terminal_good=GOOD,
            settle_seconds=90,
            deadline_seconds=1020,
        )
        self.assertEqual(result.status, TIMED_OUT)

    def test_no_observations_certifies_nothing(self):
        result = certify([], submitted_at=SUBMITTED, terminal_good=GOOD)
        self.assertEqual(result.status, NOT_SETTLED)
        self.assertIn("nothing was watched", result.reason)


class Configuration(unittest.TestCase):
    def test_a_deadline_inside_the_settle_window_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            certify(
                poll_sequence(SUBMITTED, 2),
                submitted_at=SUBMITTED,
                terminal_good=GOOD,
                settle_seconds=90,
                deadline_seconds=60,
            )
        self.assertIn("can never hold long enough", str(caught.exception))

    def test_no_terminal_good_state_is_refused(self):
        with self.assertRaises(ValueError):
            certify(poll_sequence(SUBMITTED, 2), submitted_at=SUBMITTED, terminal_good=())


if __name__ == "__main__":
    unittest.main()
