import unittest

from plan_status import (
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

TODAY = "2026-12-23"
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

    def test_today_is_supplied_not_sampled(self):
        files = {"a.md": "status: open\ndate: 2027-01-01\n"}
        self.assertTrue(check(files, resolves=resolves, today="2027-06-01").ok)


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
        with self.assertRaises(ValueError) as caught:
            assert_plan_current(files, resolves=resolves, today=TODAY)
        self.assertIn("plan/a.md", str(caught.exception))

    def test_a_current_plan_does_not_raise(self):
        assert_plan_current(
            {"plan/a.md": "status: done\ndate: 2026-01-01\n"}, resolves=resolves, today=TODAY
        )


if __name__ == "__main__":
    unittest.main()
