import datetime as dt
import unittest

import _libpath  # noqa: F401
from ground_rules.errors import EmptyInput, InputError, Unsatisfied
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

from temporaries.plan_status import (
    DEFERRAL_SATISFIED,
    DEFERRED,
    DONE,
    FUTURE_DATE,
    MISSING_DATE,
    MISSING_STATUS,
    OPEN,
    UNKNOWN_STATUS,
    UNRETIRABLE_DEFERRAL,
    assert_plan_current,
    check,
    parse,
)

TODAY = dt.date(2026, 12, 23)
SHIPPED = frozenset({"docs/setup-guide.md"})


def resolves(condition):
    return condition in SHIPPED


class Parsing(unittest.TestCase):
    def test_the_header_fields_are_read(self):
        text = "status: open\ndate: 2026-01-02\ncloses-when: docs/x.md\n\nbody\n"
        declaration = parse(text)
        self.assertEqual(declaration.status, OPEN)
        self.assertEqual(declaration.date, "2026-01-02")
        self.assertEqual(declaration.closes_when, "docs/x.md")

    def test_a_status_buried_below_the_header_is_not_read(self):
        # A status nobody reading the file sees first is not a declaration, and a
        # whole-file scan would match a status word quoted in prose.
        text = "\n" * 12 + "status: done\n"
        self.assertIsNone(parse(text).status)

    def test_the_header_bound_is_adjustable(self):
        text = "\n" * 12 + "status: done\n"
        self.assertEqual(parse(text, header_lines=20).status, DONE)

    def test_the_status_is_lowercased(self):
        self.assertEqual(parse("status: DONE\n").status, DONE)


class StatusMustBeReadable(unittest.TestCase):
    def test_a_file_with_no_status_is_a_finding(self):
        report = check({"a.md": "just prose\n"}, resolves=resolves, today=TODAY)
        self.assertIn("cannot be reported on", report.of_kind(MISSING_STATUS)[0].detail)

    def test_a_status_outside_the_declared_set_is_a_finding(self):
        report = check(
            {"a.md": "status: pending\ndate: 2026-01-01\n"}, resolves=resolves, today=TODAY
        )
        self.assertEqual(len(report.of_kind(UNKNOWN_STATUS)), 1)

    def test_an_unknown_status_is_not_counted_as_any_status(self):
        report = check(
            {"a.md": "status: pending\ndate: 2026-01-01\n"}, resolves=resolves, today=TODAY
        )
        self.assertEqual(sum(report.counted.values()), 0)

    def test_an_empty_vocabulary_is_refused(self):
        with self.assertRaises(ValueError):
            check({"a.md": "status: open\n"}, resolves=resolves, today=TODAY, statuses=())


class Dates(unittest.TestCase):
    def test_a_status_with_no_date_cannot_age(self):
        report = check({"a.md": "status: open\n"}, resolves=resolves, today=TODAY)
        self.assertIn("cannot age", report.of_kind(MISSING_DATE)[0].detail)

    def test_a_date_after_today_is_a_finding(self):
        report = check(
            {"a.md": "status: open\ndate: 2027-01-01\n"}, resolves=resolves, today=TODAY
        )
        self.assertEqual(len(report.of_kind(FUTURE_DATE)), 1)

    def test_only_yyyy_mm_dd_is_a_date_on_every_python(self):
        """I1(b): 3.11+ fromisoformat also reads 20261201 and week dates; 3.9 does not."""
        for odd in ("20261201", "2026-W49-1"):
            report = check({"a.md": "status: open\ndate: %s\n" % odd}, resolves=resolves, today=TODAY)
            self.assertEqual(len(report.of_kind(MISSING_DATE)), 1, odd)

    def test_today_is_supplied_not_sampled(self):
        files = {"a.md": "status: open\ndate: 2027-01-01\n"}
        self.assertTrue(check(files, resolves=resolves, today=dt.date(2027, 6, 1)).ok)


class DeferralsMustBeRetirable(unittest.TestCase):
    def test_a_deferral_with_no_closure_condition_can_never_be_retired(self):
        report = check(
            {"a.md": "status: deferred\ndate: 2024-01-01\n"}, resolves=resolves, today=TODAY
        )
        self.assertIn("nothing can ever retire it", report.of_kind(UNRETIRABLE_DEFERRAL)[0].detail)

    def test_a_vague_closure_condition_is_the_same_finding(self):
        text = "status: deferred\ndate: 2024-01-01\ncloses-when: later\n"
        report = check({"a.md": text}, resolves=resolves, today=TODAY)
        self.assertEqual(len(report.of_kind(UNRETIRABLE_DEFERRAL)), 1)

    def test_a_satisfied_deferral_is_the_finding_that_matters(self):
        # The defining property: the plan claims work is outstanding that shipped.
        text = "status: deferred\ndate: 2024-01-01\ncloses-when: docs/setup-guide.md\n"
        report = check({"a.md": text}, resolves=resolves, today=TODAY)
        finding = report.of_kind(DEFERRAL_SATISFIED)[0]
        self.assertIn("docs/setup-guide.md", finding.detail)
        self.assertIn("is done", finding.detail)

    def test_an_unsatisfied_deferral_with_a_real_condition_is_clean(self):
        text = "status: deferred\ndate: 2024-01-01\ncloses-when: docs/not-yet.md\n"
        self.assertTrue(check({"a.md": text}, resolves=resolves, today=TODAY).ok)

    def test_a_closure_condition_on_a_non_deferred_item_is_not_evaluated(self):
        text = "status: done\ndate: 2024-01-01\ncloses-when: docs/setup-guide.md\n"
        self.assertTrue(check({"a.md": text}, resolves=resolves, today=TODAY).ok)

    def test_nothing_is_closed_automatically(self):
        # The plan is the record; rewriting it removes the only trace that it was
        # wrong.  check() returns findings and touches no input.
        files = {"a.md": "status: deferred\ndate: 2024-01-01\ncloses-when: docs/setup-guide.md\n"}
        original = dict(files)
        check(files, resolves=resolves, today=TODAY)
        self.assertEqual(files, original)


