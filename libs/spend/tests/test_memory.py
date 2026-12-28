import _libpath  # noqa: F401  (puts spend and its dependencies on sys.path)

import unittest
from decimal import Decimal
from unittest import mock

from budgets import run_budget
from ground_rules.errors import Unsatisfied

from spend import memory
from spend.memory import Bounds, Spend, _money, _usd


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class SpendTest(unittest.TestCase):
    """Moved from llmkit/tests/test_agentloop.py with Bounds and Spend."""

    def test_bounds_validate(self):
        for bad in ({"rounds": 0}, {"calls": -1}, {"cost_usd": 1.0}, {"cost_usd": "-1"},
                    {"seconds": 0}):
            with self.assertRaises((ValueError, TypeError)):
                Bounds(**bad)

    def test_reservation_holds_the_ceiling_and_stays_stopped(self):
        spend = Spend(Bounds(cost_usd="1.00"), clock=Clock())
        first = spend.reserve("0.60")
        self.assertEqual(first, Decimal("0.60"))
        self.assertIsNone(spend.reserve("0.50"))
        self.assertEqual(spend.stopped, "cost_usd")
        spend.settle(first, "0.10")
        self.assertIsNone(spend.reserve("0.01"))     # sticky
        self.assertEqual(spend.summary()["cost_usd"], "0.100000")

    def test_unknown_cost_is_charged_at_the_estimate(self):
        spend = Spend(Bounds(), clock=Clock())
        spend.settle(spend.reserve("0.25"))
        self.assertEqual(spend.summary()["cost_usd"], "0.250000")

    def test_calls_and_seconds(self):
        clock = Clock()
        spend = Spend(Bounds(calls=1, seconds=10), clock=clock)
        self.assertIsNotNone(spend.reserve())
        self.assertIsNone(spend.reserve())
        self.assertEqual(spend.stopped, "calls")
        timed = Spend(Bounds(seconds=10), clock=clock)
        clock.t += 10
        self.assertIsNone(timed.reserve())
        self.assertEqual(timed.stopped, "seconds")

    def test_float_money_refused(self):
        spend = Spend(Bounds(), clock=Clock())
        with self.assertRaises(TypeError):
            spend.reserve(0.1)
        with self.assertRaises(ValueError):
            spend.reserve("NaN")


