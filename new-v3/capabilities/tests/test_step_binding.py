import unittest

from step_binding import (
    DIGEST_MISMATCH,
    MISSING,
    OUT_OF_ORDER,
    UNLISTED,
    WRONG_COUNT,
    WRONG_STEP,
    Produced,
    StepSpec,
    require_bound,
    verify,
)

SPECS = [
    StepSpec("extract", 1, {"raw.json": "sha256:aaa"}),
    StepSpec("transform", 2, {"clean.json": "sha256:bbb"}),
]

GOOD = [
    Produced("extract", "raw.json", "sha256:aaa", 1),
    Produced("transform", "clean.json", "sha256:bbb", 2),
]


class ADigestProvesBytesAndNothingElse(unittest.TestCase):
    def test_a_correct_run_binds(self):
        report = verify(SPECS, GOOD)
        self.assertTrue(report.ok)
        self.assertEqual(report.bound, 2)

    def test_an_artifact_attributed_to_the_wrong_step_is_a_defect(self):
        # The digest is valid and answers a different question than the one it is
        # filed under.
        observed = [
            Produced("transform", "raw.json", "sha256:aaa", 1),
            Produced("extract", "clean.json", "sha256:bbb", 2),
        ]
        report = verify(SPECS, observed, strict_order=False)
        defects = report.of_kind(WRONG_STEP)
        self.assertEqual(len(defects), 2)
        self.assertIn("answers a different question", defects[0].detail)

    def test_a_wrong_digest_is_still_caught(self):
        observed = [Produced("extract", "raw.json", "sha256:zzz", 1), GOOD[1]]
        report = verify(SPECS, observed)
        self.assertEqual(report.of_kind(DIGEST_MISMATCH)[0].path, "raw.json")


class Ordering(unittest.TestCase):
    def test_artifacts_observed_out_of_declared_order_are_a_defect(self):
        observed = [
            Produced("transform", "clean.json", "sha256:bbb", 1),
            Produced("extract", "raw.json", "sha256:aaa", 2),
        ]
        report = verify(SPECS, observed)
        defect = report.of_kind(OUT_OF_ORDER)[0]
        self.assertIn("reading positionally", defect.detail)

    def test_the_order_check_can_be_waived(self):
        observed = [
            Produced("transform", "clean.json", "sha256:bbb", 1),
            Produced("extract", "raw.json", "sha256:aaa", 2),
        ]
        self.assertTrue(verify(SPECS, observed, strict_order=False).ok)

    def test_two_steps_at_the_same_position_are_refused(self):
        specs = [StepSpec("a", 1, {}), StepSpec("b", 1, {})]
        with self.assertRaises(ValueError) as caught:
            verify(specs, [])
        self.assertIn("same position", str(caught.exception))

    def test_two_steps_with_the_same_name_are_refused(self):
        specs = [StepSpec("a", 1, {}), StepSpec("a", 2, {})]
        with self.assertRaises(ValueError):
            verify(specs, [])


class Cardinality(unittest.TestCase):
    def test_a_step_producing_more_than_declared_is_a_defect(self):
        # A per-path check cannot see this, because each individual path is fine.
        specs = [StepSpec("extract", 1, {"raw.json": ""}, count=1)]
        observed = [
            Produced("extract", "raw.json", "d", 1),
            Produced("extract", "raw.json", "d", 2),
        ]
        report = verify(specs, observed)
        self.assertIn("per-path check cannot see this", report.of_kind(WRONG_COUNT)[0].detail)

    def test_a_declared_artifact_not_produced_is_missing(self):
        report = verify(SPECS, [GOOD[0]])
        self.assertEqual(report.of_kind(MISSING)[0].path, "clean.json")

    def test_a_step_expected_to_produce_nothing_is_declared_with_zero(self):
        specs = [StepSpec("audit", 1, {}, count=0)]
        self.assertTrue(verify(specs, []).ok)

    def test_a_step_declaring_no_artifacts_and_producing_some_is_a_defect(self):
        specs = [StepSpec("audit", 1, {}, count=0)]
        report = verify(specs, [Produced("audit", "surprise.json", "d", 1)])
        self.assertTrue(report.of_kind(UNLISTED))


class UnlistedArtifacts(unittest.TestCase):
    def test_an_artifact_from_an_undeclared_step_is_unlisted(self):
        observed = GOOD + [Produced("mystery", "extra.json", "d", 3)]
        report = verify(SPECS, observed)
        defect = report.of_kind(UNLISTED)[0]
        self.assertIn("leftover or an undeclared action", defect.detail)

    def test_an_artifact_no_step_declared_is_unlisted(self):
        observed = GOOD + [Produced("extract", "extra.json", "d", 3)]
        report = verify(SPECS, observed)
        self.assertEqual(report.of_kind(UNLISTED)[0].path, "extra.json")


class EmptyExpectation(unittest.TestCase):
    def test_no_steps_at_all_is_refused(self):
        # "Everything I expected is here" is the easiest clean verdict to produce
        # by narrowing the expectation.
        with self.assertRaises(ValueError) as caught:
            verify([], GOOD)
        self.assertIn("passes on any set of artifacts", str(caught.exception))


class RequireBound(unittest.TestCase):
    def test_raises_naming_the_step_and_the_path(self):
        with self.assertRaises(ValueError) as caught:
            require_bound(SPECS, [GOOD[0]])
        message = str(caught.exception)
        self.assertIn("transform", message)
        self.assertIn("clean.json", message)
        self.assertIn("1 artifact(s) correctly bound", message)

    def test_a_correct_run_does_not_raise(self):
        self.assertTrue(require_bound(SPECS, GOOD).ok)


if __name__ == "__main__":
    unittest.main()