class Counting(unittest.TestCase):
    def test_items_are_counted_by_status(self):
        files = {
            "a.md": "status: open\ndate: 2026-01-01\n",
            "b.md": "status: done\ndate: 2026-01-01\n",
            "c.md": "status: open\ndate: 2026-01-01\n",
        }
        report = check(files, resolves=resolves, today=TODAY)
        self.assertEqual(report.counted[OPEN], 2)
        self.assertEqual(report.counted[DONE], 1)
        self.assertEqual(report.counted[DEFERRED], 0)


class AssertPlanCurrent(unittest.TestCase):
    def test_raises_naming_the_file(self):
        files = {"plan/a.md": "status: deferred\ndate: 2024-01-01\ncloses-when: docs/setup-guide.md\n"}
        with self.assertRaises(Unsatisfied) as caught:
            assert_plan_current(files, resolves=resolves, today=TODAY)
        self.assertIn("plan/a.md", str(caught.exception))

    def test_a_current_plan_does_not_raise(self):
        assert_plan_current(
            {"plan/a.md": "status: done\ndate: 2026-01-01\n"}, resolves=resolves, today=TODAY
        )


class DefectsD17(unittest.TestCase):
    """b2 D17: word-bounded vague hints, dates as dates, an empty tree refused, a bold status read."""

    def test_b2_D17_a_vague_word_inside_a_longer_word_is_not_vague(self):
        # "monsoon" holds "soon"; the condition is a real path that resolves, so it is the satisfied-deferral
        # finding and not an unretirable one.
        text = "status: deferred\ndate: 2024-01-01\ncloses-when: docs/monsoon.md\n"
        report = check({"a.md": text}, resolves=lambda condition: True, today=TODAY)
        self.assertEqual(len(report.of_kind(UNRETIRABLE_DEFERRAL)), 0)
        self.assertEqual(len(report.of_kind(DEFERRAL_SATISFIED)), 1)

    def test_b2_D17_a_vague_word_standing_alone_is_still_vague(self):
        for condition in ("Later", "when we can", "TBD.", "soon (maybe)", "in future"):
            text = "status: deferred\ndate: 2024-01-01\ncloses-when: %s\n" % condition
            report = check({"a.md": text}, resolves=resolves, today=TODAY)
            self.assertEqual(len(report.of_kind(UNRETIRABLE_DEFERRAL)), 1, condition)

    def test_b2_D17_a_date_that_does_not_exist_is_not_accepted_as_a_date(self):
        for written in ("2026-02-30", "2026-13-01", "2026-00-10"):
            report = check({"a.md": "status: open\ndate: %s\n" % written}, resolves=resolves, today=TODAY)
            self.assertEqual(len(report.of_kind(MISSING_DATE)), 1, written)
            self.assertIn("not a real date", report.of_kind(MISSING_DATE)[0].detail)

    def test_b2_D17_a_date_equal_to_today_is_not_in_the_future(self):
        report = check({"a.md": "status: open\ndate: 2026-12-23\n"}, resolves=resolves, today=TODAY)
        self.assertTrue(report.ok)

    def test_b2_D17_today_must_be_a_date(self):
        for bad in ("2026-12-23", dt.datetime(2026, 12, 23), None, 20261223):
            with self.assertRaises(InputError):
                check({"a.md": "status: open\n"}, resolves=resolves, today=bad)

    def test_b2_D17_an_empty_tree_raises_empty_input(self):
        with self.assertRaises(EmptyInput):
            check({}, resolves=resolves, today=TODAY)
        with self.assertRaises(EmptyInput):
            assert_plan_current({}, resolves=resolves, today=TODAY)

    def test_b2_D17_a_bold_status_is_read(self):
        for line in ("**Status:** done", "**Status**: done", "Status: done"):
            report = check({"a.md": "%s\ndate: 2026-01-01\n" % line}, resolves=resolves, today=TODAY)
            self.assertTrue(report.ok, line)
            self.assertEqual(report.counted[DONE], 1, line)

    def test_b2_D17_a_bold_status_outside_the_set_is_still_unknown(self):
        report = check({"a.md": "**Status:** pending\n"}, resolves=resolves, today=TODAY)
        self.assertEqual(len(report.of_kind(UNKNOWN_STATUS)), 1)


class Verdicts(unittest.TestCase):
    def test_a_clean_tree_passes(self):
        self.assertEqual(check({"a.md": "status: open\ndate: 2026-01-01\n"}, resolves=resolves,
                               today=TODAY).verdict, PASS)

    def test_a_missing_status_fails(self):
        self.assertEqual(check({"a.md": "prose\n"}, resolves=resolves, today=TODAY).verdict, FAIL)

    def test_a_satisfied_deferral_is_inconclusive_until_a_person_closes_it(self):
        text = "status: deferred\ndate: 2024-01-01\ncloses-when: docs/setup-guide.md\n"
        self.assertEqual(check({"a.md": text}, resolves=resolves, today=TODAY).verdict, INCONCLUSIVE)

    def test_the_raised_error_carries_the_verdict(self):
        with self.assertRaises(Unsatisfied) as caught:
            assert_plan_current({"a.md": "prose\n"}, resolves=resolves, today=TODAY)
        self.assertEqual(caught.exception.verdict, FAIL)


if __name__ == "__main__":
    unittest.main()
