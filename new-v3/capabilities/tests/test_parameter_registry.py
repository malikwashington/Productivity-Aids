"""Tests for parameter_registry.

The defining behaviours: every fault is reported in one go (otherwise fixing a job costs one pipeline
run per parameter), two rows in force at once is a contradiction rather than a tie broken by sort
order, and a missing parameter never defaults. A suite that resolved one happy-path value would pass
against `{row.key: row.value for row in rows}`.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import parameter_registry as pr  # noqa: E402

SCOPE = ("promo", "job-1", "task-1")
OTHER_SCOPE = ("promo", "job-1", "task-2")


def row(key, value, kind="string", valid_from=None, valid_to=None, scope=SCOPE):
    return pr.Row(
        key=key, value=value, kind=kind, valid_from=valid_from, valid_to=valid_to, scope=scope
    )


class TestAllFaultsAtOnce(unittest.TestCase):
    def test_every_fault_is_reported_together(self):
        """The defining behaviour: one fix, not one fix per pipeline run."""
        with self.assertRaises(pr.Unresolved) as caught:
            pr.resolve(
                [row("threshold", "not-a-number", kind="float")],
                required={"threshold": "float", "cutoff": "date", "brand": "string"},
                scope=SCOPE,
            )
        faults = caught.exception.faults
        self.assertEqual(len(faults), 3)
        self.assertTrue(any("threshold" in fault for fault in faults))
        self.assertTrue(any("cutoff" in fault for fault in faults))
        self.assertTrue(any("brand" in fault for fault in faults))

    def test_the_message_says_nothing_was_written(self):
        with self.assertRaises(pr.Unresolved) as caught:
            pr.resolve([], required={"a": "string"}, scope=SCOPE)
        self.assertIn("nothing was written", str(caught.exception))

    def test_a_missing_parameter_is_never_defaulted(self):
        """The reason it is in a registry is that the default is not the consumer's to choose."""
        with self.assertRaises(pr.Unresolved) as caught:
            pr.resolve([], required={"threshold": "float"}, scope=SCOPE)
        self.assertIn("no row in force", caught.exception.faults[0])


class TestTwoRowsInForce(unittest.TestCase):
    def test_two_open_rows_is_a_contradiction(self):
        """The defining behaviour: not a tie to be broken by sort order."""
        with self.assertRaises(pr.Unresolved) as caught:
            pr.resolve(
                [row("threshold", "0.08", kind="float"), row("threshold", "0.10", kind="float")],
                required={"threshold": "float"},
                scope=SCOPE,
            )
        self.assertIn("2 rows in force at once", caught.exception.faults[0])

    def test_a_closed_row_beside_an_open_one_is_fine(self):
        got = pr.resolve(
            [
                row("threshold", "0.05", kind="float", valid_to=date(2026, 6, 1)),
                row("threshold", "0.08", kind="float", valid_from=date(2026, 6, 1)),
            ],
            required={"threshold": "float"},
            scope=SCOPE,
        )
        self.assertEqual(got.require("threshold"), 0.08)


class TestTemporalResolution(unittest.TestCase):
    ROWS = [
        row("threshold", "0.05", kind="float", valid_from=date(2026, 1, 1), valid_to=date(2026, 6, 1)),
        row("threshold", "0.08", kind="float", valid_from=date(2026, 6, 1)),
    ]

    def test_without_as_of_the_open_row_wins(self):
        got = pr.resolve(self.ROWS, required={"threshold": "float"}, scope=SCOPE)
        self.assertEqual(got.require("threshold"), 0.08)

    def test_a_past_run_resolves_the_row_it_actually_used(self):
        """Reproducing a historical run needs the parameters of that day, not of today."""
        got = pr.resolve(
            self.ROWS, required={"threshold": "float"}, scope=SCOPE, as_of=date(2026, 3, 15)
        )
        self.assertEqual(got.require("threshold"), 0.05)

    def test_valid_to_is_exclusive(self):
        """Otherwise the day a successor opens has two rows in force."""
        got = pr.resolve(
            self.ROWS, required={"threshold": "float"}, scope=SCOPE, as_of=date(2026, 6, 1)
        )
        self.assertEqual(got.require("threshold"), 0.08)

    def test_a_date_before_any_row_resolves_nothing(self):
        with self.assertRaises(pr.Unresolved):
            pr.resolve(
                self.ROWS, required={"threshold": "float"}, scope=SCOPE, as_of=date(2025, 1, 1)
            )


