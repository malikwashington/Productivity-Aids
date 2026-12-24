import unittest

from shrink_ratchet import (
    ADDED_MEMBER,
    PARSE_RUNTIME_MISMATCH,
    UNDECLARED_BYPASS,
    UNREADABLE,
    assert_shrink_only,
    check,
)

BEFORE = ("legacy/a", "legacy/b", "legacy/c")


class MembershipNotSize(unittest.TestCase):
    def test_a_shrinking_set_is_clean(self):
        report = check(BEFORE, ("legacy/a", "legacy/b"))
        self.assertTrue(report.ok)
        self.assertEqual(report.removed, ("legacy/c",))

    def test_an_addition_is_a_defect(self):
        report = check(BEFORE, BEFORE + ("legacy/d",))
        defect = report.of_kind(ADDED_MEMBER)[0]
        self.assertEqual(defect.member, "legacy/d")
        self.assertIn("becomes the configuration", defect.detail)

    def test_a_flat_count_with_a_turned_over_membership_is_caught(self):
        # The defining property: a count ratchet passes here, and the thing that
        # was permitted last month is permitted again under another name.
        report = check(BEFORE, ("legacy/a", "legacy/b", "legacy/z"))
        self.assertEqual(report.size_before, report.size_after)
        self.assertEqual(len(report.of_kind(ADDED_MEMBER)), 1)

    def test_an_unchanged_set_is_clean(self):
        self.assertTrue(check(BEFORE, BEFORE).ok)

    def test_an_emptied_set_is_clean(self):
        report = check(BEFORE, ())
        self.assertTrue(report.ok)
        self.assertEqual(report.size_after, 0)


class AnUnreadableSetFailsLoudly(unittest.TestCase):
    def test_none_is_a_defect_rather_than_an_empty_set(self):
        # An empty set passes every shrink check and permits nothing at runtime.
        report = check(BEFORE, None)
        self.assertEqual(report.of_kind(UNREADABLE)[0].member, "<set>")
        self.assertIn("not an empty one", report.of_kind(UNREADABLE)[0].detail)

    def test_an_unreadable_set_reports_the_previous_size(self):
        self.assertEqual(check(BEFORE, None).size_before, 3)


class TheCheckedSetMustBeTheSetInForce(unittest.TestCase):
    def test_a_parsed_runtime_mismatch_is_a_defect(self):
        report = check(
            BEFORE,
            BEFORE,
            parsed=BEFORE,
            runtime=("legacy/a", "legacy/b", "legacy/override"),
        )
        defect = report.of_kind(PARSE_RUNTIME_MISMATCH)[0]
        self.assertIn("legacy/override", defect.detail)
        self.assertIn("checks nothing", defect.detail)

    def test_matching_parsed_and_runtime_sets_are_clean(self):
        self.assertTrue(check(BEFORE, BEFORE, parsed=BEFORE, runtime=BEFORE).ok)

    def test_the_comparison_is_skipped_when_only_one_side_is_supplied(self):
        self.assertTrue(check(BEFORE, BEFORE, parsed=BEFORE).ok)
        self.assertTrue(check(BEFORE, BEFORE, runtime=BEFORE).ok)


class BypassesAreDeclared(unittest.TestCase):
    def test_a_declared_bypass_that_the_contract_names_is_accepted(self):
        report = check(
            BEFORE, BEFORE, bypasses=("emergency-flag",), known_bypasses=("emergency-flag",)
        )
        self.assertTrue(report.ok)
        self.assertEqual(report.declared_bypasses, ("emergency-flag",))

    def test_an_unnamed_bypass_is_a_defect(self):
        # Pretending bypasses do not exist makes them undocumented rather than
        # absent.
        report = check(BEFORE, BEFORE, bypasses=("quiet-override",))
        defect = report.of_kind(UNDECLARED_BYPASS)[0]
        self.assertIn("undocumented rather than absent", defect.detail)

    def test_bypasses_are_reported_even_on_a_clean_set(self):
        report = check(
            BEFORE, BEFORE, bypasses=("emergency-flag",), known_bypasses=("emergency-flag",)
        )
        self.assertIn("1 declared bypass(es)", report.describe())


class AssertShrinkOnly(unittest.TestCase):
    def test_raises_naming_the_added_member(self):
        with self.assertRaises(ValueError) as caught:
            assert_shrink_only(BEFORE, BEFORE + ("legacy/d",))
        message = str(caught.exception)
        self.assertIn("legacy/d", message)
        self.assertIn("3 -> 4", message)

    def test_raises_on_an_unreadable_set(self):
        with self.assertRaises(ValueError):
            assert_shrink_only(BEFORE, None)

    def test_a_shrinking_set_does_not_raise(self):
        assert_shrink_only(BEFORE, ("legacy/a",))


if __name__ == "__main__":
    unittest.main()
