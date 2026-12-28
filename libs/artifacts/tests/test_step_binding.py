import unittest

import _libpath  # noqa: F401
from ground_rules.errors import DuplicateName, EmptyInput, InputError, LoneString, Unsatisfied
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS
from artifacts.step_binding import (
    DIGEST_MISMATCH,
    MISSING,
    OUT_OF_ORDER,
    UNLISTED,
    VERDICT_OF,
    WRONG_COUNT,
    WRONG_STEP,
    Produced,
    Report,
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
        with self.assertRaises(Unsatisfied) as caught:
            require_bound(SPECS, [GOOD[0]])
        message = str(caught.exception)
        self.assertIn("transform", message)
        self.assertIn("clean.json", message)
        self.assertIn("1 artifact(s) correctly bound", message)

    def test_a_correct_run_does_not_raise(self):
        self.assertTrue(require_bound(SPECS, GOOD).ok)


class Verdicts(unittest.TestCase):
    def test_a_correct_run_is_pass(self):
        self.assertEqual(verify(SPECS, GOOD).verdict, PASS)

    def test_any_defect_is_fail(self):
        self.assertEqual(verify(SPECS, [GOOD[0]]).verdict, FAIL)

    def test_a_step_declared_to_produce_nothing_that_produced_nothing_passes(self):
        """Kept from the old code: count=0 says nothing was expected, so nothing observed is the answer."""
        report = verify([StepSpec("audit", 1, {}, count=0)], [])
        self.assertEqual(report.verdict, PASS)
        self.assertEqual(report.bound, 0)

    def test_a_report_built_by_hand_over_no_steps_is_inconclusive(self):
        self.assertEqual(Report((), 0).verdict, INCONCLUSIVE)

    def test_every_defect_kind_is_fail(self):
        self.assertEqual(set(VERDICT_OF), {WRONG_STEP, OUT_OF_ORDER, WRONG_COUNT, UNLISTED, MISSING, DIGEST_MISMATCH})
        self.assertEqual(set(VERDICT_OF.values()), {FAIL})

    def test_require_bound_carries_the_report_and_its_verdict(self):
        with self.assertRaises(Unsatisfied) as caught:
            require_bound(SPECS, [GOOD[0]])
        self.assertEqual(caught.exception.verdict, "fail")
        self.assertEqual(caught.exception.result.bound, 1)


class BadInput(unittest.TestCase):
    def test_no_steps_is_empty_input(self):
        with self.assertRaises(EmptyInput):
            verify([], GOOD)

    def test_a_lone_string_is_not_a_step_list_or_an_observation_list(self):
        with self.assertRaises(LoneString):
            verify("extract", GOOD)
        with self.assertRaises(LoneString):
            verify(SPECS, "raw.json")

    def test_repeated_names_and_positions_are_duplicate_names(self):
        with self.assertRaises(DuplicateName) as caught:
            verify([StepSpec("a", 1, {}), StepSpec("a", 2, {})], [])
        self.assertEqual(caught.exception.names, ("a",))
        with self.assertRaises(DuplicateName):
            verify([StepSpec("a", 1, {}), StepSpec("b", 1, {})], [])

    def test_items_must_be_the_right_type(self):
        with self.assertRaises(InputError):
            verify([("extract", 1, {})], GOOD)
        with self.assertRaises(InputError):
            verify(SPECS, [("extract", "raw.json", "d", 1)])

    def test_a_bad_spec_field_is_input_error(self):
        for bad in (StepSpec("", 1, {}), StepSpec("a", True, {}), StepSpec("a", 1, {"p": 3}),
                    StepSpec("a", 1, {}, count=-1), StepSpec("a", 1, {}, count=1.5)):
            with self.subTest(spec=bad):
                with self.assertRaises(InputError):
                    verify([bad], [])

    def test_a_non_finite_sequence_is_input_error(self):
        with self.assertRaises(InputError):
            verify(SPECS, [Produced("extract", "raw.json", "sha256:aaa", float("nan"))])

    def test_strict_order_must_be_a_bool(self):
        with self.assertRaises(InputError):
            verify(SPECS, GOOD, strict_order="no")


if __name__ == "__main__":
    unittest.main()
