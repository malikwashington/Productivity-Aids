"""Offline, deterministic tests for the extracted capabilities.

Each capability's defining behaviour -- the thing that makes it worth pasting -- gets a test that
would fail if that behaviour were removed. The silent-success cases are the point: empty input must
not read as pass, and an unsealed record must not read as unchanged.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import verdict_rollup as vr  # noqa: E402


class TestWorst(unittest.TestCase):
    def test_empty_is_inconclusive_not_pass(self):
        """The defining behaviour: nothing examined is never a clean bill of health."""
        self.assertEqual(vr.worst([]), vr.INCONCLUSIVE)

    def test_single_fail_is_never_diluted(self):
        statuses = [vr.PASS] * 100 + [vr.FAIL]
        self.assertEqual(vr.worst(statuses), vr.FAIL)

    def test_inconclusive_outranks_observation_but_not_fail(self):
        self.assertEqual(vr.worst([vr.OBSERVATION, vr.INCONCLUSIVE]), vr.INCONCLUSIVE)
        self.assertEqual(vr.worst([vr.INCONCLUSIVE, vr.FAIL]), vr.FAIL)

    def test_distinct_statuses_survive(self):
        self.assertEqual(
            vr.worst([vr.PASS, vr.APPROVED_EXCLUSION]), vr.APPROVED_EXCLUSION
        )

    def test_unknown_status_raises_rather_than_ranking_as_pass(self):
        with self.assertRaises(ValueError) as ctx:
            vr.worst([vr.PASS, "PASSED"])
        self.assertIn("PASSED", str(ctx.exception))


class TestBand(unittest.TestCase):
    def test_lower_is_better_edges(self):
        kw = {"pass_within": 0.0, "observation_within": 0.05}
        self.assertEqual(vr.band(0.0, **kw), vr.PASS)
        self.assertEqual(vr.band(0.05, **kw), vr.OBSERVATION)
        self.assertEqual(vr.band(0.051, **kw), vr.FAIL)

    def test_higher_is_better_edges(self):
        kw = {"pass_within": 0.999, "observation_within": 0.90, "higher_is_better": True}
        self.assertEqual(vr.band(0.999, **kw), vr.PASS)
        self.assertEqual(vr.band(0.95, **kw), vr.OBSERVATION)
        self.assertEqual(vr.band(0.90, **kw), vr.FAIL)

    def test_reversed_edges_raise(self):
        with self.assertRaises(ValueError):
            vr.band(0.5, pass_within=0.9, observation_within=0.1)
        with self.assertRaises(ValueError):
            vr.band(0.5, pass_within=0.1, observation_within=0.9, higher_is_better=True)


class TestRollup(unittest.TestCase):
    def test_counts_accompany_the_verdict(self):
        overall, counts = vr.rollup(
            [("a", vr.PASS), ("b", vr.OBSERVATION), ("c", vr.PASS)]
        )
        self.assertEqual(overall, vr.OBSERVATION)
        self.assertEqual(counts, {vr.PASS: 2, vr.OBSERVATION: 1})

    def test_zero_results_is_inconclusive_with_empty_distribution(self):
        overall, counts = vr.rollup([])
        self.assertEqual(overall, vr.INCONCLUSIVE)
        self.assertEqual(counts, {})


if __name__ == "__main__":
    unittest.main()
