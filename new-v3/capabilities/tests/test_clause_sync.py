import unittest

from clause_sync import (
    CONTRADICTED,
    HOLDS,
    MISSING,
    UNVERIFIED,
    Clause,
    assert_in_step,
    audit,
    validate_clauses,
)

RETENTION = Clause(
    name="retention-30-days",
    pattern=r"\b30\s+days?\b",
    antipattern=r"\b(?:60|90)\s+days?\b",
)


class WordingMayDifferClausesMayNot(unittest.TestCase):
    def test_copies_worded_differently_both_hold(self):
        # The defining property: byte-identity would fail here and clause
        # identity passes, which is why this check survives contact with text
        # that is meant to differ.
        copies = {
            "reviewer": "Reviewers must delete working copies after 30 days.",
            "build": "| retention | 30 days |",
        }
        report = audit(copies, [RETENTION])
        self.assertTrue(report.ok)
        self.assertEqual({o.status for o in report.observations}, {HOLDS})

    def test_a_copy_that_lost_the_clause_is_missing(self):
        copies = {"reviewer": "Reviewers must delete working copies.", "build": "30 days"}
        report = audit(copies, [RETENTION])
        failures = report.failures()
        self.assertEqual(len(failures), 1)
        self.assertEqual((failures[0].copy_label, failures[0].status), ("reviewer", MISSING))

    def test_a_copy_stating_the_contradicting_form_is_its_own_status(self):
        copies = {"reviewer": "delete after 90 days", "build": "30 days"}
        report = audit(copies, [RETENTION])
        failures = report.failures()
        self.assertEqual(failures[0].status, CONTRADICTED)

    def test_the_contradicting_form_wins_over_a_pattern_match_in_the_same_copy(self):
        # A copy saying both is drifted, not satisfied.
        copies = {"both": "was 30 days, now 90 days"}
        report = audit(copies, [RETENTION])
        self.assertEqual(report.observations[0].status, CONTRADICTED)


class NoCanonicalCopy(unittest.TestCase):
    def test_every_copy_answers_to_the_clause_including_the_first(self):
        report = audit({"only": "no bound stated"}, [RETENTION])
        self.assertEqual(report.observations[0].status, MISSING)


class NoCopiesIsNotSatisfied(unittest.TestCase):
    def test_an_empty_copy_set_reports_unverified(self):
        report = audit({}, [RETENTION])
        self.assertFalse(report.ok)
        self.assertEqual(report.observations[0].status, UNVERIFIED)
        self.assertIn("does not hold", report.observations[0].detail)


class ClausesMustBeAbleToBind(unittest.TestCase):
    def test_a_clause_matching_the_control_is_rejected(self):
        # A pattern that matches empty text would hold in a copy that lost the
        # clause entirely.
        with self.assertRaises(ValueError) as caught:
            validate_clauses([Clause("anything", r"\s*")])
        self.assertIn("matches the control", str(caught.exception))

    def test_an_uncompilable_pattern_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_clauses([Clause("broken", "[unclosed")])

    def test_an_uncompilable_antipattern_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_clauses([Clause("c", "ok", antipattern="[unclosed")])

    def test_a_tight_clause_validates(self):
        validate_clauses([RETENTION])


class AssertInStep(unittest.TestCase):
    def test_raises_naming_the_clause_and_the_copy(self):
        with self.assertRaises(ValueError) as caught:
            assert_in_step({"reviewer": "no bound", "build": "30 days"}, [RETENTION])
        message = str(caught.exception)
        self.assertIn("retention-30-days", message)
        self.assertIn("reviewer", message)

    def test_validates_the_clauses_before_checking_the_copies(self):
        with self.assertRaises(ValueError) as caught:
            assert_in_step({"a": ""}, [Clause("loose", r"x?")])
        self.assertIn("cannot bind", str(caught.exception))

    def test_in_step_copies_do_not_raise(self):
        assert_in_step({"a": "30 days", "b": "within 30 days of close"}, [RETENTION])


if __name__ == "__main__":
    unittest.main()
