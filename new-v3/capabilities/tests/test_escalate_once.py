import unittest

from escalate_once import (
    ALERT,
    RECORD_ONLY,
    SUPPRESS,
    age_of,
    observe,
    open_pairs,
    recover,
)

WINDOW = 86_400.0


def see(state, *, occurrence, now, remindable=True):
    return observe(
        state,
        subject="dataset-a",
        rule="freshness",
        occurrence=occurrence,
        now=now,
        reminder_seconds=WINDOW,
        remindable=remindable,
    )


class AlertOnWhatIsNew(unittest.TestCase):
    def test_a_new_pair_alerts(self):
        _, decision = see({}, occurrence="run-1", now=0)
        self.assertEqual(decision.action, ALERT)
        self.assertTrue(decision.send)
        self.assertIn("new (subject, rule) pair", decision.reason)

    def test_a_new_occurrence_of_an_open_pair_alerts(self):
        state, _ = see({}, occurrence="run-1", now=0)
        _, decision = see(state, occurrence="run-2", now=100)
        self.assertEqual(decision.action, ALERT)
        self.assertIn("new occurrence", decision.reason)

    def test_the_same_occurrence_restated_is_suppressed(self):
        state, _ = see({}, occurrence="run-1", now=0)
        _, decision = see(state, occurrence="run-1", now=100)
        self.assertEqual(decision.action, SUPPRESS)
        self.assertIn("restated", decision.reason)

    def test_identity_is_the_pair_plus_the_occurrence_not_the_text(self):
        # Text drifts, and then every alert looks new.
        state, _ = see({}, occurrence="run-1", now=0)
        _, decision = see(state, occurrence="run-1", now=100)
        self.assertFalse(decision.send)

    def test_an_occurrence_identity_is_required(self):
        with self.assertRaises(ValueError):
            see({}, occurrence="", now=0)

    def test_both_the_subject_and_the_rule_must_be_named(self):
        with self.assertRaises(ValueError):
            observe({}, subject="", rule="r", occurrence="o", now=0, reminder_seconds=WINDOW)


class TheReminderWindow(unittest.TestCase):
    def test_an_open_pair_past_the_window_alerts_again(self):
        state, _ = see({}, occurrence="run-1", now=0)
        _, decision = see(state, occurrence="run-1", now=WINDOW + 1)
        self.assertEqual(decision.action, ALERT)
        self.assertIn("past the", decision.reason)

    def test_the_window_restarts_from_the_last_alert(self):
        state, _ = see({}, occurrence="run-1", now=0)
        state, _ = see(state, occurrence="run-1", now=WINDOW + 1)
        _, decision = see(state, occurrence="run-1", now=WINDOW + 100)
        self.assertEqual(decision.action, SUPPRESS)

    def test_a_non_positive_window_is_refused(self):
        with self.assertRaises(ValueError):
            observe(
                {},
                subject="s",
                rule="r",
                occurrence="o",
                now=0,
                reminder_seconds=0,
            )


class NonRemindableBreaches(unittest.TestCase):
    def test_a_breach_that_cannot_be_cleared_is_never_reminded(self):
        # The defining property: four identical messages in a day mute the whole
        # channel, including the alerts that are not identical.
        state, first = see({}, occurrence="run-1", now=0, remindable=False)
        self.assertEqual(first.action, ALERT)
        for moment in (WINDOW + 1, 2 * WINDOW + 1, 3 * WINDOW + 1):
            state, decision = see(state, occurrence="run-1", now=moment, remindable=False)
            self.assertEqual(decision.action, SUPPRESS)
        self.assertIn("pure noise", decision.reason)

    def test_a_new_occurrence_still_alerts_even_when_non_remindable(self):
        state, _ = see({}, occurrence="run-1", now=0, remindable=False)
        _, decision = see(state, occurrence="run-2", now=100, remindable=False)
        self.assertEqual(decision.action, ALERT)

    def test_the_declaration_travels_with_the_breach(self):
        state, _ = see({}, occurrence="run-1", now=0, remindable=False)
        state, _ = see(state, occurrence="run-1", now=WINDOW + 1, remindable=True)
        _, decision = see(state, occurrence="run-1", now=3 * WINDOW, remindable=True)
        self.assertEqual(decision.action, ALERT)


class RecoveryIsNeverAnAlert(unittest.TestCase):
    def test_closing_a_pair_records_rather_than_sends(self):
        state, _ = see({}, occurrence="run-1", now=0)
        state, decision = recover(state, subject="dataset-a", rule="freshness", now=WINDOW)
        self.assertEqual(decision.action, RECORD_ONLY)
        self.assertFalse(decision.send)
        self.assertIn("never sent", decision.reason)

    def test_the_pair_is_closed(self):
        state, _ = see({}, occurrence="run-1", now=0)
        state, _ = recover(state, subject="dataset-a", rule="freshness", now=WINDOW)
        self.assertEqual(open_pairs(state), ())

    def test_recovering_an_unopened_pair_records_only(self):
        _, decision = recover({}, subject="dataset-a", rule="freshness", now=0)
        self.assertEqual(decision.action, RECORD_ONLY)
        self.assertIn("nothing to close", decision.reason)

    def test_a_reopened_pair_alerts_as_new(self):
        state, _ = see({}, occurrence="run-1", now=0)
        state, _ = recover(state, subject="dataset-a", rule="freshness", now=WINDOW)
        _, decision = see(state, occurrence="run-1", now=2 * WINDOW)
        self.assertEqual(decision.action, ALERT)


class OperationalSurface(unittest.TestCase):
    def test_open_pairs_are_listable_without_alerting(self):
        state, _ = see({}, occurrence="run-1", now=0)
        self.assertEqual(open_pairs(state), (("dataset-a", "freshness"),))

    def test_the_age_of_an_open_pair_is_available(self):
        state, _ = see({}, occurrence="run-1", now=0)
        self.assertEqual(
            age_of(state, subject="dataset-a", rule="freshness", now=WINDOW), WINDOW
        )

    def test_a_closed_pair_has_no_age(self):
        self.assertIsNone(age_of({}, subject="dataset-a", rule="freshness", now=0))


if __name__ == "__main__":
    unittest.main()
