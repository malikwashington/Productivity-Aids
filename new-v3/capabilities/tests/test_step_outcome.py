"""Tests for step_outcome.

The defining behaviours: a dependent step runs after a SKIPPED dependency but not after a FAILED one
(both common shortcuts get exactly one of these wrong), and a pipeline where a required step was
skipped does not report success. A suite checking only success/failure would pass against
"run if succeeded", which blocks the whole pipeline behind any optional stage.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import step_outcome as so  # noqa: E402


class TestMayRun(unittest.TestCase):
    def test_a_skipped_dependency_does_not_block(self):
        """The defining behaviour: 'run if succeeded' wrongly blocks here."""
        self.assertTrue(so.may_run([so.SKIPPED]))

    def test_a_failed_dependency_blocks(self):
        """The defining behaviour: 'run regardless' wrongly proceeds here, and ships something."""
        self.assertFalse(so.may_run([so.FAILED]))

    def test_a_cancelled_dependency_blocks(self):
        """What it did is unknown, and an unknown partial effect is the worst thing to build on."""
        self.assertFalse(so.may_run([so.CANCELLED]))

    def test_success_and_skipped_together_do_not_block(self):
        self.assertTrue(so.may_run([so.SUCCESS, so.SKIPPED, so.SUCCESS]))

    def test_one_failure_among_successes_blocks(self):
        self.assertFalse(so.may_run([so.SUCCESS, so.SKIPPED, so.FAILED]))

    def test_no_dependencies_may_run(self):
        self.assertTrue(so.may_run([]))

    def test_an_unknown_outcome_raises_rather_than_allowing(self):
        """An orchestrator's extra state must not fall through to 'may run'."""
        with self.assertRaises(ValueError):
            so.may_run(["timed_out"])


class TestSkippedIsNotSuccess(unittest.TestCase):
    def test_a_skipped_required_step_fails_the_run(self):
        """The defining behaviour: every tick green, and the work did not happen."""
        got = so.roll_up(
            {"gate": so.SUCCESS, "deploy": so.SKIPPED}, required=["deploy"]
        )
        self.assertEqual(got.verdict, so.FAILED)
        self.assertEqual(got.missing_required, ["deploy"])
        self.assertFalse(got.ok)

    def test_a_skipped_optional_step_does_not(self):
        got = so.roll_up({"gate": so.SUCCESS, "extras": so.SKIPPED})
        self.assertEqual(got.verdict, so.SUCCESS)
        self.assertEqual(got.skipped, ["extras"])

    def test_a_run_where_nothing_ran_is_skipped_not_successful(self):
        """A run that did nothing has demonstrated nothing."""
        got = so.roll_up({"a": so.SKIPPED, "b": so.SKIPPED})
        self.assertEqual(got.verdict, so.SKIPPED)
        self.assertFalse(got.ok)

    def test_an_empty_pipeline_is_skipped(self):
        self.assertEqual(so.roll_up({}).verdict, so.SKIPPED)

    def test_a_required_step_that_never_reported_raises(self):
        """The most serious version of the bug: declared essential and never even scheduled."""
        with self.assertRaises(ValueError) as caught:
            so.roll_up({"gate": so.SUCCESS}, required=["deploy"])
        self.assertIn("no outcome at all", str(caught.exception))


class TestRollup(unittest.TestCase):
    def test_a_failure_dominates(self):
        got = so.roll_up({"a": so.SUCCESS, "b": so.FAILED, "c": so.SKIPPED})
        self.assertEqual(got.verdict, so.FAILED)
        self.assertEqual(got.failed, ["b"])

    def test_a_cancellation_is_a_failure(self):
        self.assertEqual(so.roll_up({"a": so.CANCELLED}).verdict, so.FAILED)

    def test_a_clean_run_succeeds(self):
        got = so.roll_up({"a": so.SUCCESS, "b": so.SUCCESS})
        self.assertEqual(got.verdict, so.SUCCESS)
        self.assertEqual(got.ran, ["a", "b"])
        self.assertTrue(got.ok)

    def test_groups_are_sorted(self):
        got = so.roll_up({"z": so.SUCCESS, "a": so.SUCCESS})
        self.assertEqual(got.ran, ["a", "z"])

    def test_an_unknown_outcome_raises(self):
        with self.assertRaises(ValueError):
            so.roll_up({"a": "partial"})


class TestSummarise(unittest.TestCase):
    def test_the_summary_names_the_skipped_stage(self):
        """'Which stage was skipped' is the first question anyone asks."""
        line = so.summarise({"accelerators": so.SKIPPED, "bundles": so.SUCCESS})
        self.assertIn("skipped: accelerators", line)
        self.assertIn("ran: bundles", line)

    def test_the_summary_leads_with_the_verdict(self):
        self.assertTrue(so.summarise({"a": so.SUCCESS}).startswith("verdict: success"))

    def test_the_summary_calls_out_a_required_skip(self):
        line = so.summarise({"deploy": so.SKIPPED}, required=["deploy"])
        self.assertIn("required but skipped: deploy", line)
        self.assertIn("verdict: failed", line)

    def test_a_failure_is_named(self):
        line = so.summarise({"a": so.FAILED})
        self.assertIn("failed: a", line)


class TestVocabulary(unittest.TestCase):
    def test_the_four_outcomes_are_distinct(self):
        self.assertEqual(len(set(so.OUTCOMES)), 4)

    def test_skipped_is_neither_success_nor_failure(self):
        self.assertNotEqual(so.SKIPPED, so.SUCCESS)
        self.assertNotEqual(so.SKIPPED, so.FAILED)


if __name__ == "__main__":
    unittest.main()
