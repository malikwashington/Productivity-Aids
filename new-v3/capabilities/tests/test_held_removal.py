import unittest

from held_removal import CLEARED, HOLD, RELEASE, describe, observe

SOURCES = ("catalogue", "ledger")


def sighting(hold, *, now, digest="set-a", decision="remove", complete=True, read=SOURCES):
    return observe(
        hold,
        subject="subject-1",
        decision=decision,
        set_digest=digest,
        complete=complete,
        sources_read=read,
        named_sources=SOURCES,
        now=now,
    )


class RepeatedConfirmationIsRequired(unittest.TestCase):
    def test_the_first_sighting_holds(self):
        outcome = sighting(None, now=100)
        self.assertEqual(outcome.action, HOLD)
        self.assertEqual(outcome.hold.consecutive, 1)
        self.assertFalse(outcome.may_act)

    def test_the_third_consecutive_sighting_releases(self):
        hold = sighting(None, now=100).hold
        hold = sighting(hold, now=200).hold
        outcome = sighting(hold, now=300)
        self.assertEqual(outcome.action, RELEASE)
        self.assertTrue(outcome.may_act)

    def test_the_required_count_is_configurable_and_must_exceed_one(self):
        with self.assertRaises(ValueError) as caught:
            observe(
                None,
                subject="s",
                decision="remove",
                set_digest="d",
                complete=True,
                sources_read=SOURCES,
                named_sources=SOURCES,
                now=1,
                required_consecutive=1,
            )
        self.assertIn("read artifact", str(caught.exception))


class TheSetIdentityCarriesTheCount(unittest.TestCase):
    def test_a_changed_set_restarts_the_count(self):
        # Three confirmations over three different sets is three decisions each
        # confirmed once.
        hold = sighting(None, now=100).hold
        hold = sighting(hold, now=200).hold
        outcome = sighting(hold, now=300, digest="set-b")
        self.assertEqual(outcome.action, HOLD)
        self.assertEqual(outcome.hold.consecutive, 1)
        self.assertIn("the set changed", outcome.reason)

    def test_a_changed_decision_restarts_the_count(self):
        hold = sighting(None, now=100).hold
        outcome = sighting(hold, now=200, decision="archive")
        self.assertEqual(outcome.hold.consecutive, 1)
        self.assertIn("decision changed", outcome.reason)

    def test_a_changed_subject_restarts_the_count(self):
        hold = sighting(None, now=100).hold
        outcome = observe(
            hold,
            subject="subject-2",
            decision="remove",
            set_digest="set-a",
            complete=True,
            sources_read=SOURCES,
            named_sources=SOURCES,
            now=200,
        )
        self.assertEqual(outcome.hold.consecutive, 1)


class IncompleteReadsCannotConfirm(unittest.TestCase):
    def test_an_incomplete_read_never_advances_the_count(self):
        # A confirmation drawn from a partial read is the original error repeated
        # with more confidence.
        hold = sighting(None, now=100).hold
        outcome = sighting(hold, now=200, complete=False)
        self.assertEqual(outcome.action, HOLD)
        self.assertEqual(outcome.hold.consecutive, 1)
        self.assertIn("more confidence", outcome.reason)

    def test_a_source_never_reached_is_an_incomplete_read(self):
        hold = sighting(None, now=100).hold
        outcome = sighting(hold, now=200, read=("catalogue",))
        self.assertEqual(outcome.hold.consecutive, 1)
        self.assertIn("ledger", outcome.reason)

    def test_an_incomplete_first_read_does_not_open_a_hold(self):
        outcome = sighting(None, now=100, complete=False)
        self.assertEqual(outcome.action, HOLD)
        self.assertIsNone(outcome.hold)


class AFlapResetsTheChain(unittest.TestCase):
    def test_no_conclusion_clears_the_hold_rather_than_pausing_it(self):
        hold = sighting(None, now=100).hold
        hold = sighting(hold, now=200).hold
        cleared = sighting(hold, now=300, decision=None)
        self.assertEqual(cleared.action, CLEARED)
        self.assertIsNone(cleared.hold)

        # The chain starts again rather than resuming at two.
        resumed = sighting(cleared.hold, now=400)
        self.assertEqual(resumed.hold.consecutive, 1)


class MinimumHoldTime(unittest.TestCase):
    def test_a_time_floor_can_delay_a_release(self):
        hold = observe(
            None,
            subject="s",
            decision="remove",
            set_digest="d",
            complete=True,
            sources_read=SOURCES,
            named_sources=SOURCES,
            now=100,
            minimum_hold_seconds=3600,
        ).hold
        for moment in (110, 120):
            outcome = observe(
                hold,
                subject="s",
                decision="remove",
                set_digest="d",
                complete=True,
                sources_read=SOURCES,
                named_sources=SOURCES,
                now=moment,
                minimum_hold_seconds=3600,
            )
            hold = outcome.hold
        self.assertEqual(outcome.action, HOLD)
        self.assertIn("held only", outcome.reason)

    def test_the_floor_is_measured_from_first_sight(self):
        hold = sighting(None, now=100).hold
        hold = sighting(hold, now=200).hold
        outcome = observe(
            hold,
            subject="subject-1",
            decision="remove",
            set_digest="set-a",
            complete=True,
            sources_read=SOURCES,
            named_sources=SOURCES,
            now=4000,
            minimum_hold_seconds=3600,
        )
        self.assertEqual(outcome.action, RELEASE)


class Describe(unittest.TestCase):
    def test_a_hold_renders_for_an_operational_surface(self):
        hold = sighting(None, now=100).hold
        line = describe(hold)
        self.assertIn("subject-1", line)
        self.assertIn("1 of 3", line)

    def test_no_hold_renders(self):
        self.assertEqual(describe(None), "no hold")


if __name__ == "__main__":
    unittest.main()
