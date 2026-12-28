"""Tests for capacity_preflight.

The defining behaviours: demands against one pool are SUMMED before comparing (each is individually
within budget and together they are not), and a demand on an undeclared pool raises rather than being
skipped — skipping is exactly how a preflight passes and the operation fails.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS
from ground_rules.errors import InputError, LoneString, Unsatisfied
from ground_rules.errors import DuplicateName
from budgets import capacity_preflight as cp  # noqa: E402

POOLS = [cp.Pool("rule_slots", limit=100, used=96), cp.Pool("ip_addresses", limit=256, used=10)]


class TestDemandsAreSummed(unittest.TestCase):
    def test_individually_fine_demands_together_exceed(self):
        """The defining behaviour: a per-operation preflight measures only its own demand."""
        demands = [
            cp.Demand("rule_slots", 2, by="service-a"),
            cp.Demand("rule_slots", 2, by="service-b"),
            cp.Demand("rule_slots", 2, by="service-c"),
        ]
        got = cp.preflight(POOLS, demands)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].requested, 6)
        self.assertEqual(got[0].over_by, 2)

    def test_a_single_demand_that_fits_is_clean(self):
        self.assertEqual(cp.preflight(POOLS, [cp.Demand("rule_slots", 4)]), [])

    def test_exactly_filling_the_pool_is_allowed(self):
        self.assertEqual(cp.preflight(POOLS, [cp.Demand("rule_slots", 4)]), [])

    def test_one_over_is_reported(self):
        got = cp.preflight(POOLS, [cp.Demand("rule_slots", 5)])
        self.assertEqual(got[0].over_by, 1)

    def test_the_contributors_are_named(self):
        """So a shortfall says which changes to drop, not only that there is one."""
        got = cp.preflight(POOLS, [cp.Demand("rule_slots", 10, by="svc-a"),
                                   cp.Demand("rule_slots", 10, by="svc-b")])
        self.assertEqual(got[0].by, ["svc-a", "svc-b"])


class TestUndeclaredPool(unittest.TestCase):
    def test_a_demand_on_an_undeclared_pool_raises(self):
        """The dangerous case: no ceiling to check against, so skipping it passes the preflight."""
        with self.assertRaises(ValueError) as caught:
            cp.preflight(POOLS, [cp.Demand("unknown_pool", 1)])
        self.assertIn("undeclared pool", str(caught.exception))

    def test_the_message_says_why_skipping_is_wrong(self):
        with self.assertRaises(ValueError) as caught:
            cp.preflight(POOLS, [cp.Demand("x", 1)])
        self.assertIn("preflight passes and the operation fails", str(caught.exception))


class TestPools(unittest.TestCase):
    def test_free_is_the_remaining_headroom(self):
        self.assertEqual(cp.Pool("p", limit=100, used=96).free, 4)

    def test_an_already_over_pool_reports_zero_free_not_negative(self):
        self.assertEqual(cp.Pool("p", limit=10, used=15).free, 0)

    def test_a_duplicate_pool_is_refused(self):
        with self.assertRaises(DuplicateName) as caught:
            cp.preflight([cp.Pool("p", 10), cp.Pool("p", 20)], [])
        self.assertEqual(caught.exception.names, ("p",))

    def test_negative_pool_numbers_are_refused(self):
        with self.assertRaises(ValueError):
            cp.preflight([cp.Pool("p", limit=-1)], [])

    def test_a_negative_demand_is_refused(self):
        with self.assertRaises(ValueError):
            cp.preflight(POOLS, [cp.Demand("rule_slots", -1)])


class TestEnsure(unittest.TestCase):
    def test_it_raises_when_the_work_does_not_fit(self):
        with self.assertRaises(cp.OverCapacity) as caught:
            cp.ensure(POOLS, [cp.Demand("rule_slots", 10, by="svc")])
        self.assertEqual(len(caught.exception.shortfalls), 1)

    def test_the_message_states_the_arithmetic(self):
        with self.assertRaises(cp.OverCapacity) as caught:
            cp.ensure(POOLS, [cp.Demand("rule_slots", 10, by="svc")])
        text = str(caught.exception)
        self.assertIn("96 used", text)
        self.assertIn("10 requested", text)
        self.assertIn("by 6", text)

    def test_it_is_silent_when_the_work_fits(self):
        self.assertIsNone(cp.ensure(POOLS, [cp.Demand("rule_slots", 1)]))

    def test_no_demands_always_fits(self):
        self.assertIsNone(cp.ensure(POOLS, []))


class TestSeveralPools(unittest.TestCase):
    def test_each_exceeded_pool_is_reported(self):
        demands = [cp.Demand("rule_slots", 10), cp.Demand("ip_addresses", 300)]
        got = cp.preflight(POOLS, demands)
        self.assertEqual([shortfall.pool for shortfall in got], ["ip_addresses", "rule_slots"])

    def test_a_pool_that_fits_is_not_reported(self):
        demands = [cp.Demand("rule_slots", 10), cp.Demand("ip_addresses", 5)]
        got = cp.preflight(POOLS, demands)
        self.assertEqual([shortfall.pool for shortfall in got], ["rule_slots"])

    def test_shortfalls_are_sorted_by_pool(self):
        got = cp.preflight(POOLS, [cp.Demand("rule_slots", 99), cp.Demand("ip_addresses", 999)])
        self.assertEqual([shortfall.pool for shortfall in got], sorted(s.pool for s in got))


class TestUpdatePathIsCoveredByConstruction(unittest.TestCase):
    def test_an_update_that_adds_capacity_is_the_same_demand(self):
        """The point: both call sites produce a Demand, so one preflight covers both."""
        create = cp.preflight(POOLS, [cp.Demand("rule_slots", 10, by="create")])
        update = cp.preflight(POOLS, [cp.Demand("rule_slots", 10, by="update")])
        self.assertEqual(create[0].over_by, update[0].over_by)


class TestVerdict(unittest.TestCase):
    def test_demands_that_fit_pass(self):
        self.assertEqual(cp.verdict(POOLS, [cp.Demand("rule_slots", 4)]), PASS)

    def test_a_shortfall_fails(self):
        self.assertEqual(cp.verdict(POOLS, [cp.Demand("rule_slots", 5)]), FAIL)

    def test_no_demands_is_inconclusive_not_a_pass(self):
        self.assertEqual(cp.verdict(POOLS, []), INCONCLUSIVE)

    def test_an_undeclared_pool_is_refused_not_skipped(self):
        with self.assertRaises(InputError):
            cp.verdict(POOLS, [cp.Demand("nope", 1)])

    def test_a_lone_string_of_demands_is_refused(self):
        with self.assertRaises(LoneString):
            cp.verdict(POOLS, "rule_slots")

    def test_entries_that_are_not_pools_or_demands_are_refused(self):
        with self.assertRaises(InputError):
            cp.verdict(["rule_slots"], [])
        with self.assertRaises(InputError):
            cp.verdict(POOLS, ["rule_slots"])

    def test_non_finite_and_fractional_counts_are_refused(self):
        for bad in (float("nan"), float("inf"), True, 2.5):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    cp.verdict([cp.Pool("p", bad, 0)], [cp.Demand("p", 1)])
                with self.assertRaises(InputError):
                    cp.verdict([cp.Pool("p", 10, 0)], [cp.Demand("p", bad)])

    def test_over_capacity_is_unsatisfied_not_bad_input(self):
        with self.assertRaises(cp.OverCapacity) as caught:
            cp.ensure(POOLS, [cp.Demand("rule_slots", 10)])
        self.assertIsInstance(caught.exception, Unsatisfied)
        self.assertNotIsInstance(caught.exception, ValueError)


if __name__ == "__main__":
    unittest.main()
