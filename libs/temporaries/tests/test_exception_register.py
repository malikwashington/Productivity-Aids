import unittest

import _libpath  # noqa: F401
from ground_rules.errors import DuplicateName, InputError, LoneString, Unsatisfied
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

from temporaries.exception_register import (
    ACTIVE,
    DANGLING_ENTRY,
    MISSING_FIELD,
    OVER_CITED_SUBJECT,
    RETIRED,
    RETIRED_BUT_PRESENT,
    UNREGISTERED_SUBJECT,
    Entry,
    assert_register,
    check,
)

FIELDS = {"parent": "module-a", "symptom": "rounding differs"}


class BothDirections(unittest.TestCase):
    def test_an_entry_naming_nothing_is_dangling(self):
        report = check([Entry("e-1", "fork-a")], subjects=())
        defect = report.of_kind(DANGLING_ENTRY)[0]
        self.assertEqual(defect.subject, "fork-a")
        self.assertIn("stop re-examining it", defect.detail)

    def test_a_thing_no_entry_names_is_unregistered(self):
        # The defining property: reading the register finds nothing wrong,
        # because the register is complete with respect to itself.
        report = check([], subjects=("fork-a",))
        defect = report.of_kind(UNREGISTERED_SUBJECT)[0]
        self.assertIn("describes a different world", defect.detail)

    def test_both_directions_are_reported_together(self):
        report = check([Entry("e-1", "gone")], subjects=("new",))
        self.assertEqual(len(report.of_kind(DANGLING_ENTRY)), 1)
        self.assertEqual(len(report.of_kind(UNREGISTERED_SUBJECT)), 1)

    def test_a_matching_register_is_clean(self):
        report = check([Entry("e-1", "fork-a")], subjects=("fork-a",))
        self.assertTrue(report.ok)
        self.assertEqual(report.matched, 1)


class CardinalityIsExactlyOne(unittest.TestCase):
    def test_two_entries_for_one_subject_is_a_defect(self):
        # Not a duplicate-id problem: the ids differ, and the two records can
        # give contradictory reasons for the same exception.
        entries = [Entry("e-1", "fork-a"), Entry("e-2", "fork-a")]
        report = check(entries, subjects=("fork-a",))
        defect = report.of_kind(OVER_CITED_SUBJECT)[0]
        self.assertEqual(defect.entry_ids, ("e-1", "e-2"))
        self.assertIn("contradictory reasons", defect.detail)

    def test_an_over_cited_subject_is_not_counted_as_matched(self):
        entries = [Entry("e-1", "fork-a"), Entry("e-2", "fork-a")]
        self.assertEqual(check(entries, subjects=("fork-a",)).matched, 0)


class Status(unittest.TestCase):
    def test_a_retired_entry_whose_subject_still_exists_is_a_defect(self):
        report = check([Entry("e-1", "fork-a", RETIRED)], subjects=("fork-a",))
        defect = report.of_kind(RETIRED_BUT_PRESENT)[0]
        self.assertIn("the register denies it", defect.detail)

    def test_a_retired_entry_whose_subject_is_gone_is_still_dangling(self):
        report = check([Entry("e-1", "fork-a", RETIRED)], subjects=())
        self.assertEqual(len(report.of_kind(DANGLING_ENTRY)), 1)

    def test_the_live_vocabulary_can_be_replaced(self):
        report = check(
            [Entry("e-1", "fork-a", "in-force")],
            subjects=("fork-a",),
            live_statuses=("in-force",),
        )
        self.assertTrue(report.ok)


