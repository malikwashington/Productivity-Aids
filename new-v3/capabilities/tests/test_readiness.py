"""Tests for readiness.

The defining behaviours: all required signals must be present (present-but-empty is not ready), no
forbidden signal may be present (a spinner is invisible to any check that only looks for good news),
and a single ready sample is not enough. A suite checking one positive signal would pass against
`document.readyState === 'complete'`, which is the flaky-test generator.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import readiness as rd  # noqa: E402

RULE = rd.Readiness(
    required=["loaded", "has_body", "has_text"],
    forbidden=["spinner_visible"],
)

GOOD = {"loaded": True, "has_body": True, "has_text": True, "spinner_visible": False}


def sample(**overrides):
    return {**GOOD, **overrides}


class TestAllRequiredSignals(unittest.TestCase):
    def test_present_but_unpopulated_is_not_ready(self):
        """The defining behaviour: loaded is necessary and never sufficient."""
        got = RULE.check(sample(has_text=False))
        self.assertFalse(got.ready)
        self.assertEqual(got.missing, ["has_text"])

    def test_every_missing_signal_is_reported(self):
        got = RULE.check(sample(has_body=False, has_text=False))
        self.assertEqual(got.missing, ["has_body", "has_text"])

    def test_an_unobserved_signal_counts_as_missing(self):
        """The commonest way a readiness check silently stops checking anything."""
        got = RULE.check({"loaded": True, "spinner_visible": False})
        self.assertEqual(got.missing, ["has_body", "has_text"])

    def test_all_present_with_nothing_forbidden_is_ready(self):
        self.assertTrue(RULE.check(GOOD).ready)


class TestForbiddenSignals(unittest.TestCase):
    def test_a_busy_signal_blocks_despite_every_positive_signal(self):
        """The defining behaviour: the signal that matters, invisible to a positive-only check."""
        got = RULE.check(sample(spinner_visible=True))
        self.assertFalse(got.ready)
        self.assertEqual(got.blocking, ["spinner_visible"])
        self.assertEqual(got.missing, [])

    def test_missing_and_blocking_are_reported_separately(self):
        """'Still starting' and 'busy' are different situations with different waits."""
        got = RULE.check(sample(has_text=False, spinner_visible=True))
        self.assertEqual(got.missing, ["has_text"])
        self.assertEqual(got.blocking, ["spinner_visible"])

    def test_the_reason_names_both_groups(self):
        got = RULE.check(sample(has_text=False, spinner_visible=True))
        self.assertIn("missing: has_text", got.reason)
        self.assertIn("blocked by: spinner_visible", got.reason)

    def test_a_ready_verdict_says_ready(self):
        self.assertEqual(RULE.check(GOOD).reason, "ready")


class TestConsecutiveSamples(unittest.TestCase):
    def test_one_ready_sample_among_unready_ones_does_not_settle(self):
        """The defining behaviour: a flicker must not count as settled."""
        samples = [sample(has_text=False), GOOD, sample(spinner_visible=True), GOOD]
        self.assertFalse(RULE.settled(samples, consecutive=2))

    def test_two_consecutive_ready_samples_settle(self):
        samples = [sample(has_text=False), GOOD, GOOD]
        self.assertTrue(RULE.settled(samples, consecutive=2))

    def test_a_flicker_resets_the_run(self):
        samples = [GOOD, sample(spinner_visible=True), GOOD]
        self.assertFalse(RULE.settled(samples, consecutive=2))

    def test_a_longer_run_can_be_required(self):
        self.assertFalse(RULE.settled([GOOD, GOOD], consecutive=3))
        self.assertTrue(RULE.settled([GOOD, GOOD, GOOD], consecutive=3))

    def test_one_sample_is_allowed_but_deliberate(self):
        """The behaviour this exists to improve on, available if chosen explicitly."""
        self.assertTrue(RULE.settled([GOOD], consecutive=1))

    def test_no_samples_never_settles(self):
        self.assertFalse(RULE.settled([], consecutive=1))

    def test_zero_consecutive_raises(self):
        with self.assertRaises(ValueError):
            RULE.settled([GOOD], consecutive=0)


class TestFirstSettled(unittest.TestCase):
    def test_it_reports_when_settling_completed(self):
        """The number that says whether a timeout is generous or marginal."""
        samples = [sample(has_text=False), GOOD, GOOD, GOOD]
        self.assertEqual(RULE.first_settled(samples, consecutive=2), 2)

    def test_it_is_none_when_never_settled(self):
        self.assertIsNone(RULE.first_settled([GOOD, sample(spinner_visible=True)], consecutive=2))

    def test_the_module_function_agrees(self):
        samples = [GOOD, GOOD]
        self.assertEqual(rd.first_settled_index(samples, RULE, consecutive=2), 1)


class TestExplain(unittest.TestCase):
    def test_it_reports_the_final_state(self):
        """An early failure is usually 'still starting'; the final state is what to act on."""
        samples = [sample(has_body=False), sample(spinner_visible=True)]
        self.assertIn("blocked by: spinner_visible", RULE.explain(samples))

    def test_no_samples_is_said_plainly(self):
        self.assertEqual(RULE.explain([]), "no samples were taken")


class TestRuleGuards(unittest.TestCase):
    def test_a_rule_with_no_signals_is_refused(self):
        """Satisfied by anything, including a thing that is not there."""
        with self.assertRaises(ValueError):
            rd.Readiness(required=[], forbidden=[])

    def test_a_signal_cannot_be_both_required_and_forbidden(self):
        with self.assertRaises(ValueError) as caught:
            rd.Readiness(required=["x"], forbidden=["x"])
        self.assertIn("never be satisfied", str(caught.exception))

    def test_forbidden_only_rules_are_allowed(self):
        rule = rd.Readiness(required=[], forbidden=["busy"])
        self.assertTrue(rule.check({"busy": False}).ready)
        self.assertFalse(rule.check({"busy": True}).ready)

    def test_extra_observed_signals_are_ignored(self):
        """A caller should collect more diagnostics than it gates on."""
        self.assertTrue(RULE.check(sample(request_count=17, colour="blue")).ready)


if __name__ == "__main__":
    unittest.main()
