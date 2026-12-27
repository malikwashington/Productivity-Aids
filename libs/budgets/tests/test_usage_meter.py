"""Tests for usage_meter.

The defining behaviours: a repeated report of the same unit of work is counted once (the inflation is
variable, which is why nobody spots it), and usage with no owner is bucketed rather than dropped (the
under-report hits exactly the pathological sessions). A suite that summed a tidy list would pass
against `sum(r["tokens"] for r in records)`.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from ground_rules.errors import DuplicateName, EmptyInput, InputError, LoneString
from budgets import usage_meter as um  # noqa: E402

COUNTERS = ["input", "output", "cache_read", "cache_creation"]


class TestRepeatsAreCountedOnce(unittest.TestCase):
    def test_the_same_message_reported_per_content_block_counts_once(self):
        """The defining behaviour: a four-block response would otherwise quadruple the total."""
        meter = um.Meter(COUNTERS)
        for _block in range(4):
            meter.add("msg-1", {"input": 100, "output": 50}, owner="turn-1")
        got = meter.result()
        self.assertEqual(got.total("input"), 100)
        self.assertEqual(got.total("output"), 50)
        self.assertEqual(got.duplicates, 3)
        self.assertEqual(got.records, 1)

    def test_add_reports_whether_it_counted(self):
        meter = um.Meter(COUNTERS)
        self.assertTrue(meter.add("msg-1", {"input": 1}))
        self.assertFalse(meter.add("msg-1", {"input": 1}))

    def test_distinct_messages_both_count(self):
        meter = um.Meter(COUNTERS)
        meter.add("msg-1", {"input": 100})
        meter.add("msg-2", {"input": 100})
        self.assertEqual(meter.result().total("input"), 200)

    def test_a_rising_duplicate_count_is_visible(self):
        """Usually means the provider changed its response shape, not that usage changed."""
        meter = um.Meter(COUNTERS)
        meter.extend([{"id": "m", "counters": {"input": 5}} for _ in range(10)])
        self.assertEqual(meter.result().duplicates, 9)

    def test_a_missing_record_id_is_refused(self):
        """A locally generated id defeats the mechanism: every repeat gets a fresh one."""
        with self.assertRaises(ValueError) as caught:
            um.Meter(COUNTERS).add(None, {"input": 1})
        self.assertIn("provider's own id", str(caught.exception))


class TestUnattributedIsKept(unittest.TestCase):
    def test_usage_with_no_owner_is_bucketed_not_dropped(self):
        """The defining behaviour: a continuation with no staged prompt still used tokens."""
        meter = um.Meter(COUNTERS)
        meter.add("msg-1", {"input": 70}, owner="turn-1")
        meter.add("msg-2", {"input": 30}, owner=None)
        got = meter.result()
        self.assertEqual(got.total("input"), 100)
        self.assertEqual(got.per_owner("input")[um.UNATTRIBUTED], 30)
        self.assertEqual(got.unattributed, 1)

    def test_the_unattributed_count_is_reported(self):
        meter = um.Meter(COUNTERS)
        meter.add("a", {"input": 1})
        meter.add("b", {"input": 1})
        self.assertEqual(meter.result().unattributed, 2)

    def test_a_session_with_no_unattributed_usage_reports_zero(self):
        meter = um.Meter(COUNTERS)
        meter.add("a", {"input": 1}, owner="t")
        self.assertEqual(meter.result().unattributed, 0)
        self.assertNotIn(um.UNATTRIBUTED, meter.result().per_owner("input"))


class TestCountersStaySeparate(unittest.TestCase):
    def test_counters_are_never_collapsed(self):
        """Cached and uncached input are priced differently and cannot be unpicked later."""
        meter = um.Meter(COUNTERS)
        meter.add("m", {"input": 10, "output": 20, "cache_read": 30, "cache_creation": 40})
        self.assertEqual(
            meter.result().totals(),
            {"input": 10, "output": 20, "cache_read": 30, "cache_creation": 40},
        )

    def test_a_declared_counter_that_never_appears_reports_zero(self):
        """'No cache reads happened', not 'cache reads were not measured'."""
        meter = um.Meter(COUNTERS)
        meter.add("m", {"input": 10})
        self.assertEqual(meter.result().total("cache_read"), 0)

    def test_an_undeclared_counter_raises(self):
        meter = um.Meter(COUNTERS)
        with self.assertRaises(ValueError) as caught:
            meter.add("m", {"tokens": 10})
        self.assertIn("undeclared", str(caught.exception))

    def test_an_unknown_counter_in_a_query_raises(self):
        meter = um.Meter(COUNTERS)
        meter.add("m", {"input": 1})
        with self.assertRaises(KeyError):
            meter.result().total("nope")

    def test_no_counters_declared_is_refused(self):
        with self.assertRaises(ValueError):
            um.Meter([])


class TestValueDiscipline(unittest.TestCase):
    def test_a_negative_count_is_refused(self):
        """Metered usage does not go down; a negative means a bad subtraction upstream."""
        with self.assertRaises(ValueError):
            um.Meter(COUNTERS).add("m", {"input": -1})

    def test_a_non_integer_is_refused(self):
        for bad in (1.5, "10", None):
            with self.assertRaises(ValueError):
                um.Meter(COUNTERS).add("m", {"input": bad})

    def test_a_boolean_is_refused(self):
        with self.assertRaises(ValueError):
            um.Meter(COUNTERS).add("m", {"input": True})

    def test_zero_is_fine(self):
        meter = um.Meter(COUNTERS)
        self.assertTrue(meter.add("m", {"input": 0}))


class TestPerOwner(unittest.TestCase):
    def test_usage_splits_by_owner(self):
        meter = um.Meter(COUNTERS)
        meter.add("a", {"input": 10}, owner="ticket-1")
        meter.add("b", {"input": 20}, owner="ticket-2")
        meter.add("c", {"input": 5}, owner="ticket-1")
        self.assertEqual(meter.result().per_owner("input"), {"ticket-1": 15, "ticket-2": 20})

    def test_extend_returns_how_many_counted(self):
        meter = um.Meter(COUNTERS)
        counted = meter.extend(
            [
                {"id": "a", "owner": "t", "counters": {"input": 1}},
                {"id": "a", "owner": "t", "counters": {"input": 1}},
                {"id": "b", "owner": "t", "counters": {"input": 1}},
            ]
        )
        self.assertEqual(counted, 2)
        self.assertEqual(meter.result().total("input"), 2)


class TestNoPricing(unittest.TestCase):
    def test_there_is_no_price_table(self):
        """A rate recorded at measurement time is a rate that will be wrong."""
        for forbidden in ("price", "cost", "rate", "usd", "dollar"):
            self.assertFalse(
                any(forbidden in name.lower() for name in dir(um)),
                f"{forbidden!r} should not appear in this capability's surface",
            )


class CountersAreANameList(unittest.TestCase):
    def test_a_lone_string_of_counters_is_refused_not_split_into_letters(self):
        with self.assertRaises(LoneString):
            um.Meter("input")

    def test_a_repeated_counter_is_refused(self):
        with self.assertRaises(DuplicateName):
            um.Meter(["input", "input"])

    def test_no_counters_is_empty_input(self):
        with self.assertRaises(EmptyInput):
            um.Meter([])

    def test_an_unhashable_record_id_is_bad_input(self):
        with self.assertRaises(InputError):
            um.Meter(COUNTERS).add(["msg-1"], {"input": 1})

    def test_a_malformed_record_in_extend_is_bad_input(self):
        with self.assertRaises(InputError):
            um.Meter(COUNTERS).extend([{"counters": {"input": 1}}])


if __name__ == "__main__":
    unittest.main()