class TestScoping(unittest.TestCase):
    def test_another_task_s_row_is_not_used(self):
        """One registry serving many jobs must not let a key collide across them."""
        with self.assertRaises(pr.Unresolved):
            pr.resolve(
                [row("threshold", "0.08", kind="float", scope=OTHER_SCOPE)],
                required={"threshold": "float"},
                scope=SCOPE,
            )

    def test_the_same_key_may_differ_per_scope(self):
        rows = [
            row("threshold", "0.08", kind="float", scope=SCOPE),
            row("threshold", "0.20", kind="float", scope=OTHER_SCOPE),
        ]
        self.assertEqual(
            pr.resolve(rows, required={"threshold": "float"}, scope=SCOPE).require("threshold"), 0.08
        )
        self.assertEqual(
            pr.resolve(rows, required={"threshold": "float"}, scope=OTHER_SCOPE).require("threshold"),
            0.20,
        )

    def test_an_empty_scope_works_for_a_flat_registry(self):
        got = pr.resolve(
            [row("x", "1", kind="int", scope=())], required={"x": "int"}, scope=()
        )
        self.assertEqual(got.require("x"), 1)


class TestTyping(unittest.TestCase):
    def test_values_come_back_typed(self):
        rows = [
            row("n", "42", kind="int"),
            row("rate", "0.08", kind="float"),
            row("on", "true", kind="bool"),
            row("day", "2026-06-01", kind="date"),
            row("brands", "a, b ,c", kind="list"),
        ]
        got = pr.resolve(
            rows,
            required={"n": "int", "rate": "float", "on": "bool", "day": "date", "brands": "list"},
            scope=SCOPE,
        )
        self.assertEqual(got.require("n"), 42)
        self.assertEqual(got.require("rate"), 0.08)
        self.assertIs(got.require("on"), True)
        self.assertEqual(got.require("day"), date(2026, 6, 1))
        self.assertEqual(got.require("brands"), ["a", "b", "c"])

    def test_a_value_that_will_not_coerce_is_a_fault(self):
        with self.assertRaises(pr.Unresolved) as caught:
            pr.resolve([row("n", "forty-two", kind="int")], required={"n": "int"}, scope=SCOPE)
        self.assertIn("not a valid int", caught.exception.faults[0])

    def test_a_kind_mismatch_between_registry_and_consumer_is_a_fault(self):
        """A threshold stored as text and compared as a number is a silent always-false."""
        with self.assertRaises(pr.Unresolved) as caught:
            pr.resolve([row("rate", "0.08", kind="string")], required={"rate": "float"}, scope=SCOPE)
        self.assertIn("declares kind", caught.exception.faults[0])

    def test_an_unknown_kind_in_the_required_set_raises_immediately(self):
        with self.assertRaises(ValueError) as caught:
            pr.resolve([], required={"x": "decimal"}, scope=SCOPE)
        self.assertIn("unknown kind", str(caught.exception))

    def test_bool_accepts_the_usual_spellings(self):
        for text in ("true", "TRUE", "t", "yes", "1"):
            self.assertIs(pr.KINDS["bool"](text), True)
        for text in ("false", "No", "f", "0"):
            self.assertIs(pr.KINDS["bool"](text), False)

    def test_an_ambiguous_bool_is_refused(self):
        with self.assertRaises(ValueError):
            pr.KINDS["bool"]("maybe")


class TestResolvedSurface(unittest.TestCase):
    def test_reading_an_undeclared_key_raises(self):
        """How a parameter ends up used but never resolved."""
        got = pr.resolve([row("a", "1", kind="int")], required={"a": "int"}, scope=SCOPE)
        with self.assertRaises(KeyError) as caught:
            got.require("b")
        self.assertIn("not declared as required", str(caught.exception))

    def test_the_rows_used_are_retained(self):
        """The only way to explain a past run once the registry has moved on."""
        got = pr.resolve([row("a", "1", kind="int")], required={"a": "int"}, scope=SCOPE)
        self.assertEqual(got.rows["a"].value, "1")

    def test_requiring_nothing_resolves_to_nothing(self):
        got = pr.resolve([row("a", "1", kind="int")], required={}, scope=SCOPE)
        self.assertEqual(got.values, {})


if __name__ == "__main__":
    unittest.main()