class RequiredFields(unittest.TestCase):
    def test_a_missing_required_field_is_a_defect(self):
        report = check(
            [Entry("e-1", "fork-a", ACTIVE, {"parent": "module-a"})],
            subjects=("fork-a",),
            required_fields=("parent", "symptom"),
        )
        defect = report.of_kind(MISSING_FIELD)[0]
        self.assertIn("symptom", defect.detail)
        self.assertIn("cannot be re-examined later", defect.detail)

    def test_an_empty_field_value_counts_as_missing(self):
        report = check(
            [Entry("e-1", "fork-a", ACTIVE, {"parent": "", "symptom": "x"})],
            subjects=("fork-a",),
            required_fields=("parent",),
        )
        self.assertEqual(len(report.of_kind(MISSING_FIELD)), 1)

    def test_all_required_fields_present_is_clean(self):
        report = check(
            [Entry("e-1", "fork-a", ACTIVE, FIELDS)],
            subjects=("fork-a",),
            required_fields=("parent", "symptom"),
        )
        self.assertTrue(report.ok)

    def test_a_field_check_still_runs_on_a_dangling_entry(self):
        report = check(
            [Entry("e-1", "gone", ACTIVE, {})],
            subjects=(),
            required_fields=("parent",),
        )
        self.assertEqual(len(report.of_kind(MISSING_FIELD)), 1)
        self.assertEqual(len(report.of_kind(DANGLING_ENTRY)), 1)


class EntryValidation(unittest.TestCase):
    def test_an_entry_without_an_id_is_refused(self):
        with self.assertRaises(ValueError):
            check([Entry("", "fork-a")], subjects=("fork-a",))


class AssertRegister(unittest.TestCase):
    def test_raises_naming_the_subject_and_the_matched_count(self):
        entries = [Entry("e-1", "fork-a"), Entry("e-2", "gone")]
        with self.assertRaises(Unsatisfied) as caught:
            assert_register(entries, subjects=("fork-a", "fork-b"))
        message = str(caught.exception)
        self.assertIn("1 subject(s) correctly registered", message)
        self.assertIn("fork-b", message)
        self.assertIn("e-2", message)

    def test_a_sound_register_does_not_raise(self):
        self.assertTrue(assert_register([Entry("e-1", "fork-a")], subjects=("fork-a",)).ok)


class Verdicts(unittest.TestCase):
    def test_an_empty_register_over_nothing_is_inconclusive_not_ok(self):
        report = check([], subjects=())
        self.assertEqual(report.verdict, INCONCLUSIVE)
        self.assertFalse(report.ok)

    def test_assert_register_refuses_to_pass_nothing(self):
        with self.assertRaises(Unsatisfied) as caught:
            assert_register([], subjects=())
        self.assertEqual(caught.exception.verdict, INCONCLUSIVE)

    def test_a_defect_fails_and_a_match_passes(self):
        self.assertEqual(check([Entry("e-1", "fork-a")], subjects=("fork-a",)).verdict, PASS)
        self.assertEqual(check([Entry("e-1", "fork-a")], subjects=()).verdict, FAIL)

    def test_a_failed_assert_carries_the_report(self):
        with self.assertRaises(Unsatisfied) as caught:
            assert_register([Entry("e-1", "gone")], subjects=("fork-a",))
        self.assertEqual(len(caught.exception.result.defects), 2)


class BadInput(unittest.TestCase):
    def test_a_lone_string_for_a_list_is_refused(self):
        entries = [Entry("e-1", "fork-a")]
        with self.assertRaises(LoneString):
            check(entries, subjects="fork-a")
        with self.assertRaises(LoneString):
            check(entries, subjects=("fork-a",), required_fields="owner")
        with self.assertRaises(LoneString):
            check(entries, subjects=("fork-a",), live_statuses="active")

    def test_two_entries_with_one_id_are_refused(self):
        with self.assertRaises(DuplicateName):
            check([Entry("e-1", "fork-a"), Entry("e-1", "fork-b")], subjects=("fork-a", "fork-b"))

    def test_a_row_that_is_not_an_entry_is_refused(self):
        with self.assertRaises(InputError):
            check([("e-1", "fork-a")], subjects=("fork-a",))


if __name__ == "__main__":
    unittest.main()
