"""Tests for quantity.

The defining behaviours: 8 percent and 0.08 ratio cannot be added, and a conversion with no declared
factor raises instead of being guessed. A suite over same-unit arithmetic would pass against a bare
float, which is the thing being replaced.

    python3 -B -m unittest discover -s libs/rows/tests -t libs/rows
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from ground_rules.errors import InputError, NonFinite
from rows import quantity as qt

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

    def test_b2_D28_it_is_an_input_error_not_a_type_error(self):
        self.assertTrue(issubclass(qt.IncompatibleUnits, InputError))
        self.assertFalse(issubclass(qt.IncompatibleUnits, TypeError))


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

    def test_b2_D28_it_is_an_input_error_not_a_key_error(self):
        self.assertTrue(issubclass(qt.NoConversion, InputError))
        self.assertFalse(issubclass(qt.NoConversion, KeyError))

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

    def test_b2_D20_it_is_not_a_tuple_so_it_does_not_unpack(self):
        self.assertNotIsInstance(Q(1, "s"), tuple)
        with self.assertRaises(TypeError):
            value, unit = Q(1, "s")

    def test_b2_D20_equality_across_units_raises(self):
        """One second and one millisecond are neither equal nor unequal: the compare is undefined."""
        with self.assertRaises(qt.IncompatibleUnits):
            Q(1, "s") == Q(1, "ms")
        with self.assertRaises(qt.IncompatibleUnits):
            Q(1, "s") != Q(1, "ms")


class TestDefects(unittest.TestCase):
    def test_b2_D20_equality_with_a_tuple_raises_both_ways(self):
        """As a NamedTuple, Q(1, "s") == (1, "s") was True and hid a unit-less comparison."""
        with self.assertRaises(qt.IncompatibleUnits):
            Q(1, "s") == (1, "s")
        with self.assertRaises(qt.IncompatibleUnits):
            (1, "s") == Q(1, "s")

    def test_b2_D20_equality_with_a_bare_number_raises(self):
        with self.assertRaises(qt.IncompatibleUnits):
            Q(1, "s") == 1

    def test_b2_D20_same_unit_equality_compares_the_value(self):
        self.assertEqual(Q(2, "s"), Q(2.0, "s"))
        self.assertNotEqual(Q(2, "s"), Q(3, "s"))

    def test_b2_D20_ordering_works_within_a_unit(self):
        self.assertTrue(Q(1, "s") < Q(2, "s"))
        self.assertTrue(Q(1, "s") <= Q(1, "s"))
        self.assertTrue(Q(3, "s") > Q(2, "s"))
        self.assertTrue(Q(3, "s") >= Q(3, "s"))
        self.assertEqual(sorted([Q(3, "s"), Q(1, "s"), Q(2, "s")]), [Q(1, "s"), Q(2, "s"), Q(3, "s")])

    def test_b2_D20_ordering_across_units_raises(self):
        for compare in (lambda: Q(1, "s") < Q(2, "ms"), lambda: Q(1, "s") <= Q(2, "ms"),
                        lambda: Q(1, "s") > Q(2, "ms"), lambda: Q(1, "s") >= Q(2, "ms"),
                        lambda: Q(1, "s") < 2, lambda: Q(1, "s") < (1, "s")):
            with self.assertRaises(qt.IncompatibleUnits):
                compare()

    def test_b2_D20_multiplying_by_a_number_works_from_either_side(self):
        self.assertEqual(3 * Q(2, "s"), Q(6, "s"))
        self.assertEqual(Q(2, "s") * 3, Q(6, "s"))

    def test_b2_D20_a_quantity_is_frozen_and_hashable(self):
        quantity = Q(1, "s")
        with self.assertRaises(Exception):
            quantity.value = 2
        self.assertEqual(len({Q(1, "s"), Q(1, "s")}), 1)

    def test_b2_D28_bad_arithmetic_is_an_input_error_never_a_type_error(self):
        for operation in (lambda: Q(1, "s") + 1, lambda: 1 + Q(1, "s"), lambda: Q(1, "s") - "a",
                          lambda: "a" - Q(1, "s"), lambda: Q(1, "s") * "a", lambda: Q(1, "s") * None,
                          lambda: Q(1, "s") * True, lambda: Q(1, "s") / "a", lambda: Q(1, "s") / 0,
                          lambda: Q(1, "s") / Q(0, "s"), lambda: Q(1, "s") * Q(1, "s")):
            with self.subTest():
                with self.assertRaises(InputError):
                    operation()

    def test_b2_D28_a_non_finite_or_overflowing_result_is_refused(self):
        for operation in (lambda: Q(1e308, "s") * 10, lambda: Q(1e308, "s") + Q(1e308, "s"),
                          lambda: Q(10 ** 400, "s") * 1.5, lambda: Q(1, "s") * float("nan"),
                          lambda: Q(1e308, "s").to("ms", qt.TIME_CONVERSIONS)):
            with self.subTest():
                with self.assertRaises(NonFinite):
                    operation()

    def test_b2_D28_a_quantity_must_have_a_finite_number_and_a_unit(self):
        for value, unit in ((float("nan"), "s"), (float("inf"), "s"), (True, "s"), ("5", "s"), (None, "s"),
                            (1, ""), (1, "  "), (1, None), (1, 5)):
            with self.subTest(value=value, unit=unit):
                with self.assertRaises(InputError):
                    Q(value, unit)

    def test_b2_D28_conversion_arguments_are_checked(self):
        with self.assertRaises(InputError):
            Q(1, "s").to("ms", None)
        with self.assertRaises(InputError):
            Q(1, "s").to("", qt.TIME_CONVERSIONS)
        with self.assertRaises(InputError):
            Q(1, "s").to("ms", {("s", "ms"): float("nan")})
        with self.assertRaises(InputError):
            Q(1, "s").to("ms", {("s", "ms"): "1000"})

    def test_the_supplied_tables_cannot_be_edited(self):
        with self.assertRaises(TypeError):
            qt.RATIO_CONVERSIONS[("percent", "ratio")] = 1


if __name__ == "__main__":
    unittest.main()