class CallCapTest(unittest.TestCase):
    """The `calls` bound counts distinct call ids through budgets.run_budget (Ruling 5, P9)."""

    def test_repeated_call_id_counts_one_call(self):
        spend = Spend(Bounds(calls=1), clock=Clock())
        self.assertEqual(spend.reserve("0.01", call_id="x"), Decimal("0.01"))
        self.assertEqual(spend.reserve("0.01", call_id="x"), Decimal("0.01"))
        self.assertEqual(spend.summary()["calls"], 1)
        self.assertEqual(spend.summary()["reserved_usd"], "0.020000")   # each attempt is charged
        self.assertIsNone(spend.stopped)

    def test_prior_calls_count_against_the_cap(self):
        spend = Spend(Bounds(calls=1), clock=Clock(), run_id="run-7", prior_calls=("a",))
        self.assertIsNone(spend.reserve(call_id="b"))
        self.assertEqual(spend.stopped, "calls")

    def test_prior_call_repeated_is_not_a_new_call(self):
        spend = Spend(Bounds(calls=1), clock=Clock(), run_id="run-7", prior_calls=("a",))
        self.assertIsNotNone(spend.reserve(call_id="a"))
        self.assertEqual(spend.summary()["calls"], 0)

    def test_no_call_id_counts_each_reservation(self):
        spend = Spend(Bounds(calls=2), clock=Clock())
        self.assertIsNotNone(spend.reserve())
        self.assertIsNotNone(spend.reserve())
        self.assertIsNone(spend.reserve())
        self.assertEqual((spend.summary()["calls"], spend.stopped), (2, "calls"))

    def test_default_run_id_works(self):
        # run_budget refuses an empty run id, so Spend mints one when none is given.
        spend = Spend(Bounds(calls=1), clock=Clock())
        self.assertIsNotNone(spend.reserve(call_id="x"))
        self.assertTrue(spend.run_id)
        self.assertNotEqual(spend.run_id, Spend(Bounds(calls=1), clock=Clock()).run_id)
        self.assertEqual(Spend(Bounds(calls=1), run_id="given").run_id, "given")

    def test_no_calls_bound_opens_no_budget(self):
        with mock.patch.object(memory.run_budget, "open_budget") as opened:
            spend = Spend(Bounds(), clock=Clock())
            for _ in range(5):
                self.assertIsNotNone(spend.reserve("0.01"))
        opened.assert_not_called()
        self.assertEqual(spend.summary()["calls"], 5)

    def test_calls_bound_opens_one_budget(self):
        real = run_budget.open_budget
        with mock.patch.object(memory.run_budget, "open_budget", side_effect=real) as opened:
            Spend(Bounds(calls=3), clock=Clock(), run_id="r", prior_calls=("p",))
        opened.assert_called_once_with("r", 3, prior=("p",))

    def test_zero_call_bound_refuses_first_reserve(self):
        with mock.patch.object(memory.run_budget, "open_budget") as opened:
            spend = Spend(Bounds(calls=0), clock=Clock())
            self.assertIsNone(spend.reserve("0", call_id="x"))
        opened.assert_not_called()
        self.assertEqual(spend.stopped, "calls")
        self.assertEqual(Spend(Bounds(calls=0), clock=Clock()).check(), "calls")

    def test_unreadable_prior_is_unsatisfied_not_bad_input(self):
        # R46: prior calls that could not be read refuse the run as a verdict (exit 1).
        with self.assertRaises(run_budget.UnreadableLedger) as caught:
            Spend(Bounds(calls=2), clock=Clock(), prior_calls=None)
        self.assertIsInstance(caught.exception, Unsatisfied)
        self.assertNotIsInstance(caught.exception, ValueError)

    def test_charge_counts_by_call_id(self):
        spend = Spend(Bounds(calls=2), clock=Clock())
        spend.charge("0.05", call_id="x")
        spend.charge("0.05", call_id="x")
        self.assertEqual(spend.summary()["calls"], 1)
        self.assertEqual(spend.summary()["cost_usd"], "0.100000")
        self.assertIsNotNone(spend.reserve(call_id="y"))
        self.assertIsNone(spend.reserve(call_id="z"))
        self.assertEqual(spend.check(), "calls")

    def test_cost_refusal_does_not_use_a_call(self):
        spend = Spend(Bounds(calls=2, cost_usd="0.10"), clock=Clock())
        held = spend.reserve("0.05", call_id="a")
        self.assertIsNone(spend.reserve("0.50", stop=False, call_id="b"))
        self.assertIsNone(spend.stopped)                 # waits for "a"; "b" was not counted
        spend.settle(held, "0.01")
        self.assertIsNotNone(spend.reserve("0.01", call_id="c"))
        self.assertIsNone(spend.reserve("0.01", call_id="d"))
        self.assertEqual((spend.summary()["calls"], spend.stopped), (2, "calls"))


class MoneyTest(unittest.TestCase):
    def test_money_and_usd(self):
        self.assertEqual(_money("0.10"), Decimal("0.10"))
        self.assertEqual(_money(2), Decimal(2))
        for bad, exc in ((0.1, TypeError), (True, TypeError), ("-1", ValueError),
                         ("Infinity", ValueError)):
            with self.assertRaises(exc):
                _money(bad)
        self.assertEqual(_usd(Decimal("0.0000001")), "0.000001")   # rounds up
        self.assertEqual(_usd(Decimal("1")), "1.000000")


if __name__ == "__main__":
    unittest.main()
