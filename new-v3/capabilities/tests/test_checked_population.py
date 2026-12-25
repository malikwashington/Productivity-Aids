"""Tests for checked_population.

The defining behaviours: discovering too little is a failure rather than a pass, and the population is
pinned so a NEW subject forces a decision. The census half is the one nothing had — the floor catches
the collapse to zero; only the census catches the subject that was never added.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import checked_population as cp  # noqa: E402

WHY = "the estate has had at least 40 workflows since 2026"


class TestFloor(unittest.TestCase):
    def test_discovering_nothing_is_a_failure(self):
        """The defining behaviour: zero findings over zero subjects is not a pass."""
        with self.assertRaises(cp.Vacuous) as caught:
            cp.checked("workflow scan", [], floor=40, reason=WHY)
        self.assertIn("treat this as a failure, not a pass", str(caught.exception))

    def test_discovering_too_few_is_a_failure(self):
        with self.assertRaises(cp.Vacuous):
            cp.checked("workflow scan", range(39), floor=40, reason=WHY)

    def test_meeting_the_floor_returns_the_items(self):
        got = cp.checked("workflow scan", range(40), floor=40, reason=WHY)
        self.assertEqual(len(got), 40)

    def test_the_reason_is_carried_into_the_error(self):
        """So the next person knows whether to fix the discovery or move the number."""
        with self.assertRaises(cp.Vacuous) as caught:
            cp.checked("scan", [], floor=5, reason=WHY)
        self.assertIn(WHY, str(caught.exception))

    def test_a_floor_of_zero_is_refused(self):
        """A floor that can be zero will be set to zero to turn a red build green."""
        with self.assertRaises(ValueError) as caught:
            cp.checked("scan", [], floor=0, reason=WHY)
        self.assertIn("examined nothing", str(caught.exception))

    def test_a_floor_without_a_reason_is_refused(self):
        with self.assertRaises(ValueError):
            cp.checked("scan", range(5), floor=1, reason="")

    def test_it_consumes_an_iterator_once(self):
        got = cp.checked("scan", iter(["a", "b"]), floor=2, reason=WHY)
        self.assertEqual(got, ["a", "b"])

    def test_it_is_an_assertion_error_so_it_reads_as_a_defect_in_the_check(self):
        self.assertTrue(issubclass(cp.Vacuous, AssertionError))


class TestCensus(unittest.TestCase):
    def test_a_new_subject_forces_a_decision(self):
        """The defining behaviour: the floor cannot see this, because the old population passed."""
        with self.assertRaises(cp.CensusChanged) as caught:
            cp.census("environments", ["dev", "uat", "prod", "sandbox"],
                      expected=["dev", "uat", "prod"])
        self.assertEqual(caught.exception.added, ["sandbox"])
        self.assertEqual(caught.exception.removed, [])

    def test_a_vanished_subject_also_forces_a_decision(self):
        """Either a deletion nobody confirmed, or a discovery that silently stopped working."""
        with self.assertRaises(cp.CensusChanged) as caught:
            cp.census("environments", ["dev", "prod"], expected=["dev", "uat", "prod"])
        self.assertEqual(caught.exception.removed, ["uat"])
        self.assertEqual(caught.exception.added, [])

    def test_both_directions_at_once_are_reported(self):
        with self.assertRaises(cp.CensusChanged) as caught:
            cp.census("envs", ["dev", "sandbox"], expected=["dev", "uat"])
        self.assertEqual((caught.exception.added, caught.exception.removed), (["sandbox"], ["uat"]))

    def test_an_exact_match_passes(self):
        self.assertIsNone(cp.census("envs", ["prod", "dev"], expected=["dev", "prod"]))

    def test_order_does_not_matter(self):
        self.assertIsNone(cp.census("envs", ["c", "a", "b"], expected=["a", "b", "c"]))

    def test_duplicates_in_the_discovery_do_not_break_it(self):
        self.assertIsNone(cp.census("envs", ["dev", "dev"], expected=["dev"]))

    def test_an_empty_expected_set_is_refused(self):
        """An empty expected set makes the census vacuous."""
        with self.assertRaises(ValueError):
            cp.census("envs", ["dev"], expected=[])

    def test_the_message_says_what_to_do(self):
        with self.assertRaises(cp.CensusChanged) as caught:
            cp.census("envs", ["dev", "new"], expected=["dev"])
        self.assertIn("Record evidence for each new subject", str(caught.exception))

    def test_it_is_a_vacuous_subclass(self):
        """The consequence is the same: the verdict covers the wrong population."""
        self.assertTrue(issubclass(cp.CensusChanged, cp.Vacuous))


class TestReport(unittest.TestCase):
    def test_the_denominator_is_always_present(self):
        """'OK: 0 bad' tells a reader nothing; the denominator is the evidence."""
        line = cp.report("scan", list(range(412)), [])
        self.assertIn("412 checked", line)
        self.assertIn("0 bad", line)

    def test_failures_flip_the_verdict(self):
        self.assertTrue(cp.report("scan", [1, 2], ["bad"]).startswith("FAIL"))

    def test_a_clean_run_says_ok(self):
        self.assertTrue(cp.report("scan", [1], []).startswith("OK"))

    def test_skips_are_shown_when_present(self):
        self.assertIn("3 skipped", cp.report("scan", [1], [], skipped=3))

    def test_skips_are_omitted_when_zero(self):
        self.assertNotIn("skipped", cp.report("scan", [1], []))

    def test_it_returns_rather_than_prints(self):
        """So the caller attaches its own correlation id and level."""
        self.assertIsInstance(cp.report("scan", [], []), str)


class TestTogether(unittest.TestCase):
    def test_the_two_halves_catch_different_failures(self):
        """A collapse to zero, and a subject that was never added."""
        expected = ["dev", "uat", "prod"]

        with self.assertRaises(cp.Vacuous):
            cp.checked("envs", [], floor=3, reason="three environments exist")

        # The floor is satisfied, and the population is still wrong.
        discovered = ["dev", "uat", "sandbox"]
        cp.checked("envs", discovered, floor=3, reason="three environments exist")
        with self.assertRaises(cp.CensusChanged):
            cp.census("envs", discovered, expected=expected)


if __name__ == "__main__":
    unittest.main()
