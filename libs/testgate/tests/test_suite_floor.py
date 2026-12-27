import unittest

import _libpath  # noqa: F401
from ground_rules.errors import InputError, Unsatisfied
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS
from testgate.suite_floor import (
    EMPTY,
    MISSING,
    SHRUNK,
    UNPINNED,
    assert_floor,
    check,
    propose_floors,
)

FLOORS = {"alpha": 40, "beta": 30, "gamma": 12}


class PerGroupNotPerTotal(unittest.TestCase):
    def test_a_total_that_holds_while_a_group_shrinks_is_still_a_finding(self):
        # The defining property: alpha lost 20 cases and delta gained 20, so the
        # total is unchanged and a total-only pin sees nothing.
        observed = {"alpha": 20, "beta": 30, "gamma": 12, "delta": 20}
        report = check(observed, FLOORS)
        self.assertEqual(report.observed_total, 82)
        self.assertEqual(report.floor_total, 82)
        self.assertEqual(len(report.of_kind(SHRUNK)), 1)
        self.assertEqual(report.of_kind(SHRUNK)[0].group, "alpha")

    def test_meeting_every_floor_is_clean(self):
        self.assertTrue(check({"alpha": 40, "beta": 31, "gamma": 12}, FLOORS).ok)


class AVanishedGroupIsWorseThanZero(unittest.TestCase):
    def test_a_pinned_group_absent_from_the_observations_is_missing(self):
        report = check({"alpha": 40, "beta": 30}, FLOORS)
        finding = report.of_kind(MISSING)[0]
        self.assertEqual(finding.group, "gamma")
        self.assertEqual(finding.observed, 0)
        self.assertIn("not a neutral one", finding.detail)

    def test_an_empty_observation_set_reports_every_pinned_group(self):
        report = check({}, FLOORS)
        self.assertEqual(len(report.of_kind(MISSING)), 3)


class NewGroups(unittest.TestCase):
    def test_a_new_group_is_allowed_by_default(self):
        self.assertTrue(check({"alpha": 40, "beta": 30, "gamma": 12, "new": 5}, FLOORS).ok)

    def test_a_new_group_can_be_required_to_carry_a_floor(self):
        report = check(
            {"alpha": 40, "beta": 30, "gamma": 12, "new": 5}, FLOORS, allow_new_groups=False
        )
        finding = report.of_kind(UNPINNED)[0]
        self.assertEqual(finding.group, "new")
        self.assertIn("can shrink to nothing", finding.detail)


class ProposingAFloorIsExplicit(unittest.TestCase):
    def test_a_raise_is_reported_not_applied(self):
        observed = {"alpha": 55, "beta": 30, "gamma": 12}
        proposed = propose_floors(observed, FLOORS)
        self.assertEqual(proposed["alpha"], 55)
        # The committed floors are untouched: raising one is a person's act.
        self.assertEqual(FLOORS["alpha"], 40)

    def test_a_shrunk_group_never_lowers_its_floor(self):
        # A floor that follows the observation downward is not a floor.
        proposed = propose_floors({"alpha": 2, "beta": 30, "gamma": 12}, FLOORS)
        self.assertEqual(proposed["alpha"], 40)

    def test_a_new_group_gets_its_observed_count(self):
        proposed = propose_floors({"new": 7}, FLOORS)
        self.assertEqual(proposed["new"], 7)

    def test_a_group_missing_from_the_observations_keeps_its_floor(self):
        proposed = propose_floors({"alpha": 40}, FLOORS)
        self.assertEqual(proposed["gamma"], 12)


class Totals(unittest.TestCase):
    def test_both_totals_are_reported(self):
        report = check({"alpha": 1}, {"alpha": 2, "beta": 3})
        self.assertEqual((report.observed_total, report.floor_total), (1, 5))


class AssertFloor(unittest.TestCase):
    def test_raises_naming_the_group_and_both_numbers(self):
        with self.assertRaises(Unsatisfied) as caught:
            assert_floor({"alpha": 3, "beta": 30, "gamma": 12}, FLOORS)
        message = str(caught.exception)
        self.assertIn("alpha", message)
        self.assertIn("floor of 40", message)

    def test_a_suite_at_its_floor_does_not_raise(self):
        assert_floor({"alpha": 40, "beta": 30, "gamma": 12}, FLOORS)


class EmptyInputIsInconclusive(unittest.TestCase):
    def test_b3_13_empty_input_is_inconclusive(self):
        report = check({}, {})
        self.assertFalse(report.ok)
        self.assertEqual(report.verdict, INCONCLUSIVE)
        self.assertEqual(len(report.of_kind(EMPTY)), 1)

    def test_b3_13_no_floors_is_inconclusive_whatever_was_observed(self):
        for allow in (True, False):
            with self.subTest(allow_new_groups=allow):
                report = check({"alpha": 40}, {}, allow_new_groups=allow)
                self.assertNotEqual(report.verdict, PASS)
                self.assertEqual(len(report.of_kind(EMPTY)), 1)

    def test_b3_13_assert_floor_raises_on_nothing_pinned(self):
        with self.assertRaises(Unsatisfied) as caught:
            assert_floor({}, {})
        self.assertEqual(caught.exception.verdict, INCONCLUSIVE)

    def test_the_verdict_is_the_worst_finding(self):
        self.assertEqual(check({"alpha": 40, "beta": 30, "gamma": 12}, FLOORS).verdict, PASS)
        self.assertEqual(check({"alpha": 1, "beta": 30, "gamma": 12}, FLOORS).verdict, FAIL)
        self.assertEqual(check({"beta": 30, "gamma": 12}, FLOORS).verdict, FAIL)
        unpinned = check({"alpha": 40, "beta": 30, "gamma": 12, "new": 1}, FLOORS, allow_new_groups=False)
        self.assertEqual(unpinned.verdict, INCONCLUSIVE)
        mixed = check({"alpha": 1, "beta": 30, "gamma": 12, "new": 1}, FLOORS, allow_new_groups=False)
        self.assertEqual(mixed.verdict, FAIL)


class BadInputIsAnInputError(unittest.TestCase):
    def test_a_count_that_is_not_a_whole_non_negative_number_is_refused(self):
        for bad in (-1, 1.5, "3", True, None, float("nan")):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    check({"alpha": bad}, FLOORS)
                with self.assertRaises(InputError):
                    check({"alpha": 40}, {"alpha": bad})

    def test_a_floor_of_zero_holds_nothing_and_is_refused(self):
        with self.assertRaises(InputError):
            check({"alpha": 0}, {"alpha": 0})

    def test_the_maps_must_be_maps_of_named_groups(self):
        for bad in ([("alpha", 1)], "alpha", None, 5):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    check(bad, FLOORS)
                with self.assertRaises(InputError):
                    propose_floors(FLOORS, bad)
        with self.assertRaises(InputError):
            check({"": 1}, FLOORS)
        with self.assertRaises(InputError):
            check({1: 1}, FLOORS)

    def test_a_group_observed_at_zero_is_not_given_a_floor_of_zero(self):
        self.assertNotIn("new", propose_floors({"new": 0}, FLOORS))


if __name__ == "__main__":
    unittest.main()
