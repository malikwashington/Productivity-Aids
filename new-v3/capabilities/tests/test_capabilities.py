"""Offline, deterministic tests for the extracted capabilities.

Each capability's defining behaviour -- the thing that makes it worth pasting -- gets a test that
would fail if that behaviour were removed. The silent-success cases are the point: empty input must
not read as pass, and an unsealed record must not read as unchanged.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import artifact_evidence as ae  # noqa: E402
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


class TestArtifactEvidence(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.artifact = self.root / "out" / "result.csv"
        self.artifact.parent.mkdir(parents=True)
        self.artifact.write_text("a,b\n1,2\n", encoding="utf-8")
        self.addCleanup(self._tmp.cleanup)

    def test_seal_records_a_relative_path_not_an_absolute_one(self):
        sealed = ae.seal({"verdict": "pass"}, [self.artifact], root=self.root)
        self.assertEqual(list(sealed[ae.ARTIFACTS_KEY]), ["out/result.csv"])
        self.assertNotIn(str(self.root), repr(sealed))

    def test_seal_does_not_mutate_the_caller_record(self):
        record = {"verdict": "pass"}
        ae.seal(record, [self.artifact], root=self.root)
        self.assertNotIn(ae.ARTIFACTS_KEY, record)

    def test_seal_over_zero_artifacts_raises(self):
        with self.assertRaises(ValueError):
            ae.seal({"verdict": "pass"}, [], root=self.root)

    def test_artifact_outside_the_root_raises(self):
        with tempfile.TemporaryDirectory() as other:
            stray = Path(other) / "x.txt"
            stray.write_text("x", encoding="utf-8")
            with self.assertRaises(ValueError):
                ae.seal({}, [stray], root=self.root)

    def test_verify_is_clean_when_nothing_changed(self):
        sealed = ae.seal({}, [self.artifact], root=self.root)
        self.assertEqual(ae.verify(sealed, root=self.root), [])

    def test_a_later_mutation_is_caught(self):
        """The defining behaviour: a repair pass after sealing must not go unnoticed."""
        sealed = ae.seal({}, [self.artifact], root=self.root)
        self.artifact.write_text("a,b\n1,3\n", encoding="utf-8")
        problems = ae.verify(sealed, root=self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn("result.csv", problems[0])

    def test_same_size_different_content_is_caught(self):
        """Size alone is not evidence; equal length must still fail on content."""
        sealed = ae.seal({}, [self.artifact], root=self.root)
        self.artifact.write_text("a,b\n9,8\n", encoding="utf-8")
        self.assertEqual(len(ae.verify(sealed, root=self.root)), 1)

    def test_missing_artifact_is_caught(self):
        sealed = ae.seal({}, [self.artifact], root=self.root)
        self.artifact.unlink()
        self.assertIn("missing", ae.verify(sealed, root=self.root)[0])

    def test_unsealed_record_certifies_nothing(self):
        self.assertEqual(
            ae.verify({"verdict": "pass"}, root=self.root),
            ["record carries no artifacts block, so it certifies nothing"],
        )

    def test_require_raises_with_every_problem_listed(self):
        sealed = ae.seal({}, [self.artifact], root=self.root)
        self.artifact.write_text("changed", encoding="utf-8")
        with self.assertRaises(ae.EvidenceMismatch) as ctx:
            ae.require(sealed, root=self.root)
        self.assertEqual(len(ctx.exception.mismatches), 1)

    def test_timestamp_is_injected_never_read_from_the_clock(self):
        sealed = ae.seal({}, [self.artifact], root=self.root, now="2026-12-21T00:00:00Z")
        self.assertEqual(sealed["sealed_at"], "2026-12-21T00:00:00Z")
        self.assertNotIn("sealed_at", ae.seal({}, [self.artifact], root=self.root))


if __name__ == "__main__":
    unittest.main()
