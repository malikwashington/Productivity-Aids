"""Tests for quantity.

The defining behaviours: 8 percent and 0.08 ratio cannot be added, and a conversion with no declared
factor raises instead of being guessed. A suite over same-unit arithmetic would pass against a bare
float, which is the thing being replaced.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import quantity as qt  # noqa: E402

Q = qt.Quantity


class TestMismatchedUnitsRefuse(unittest.TestCase):
    def test_percent_and_ratio_cannot_be_added(self):
        """The defining behaviour: both are 'the discount rate' and neither raises as a float."""
        with self.assertRaises(qt.IncompatibleUnits):
            Q(8, "percent") + Q(0.08, "ratio")

    def test_the_error_names_both_units(self):
        try:
            Q(8, "percent") + Q(0.08, "ratio")
        except qt.IncompatibleUnits as exc:
            self.assertEqual((exc.left, exc.right), ("percent", "ratio"))
        else:  # pragma: no cover
            self.fail("not raised")

    def test_subtraction_refuses_too(self):
        with self.assertRaises(qt.IncompatibleUnits):
            Q(100, "usd") - Q(100, "cents")

    def test_a_bare_number_cannot_be_added(self):
        with self.assertRaises(qt.IncompatibleUnits):
            Q(1, "s") + 1

    def test_same_units_add(self):
        self.assertEqual(Q(1.5, "s") + Q(0.5, "s"), Q(2.0, "s"))

    def test_same_units_subtract(self):
        self.assertEqual(Q(2, "s") - Q(1, "s"), Q(1, "s"))

    def test_it_is_a_type_error_so_it_reads_as_an_undefined_operation(self):
        self.assertTrue(issubclass(qt.IncompatibleUnits, TypeError))


class TestMultiplicationAndDivision(unittest.TestCase):
    def test_multiplying_by_a_number_keeps_the_unit(self):
        self.assertEqual(Q(2, "s") * 3, Q(6, "s"))

    def test_multiplying_two_quantities_is_refused(self):
        """Metres by metres is square metres, and inventing that name is dimensional analysis."""
        with self.assertRaises(qt.IncompatibleUnits):
            Q(2, "m") * Q(3, "m")

    def test_dividing_by_a_number_keeps_the_unit(self):
        self.assertEqual(Q(6, "s") / 3, Q(2, "s"))

    def test_dividing_by_the_same_unit_gives_a_plain_ratio(self):
        self.assertEqual(Q(6, "s") / Q(3, "s"), 2.0)

    def test_dividing_by_a_different_unit_is_refused(self):
        with self.assertRaises(qt.IncompatibleUnits):
            Q(6, "s") / Q(3, "ms")


class TestConversionMustBeDeclared(unittest.TestCase):
    def test_an_undeclared_conversion_raises(self):
        """The defining behaviour: a fallback puts the original bug back with ceremony on top."""
        with self.assertRaises(qt.NoConversion) as caught:
            Q(1, "cases").to("units", {})
        self.assertEqual((caught.exception.frm, caught.exception.to), ("cases", "units"))

    def test_the_error_says_to_add_it_to_the_table(self):
        with self.assertRaises(qt.NoConversion) as caught:
            Q(1, "a").to("b", {})
        self.assertIn("rather than letting the converter guess", str(caught.exception))

    def test_a_declared_conversion_works(self):
        self.assertEqual(Q(8, "percent").to("ratio", qt.RATIO_CONVERSIONS), Q(0.08, "ratio"))

    def test_converting_to_the_same_unit_needs_no_entry(self):
        """That one is not a guess."""
        self.assertEqual(Q(8, "percent").to("percent", {}), Q(8, "percent"))

    def test_it_is_a_key_error_so_existing_handlers_catch_it(self):
        self.assertTrue(issubclass(qt.NoConversion, KeyError))

    def test_a_custom_table_works(self):
        got = Q(2, "cases").to("units", {("cases", "units"): 24})
        self.assertEqual(got, Q(48, "units"))


class TestSuppliedTables(unittest.TestCase):
    def test_ratio_conversions_cover_the_three_spellings(self):
        self.assertEqual(Q(1, "ratio").to("percent", qt.RATIO_CONVERSIONS).value, 100.0)
        self.assertEqual(Q(1, "ratio").to("bps", qt.RATIO_CONVERSIONS).value, 10000.0)
        self.assertEqual(Q(100, "bps").to("percent", qt.RATIO_CONVERSIONS).value, 1.0)

    def test_time_conversions_round_trip(self):
        got = Q(90, "s").to("min", qt.TIME_CONVERSIONS).to("s", qt.TIME_CONVERSIONS)
        self.assertAlmostEqual(got.value, 90.0)

    def test_time_conversions_omit_months_and_years(self):
        """They are not fixed durations, so no honest factor exists."""
        for pair in (("s", "month"), ("month", "s"), ("day", "year")):
            self.assertNotIn(pair, qt.TIME_CONVERSIONS)

    def test_a_conversion_the_table_lacks_still_raises(self):
        with self.assertRaises(qt.NoConversion):
            Q(1, "s").to("day", qt.TIME_CONVERSIONS)


class TestRendering(unittest.TestCase):
    def test_the_unit_is_shown(self):
        self.assertEqual(str(Q(0.08, "ratio")), "0.08 ratio")

    def test_it_is_a_named_tuple_so_it_unpacks(self):
        value, unit = Q(1, "s")
        self.assertEqual((value, unit), (1, "s"))

    def test_equality_includes_the_unit(self):
        self.assertNotEqual(Q(1, "s"), Q(1, "ms"))


if __name__ == "__main__":
    unittest.main()
