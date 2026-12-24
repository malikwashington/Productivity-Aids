import unittest

from one_way_verb import (
    WITHHELD_QUORUM,
    WITHHELD_STALE,
    WITHHELD_UNGATED,
    Step,
    adjudicate,
    validate,
)

NOW = 10_000.0
APPROVED = 9_000.0

STEPS = [
    Step("copy", one_way=False),
    Step("delete-source", one_way=True),
]

EVIDENCE = {"copy": 1, "delete-source": 2}


def kinds(plan):
    return [w.kind for w in plan.withheld]


class OneWayStepsNeedMoreEvidence(unittest.TestCase):
    def test_a_satisfied_plan_executes_every_step(self):
        plan = adjudicate(STEPS, evidence=EVIDENCE, now=NOW, approved_at=APPROVED)
        self.assertEqual(plan.executable, ("copy", "delete-source"))
        self.assertFalse(plan.subject_incomplete)

    def test_a_one_way_step_on_one_attestation_is_withheld(self):
        evidence = {"copy": 1, "delete-source": 1}
        plan = adjudicate(STEPS, evidence=evidence, now=NOW, approved_at=APPROVED)
        self.assertEqual(plan.executable, ("copy",))
        self.assertEqual(kinds(plan), [WITHHELD_QUORUM])
        self.assertIn("one-way step with 1 of 2", plan.withheld[0].detail)

    def test_a_reversible_step_needs_only_one(self):
        evidence = {"copy": 1, "delete-source": 2}
        plan = adjudicate(STEPS, evidence=evidence, now=NOW, approved_at=APPROVED)
        self.assertIn("copy", plan.executable)

    def test_a_declared_quorum_overrides_the_class_default(self):
        steps = [Step("delete-source", one_way=True, quorum_required=3)]
        plan = adjudicate(
            steps, evidence={"delete-source": 2}, now=NOW, approved_at=APPROVED
        )
        self.assertEqual(kinds(plan), [WITHHELD_QUORUM])


class WithheldNotDropped(unittest.TestCase):
    def test_a_withheld_step_is_named_and_the_subject_is_incomplete(self):
        # The defining property: a dropped step leaves the subject in a state
        # nobody designed, with no record of the part that did not run.
        evidence = {"copy": 1, "delete-source": 1}
        plan = adjudicate(STEPS, evidence=evidence, now=NOW, approved_at=APPROVED)
        self.assertTrue(plan.subject_incomplete)
        self.assertIn("delete-source", plan.describe())
        self.assertIn("INCOMPLETE", plan.describe())

    def test_the_detail_says_the_gap_is_a_fact_rather_than_an_absence(self):
        evidence = {"copy": 1, "delete-source": 1}
        plan = adjudicate(STEPS, evidence=evidence, now=NOW, approved_at=APPROVED)
        self.assertIn("rather than an absence", plan.withheld[0].detail)

    def test_the_other_steps_still_execute(self):
        evidence = {"copy": 1, "delete-source": 0}
        plan = adjudicate(STEPS, evidence=evidence, now=NOW, approved_at=APPROVED)
        self.assertEqual(plan.executable, ("copy",))


class EvidenceMustBePresent(unittest.TestCase):
    def test_a_step_with_no_evidence_entry_is_withheld(self):
        plan = adjudicate(STEPS, evidence={"copy": 1}, now=NOW, approved_at=APPROVED)
        self.assertEqual(kinds(plan), [WITHHELD_UNGATED])
        self.assertIn("absent evidence is not sufficient", plan.withheld[0].detail)

    def test_zero_attestations_is_a_quorum_shortfall_not_an_absence(self):
        plan = adjudicate(
            STEPS, evidence={"copy": 0, "delete-source": 2}, now=NOW, approved_at=APPROVED
        )
        self.assertEqual(kinds(plan), [WITHHELD_QUORUM])


class GatesAreRecheckedAtExecutionTime(unittest.TestCase):
    def test_a_one_way_step_inside_the_cooling_window_is_withheld(self):
        plan = adjudicate(
            STEPS, evidence=EVIDENCE, now=APPROVED + 10, approved_at=APPROVED, cooling_seconds=3600
        )
        self.assertEqual(kinds(plan), [WITHHELD_STALE])
        self.assertIn("make this re-check meaningful", plan.withheld[0].detail)

    def test_a_reversible_step_is_not_subject_to_the_cooling_window(self):
        plan = adjudicate(
            STEPS, evidence=EVIDENCE, now=APPROVED + 10, approved_at=APPROVED, cooling_seconds=3600
        )
        self.assertEqual(plan.executable, ("copy",))

    def test_a_one_way_step_on_a_stale_approval_is_withheld(self):
        # A plan approved on Monday and executed on Thursday was approved against
        # Monday's world.
        plan = adjudicate(
            STEPS,
            evidence=EVIDENCE,
            now=APPROVED + 500_000,
            approved_at=APPROVED,
            max_approval_age_seconds=86_400,
        )
        self.assertEqual(kinds(plan), [WITHHELD_STALE])
        self.assertIn("different world", plan.withheld[0].detail)

    def test_a_cooled_and_fresh_approval_executes(self):
        plan = adjudicate(
            STEPS,
            evidence=EVIDENCE,
            now=APPROVED + 7200,
            approved_at=APPROVED,
            cooling_seconds=3600,
            max_approval_age_seconds=86_400,
        )
        self.assertEqual(plan.executable, ("copy", "delete-source"))

    def test_a_negative_cooling_window_is_refused(self):
        with self.assertRaises(ValueError):
            adjudicate(STEPS, evidence=EVIDENCE, now=NOW, approved_at=APPROVED, cooling_seconds=-1)


class StepValidation(unittest.TestCase):
    def test_a_one_way_step_cannot_declare_a_reversible_quorum(self):
        with self.assertRaises(ValueError) as caught:
            validate([Step("delete", one_way=True, quorum_required=1)])
        self.assertIn("this distinction exists to prevent", str(caught.exception))

    def test_a_duplicated_step_is_refused(self):
        with self.assertRaises(ValueError):
            validate([Step("copy", False), Step("copy", False)])

    def test_an_unnamed_step_is_refused(self):
        with self.assertRaises(ValueError):
            validate([Step("", False)])

    def test_a_negative_quorum_is_refused(self):
        with self.assertRaises(ValueError):
            validate([Step("copy", False, quorum_required=-1)])

    def test_sound_steps_validate(self):
        validate(STEPS)


class NothingExecutes(unittest.TestCase):
    def test_adjudication_returns_a_plan_rather_than_acting(self):
        plan = adjudicate(STEPS, evidence=EVIDENCE, now=NOW, approved_at=APPROVED)
        self.assertEqual(set(plan._fields), {"executable", "withheld"})


if __name__ == "__main__":
    unittest.main()
