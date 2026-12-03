from __future__ import annotations

import unittest
from decimal import Context, Decimal, localcontext

from llmkit import exactcalc as ec


def item(rule, *inputs, places=None, **extra):
    body = {"rule": rule, "inputs": [{"role": r, "value": v} for r, v in inputs], **extra}
    if places is not None:
        body["places"] = places
    return body


class RecomputeTest(unittest.TestCase):
    def test_sum_keeps_finest_scale(self):
        self.assertEqual(ec.recompute(item("sum", ("plus", "1.5"), ("plus", "2.25"),
                                           ("minus", "0.75"))), "3.00")
        self.assertEqual(ec.recompute(item("sum", ("minus", "5"))), "-5")

    def test_ratio_and_growth(self):
        self.assertEqual(ec.recompute(item("ratio", ("plus", "1"), ("over", "8"), places=3)),
                         "0.125")
        self.assertEqual(ec.recompute(item("growth", ("current", "90"), ("prior", "120"),
                                           places=4)), "-0.2500")

    def test_half_even_on_exact_remainder(self):
        # 0.105 is a tie at two places: half-even gives 0.10, and 0.115 gives 0.12.
        self.assertEqual(ec.recompute(item("growth", ("current", "110.5"), ("prior", "100"),
                                           places=2)), "0.10")
        self.assertEqual(ec.recompute(item("growth", ("current", "111.5"), ("prior", "100"),
                                           places=2)), "0.12")
        # A quotient first rounded to 3 places (0.1250) and then to 2 would give 0.12;
        # the true value 0.12500001 is above the tie and must give 0.13.
        self.assertEqual(ec.recompute(item("ratio", ("plus", "12500001"), ("over", "100000000"),
                                           places=2)), "0.13")
        self.assertEqual(ec.recompute(item("ratio", ("minus", "1"), ("over", "8"), places=2)),
                         "-0.12")

    def test_independent_of_decimal_context(self):
        big = "1234567890123456789012345678901234567890.5"
        expected = ec.recompute(item("sum", ("plus", big), ("plus", "0.5")))
        with localcontext(Context(prec=3)):
            self.assertEqual(ec.recompute(item("sum", ("plus", big), ("plus", "0.5"))), expected)
        self.assertEqual(expected, "1234567890123456789012345678901234567891.0")

    def test_no_negative_zero(self):
        self.assertEqual(ec.recompute(item("ratio", ("minus", "1"), ("over", "1000"),
                                           places=2)), "0.00")

    def test_refusals(self):
        for bad in (
            item("ratio", ("plus", "1"), ("over", "0"), places=2),
            item("ratio", ("plus", "1"), ("over", "-4"), places=2),
            item("growth", ("current", "1"), ("prior", "0"), places=2),
            item("growth", ("current", "1"), ("current", "2"), places=2),
            item("growth", ("current", "1"), places=2),
            item("ratio", ("plus", "1"), ("over", "2")),                 # no places
            item("ratio", ("plus", "1"), ("over", "2"), places=True),
            item("ratio", ("plus", "1"), ("over", "2"), places=10 ** 6),
            item("sum", ("plus", "1e3")),
            item("sum", ("plus", " 1")),
            item("sum", ("plus", "NaN")),
            item("sum", ("over", "1")),                                  # role not in rule
            item("median", ("plus", "1")),
            {"rule": "sum", "inputs": []},
            {"rule": "sum", "inputs": [{"role": "plus", "value": 1}]},
            "not an item",
        ):
            self.assertIsNone(ec.recompute(bad), bad)


class CalcIdTest(unittest.TestCase):
    def test_ignores_display_fields_and_key_order(self):
        a = item("sum", ("plus", "1"), handle="x", kind="evidence")
        b = dict(reversed(list(item("sum", ("plus", "1"), handle="y").items())))
        self.assertEqual(ec.calc_id(a), ec.calc_id(b))
        self.assertRegex(ec.calc_id(a), r"^C-[0-9a-f]{16}$")

    def test_inputs_change_the_id(self):
        self.assertNotEqual(ec.calc_id(item("sum", ("plus", "1"))),
                            ec.calc_id(item("sum", ("plus", "1.0"))))


class FallbackTest(unittest.TestCase):
    def test_fallback_only_where_gate_missing(self):
        main = {"a": {"value": "1"}, "b": None, "c": None}
        fallback = {"a": {"value": "9"}, "b": {"value": "2"}, "c": {"value": "3"},
                    "d": {"value": "4"}, "e": None}
        merged = ec.merge_fallback(main, fallback, gate_present={"c"}, basis="alt",
                                   label="Alternative")
        self.assertEqual(merged["a"], {"value": "1"})
        self.assertEqual(merged["b"], {"value": "2", "basis": "alt", "label": "Alternative"})
        self.assertIsNone(merged["c"])          # gate present: a real gap stays a gap
        self.assertEqual(merged["d"]["basis"], "alt")
        self.assertNotIn("e", merged)
        self.assertEqual(list(merged), ["a", "b", "c", "d"])
        self.assertEqual(fallback["b"], {"value": "2"})


class SumOfPartsTest(unittest.TestCase):
    def test_only_complete_keys(self):
        first = {("s", "p1"): {"value": "1.5", "start": "1"},
                 ("s", "p2"): {"value": "2", "start": "1"},
                 ("s", "p3"): {"value": "7", "start": "1"},
                 ("s", "p4"): {"value": "1", "start": "1"}}
        second = {("s", "p1"): {"value": "0.25", "start": "1"},
                  ("s", "p3"): {"value": "1", "start": "1"},
                  ("s", "p4"): {"value": "1", "start": "2"}}
        totals = ec.sum_of_parts([first, second], covered={("s", "p3")},
                                 same=lambda a, b: a["start"] == b["start"])
        self.assertEqual([t["key"] for t in totals], [("s", "p1")])
        self.assertEqual(totals[0]["value"], "1.75")
        self.assertEqual(totals[0]["parts"], [first[("s", "p1")], second[("s", "p1")]])

    def test_regression_tiny_and_long_values_stay_plain_and_exact(self):
        # Summing with Decimal under the default context printed "1E-7" for this and
        # rounded the long value to 28 digits; both broke later exact recomputation.
        tiny = ec.sum_of_parts([{"k": {"value": "0.0000001"}}, {"k": {"value": "0"}}])
        self.assertEqual(tiny[0]["value"], "0.0000001")
        long = ec.sum_of_parts([{"k": {"value": "12345678901234567890123456789.5"}},
                                {"k": {"value": "0.1"}}])
        self.assertEqual(long[0]["value"], "12345678901234567890123456789.6")

    def test_empty(self):
        self.assertEqual(ec.sum_of_parts([]), [])


class PrintedTest(unittest.TestCase):
    def test_parse_printed(self):
        cases = {"1,234.5": "1234.5", "(56)": "-56", "($56)": "-56", "$(56)": "-56",
                 "−12": "-12", "-$3": "-3", "$-3": "-3", "€ 7": "7", ".5": "0.5"}
        for printed, expected in cases.items():
            self.assertEqual(ec.parse_printed(printed), Decimal(expected), printed)
        for bad in ("1e3", "1_000", "NaN", "12,34", "", "(-5)", "abc", None, "1,000,00"):
            self.assertIsNone(ec.parse_printed(bad), bad)

    def test_scale_of(self):
        self.assertEqual(ec.scale_of("2,104", "2104000000"), "millions")
        self.assertEqual(ec.scale_of("(56)", "-56000"), "thousands")
        self.assertEqual(ec.scale_of("$1.5", "1500000000"), "billions")
        self.assertEqual(ec.scale_of("17", "17.00"), "units")
        self.assertIsNone(ec.scale_of("2.1", "2104000000"))   # rounded, not the same number
        self.assertIsNone(ec.scale_of("56", "-56000"))
        self.assertIsNone(ec.scale_of("1e3", "1000"))
        self.assertIsNone(ec.scale_of("5", "not a number"))

    def test_as_percentage(self):
        self.assertEqual(ec.as_percentage("0.12345"), "12.3%")
        self.assertEqual(ec.as_percentage("0.12355"), "12.4%")
        self.assertEqual(ec.as_percentage("0.12345", places=0), "12%")
        self.assertEqual(ec.as_percentage("-0.0004"), "0.0%")
        self.assertEqual(ec.as_percentage("-0.25"), "-25.0%")
        self.assertEqual(ec.as_percentage("1.5", places=2), "150.00%")
        self.assertIsNone(ec.as_percentage("NaN"))
        self.assertIsNone(ec.as_percentage(0.5))       # floats are refused, not trusted


class RoundingTest(unittest.TestCase):
    def test_consistent(self):
        self.assertTrue(ec.rounding_consistent("2104000000", "2100000000"))
        self.assertTrue(ec.rounding_consistent("2150000000", "2200000000"))   # tie
        self.assertTrue(ec.rounding_consistent("-2104", "-2100"))
        self.assertTrue(ec.rounding_consistent("17.25", "17.25"))
        self.assertFalse(ec.rounding_consistent("2104000000", "2200000000"))
        self.assertFalse(ec.rounding_consistent("2104", "-2100"))
        self.assertFalse(ec.rounding_consistent("2104", "2104.3"))   # finer is not rounding
        self.assertFalse(ec.rounding_consistent("2104", "2105"))     # same precision

    def test_trailing_zeros_are_padding_unless_exponent_given(self):
        # "$2.0 billion" scaled to units reads as rounded to the billion...
        self.assertTrue(ec.rounding_consistent("2400000000", "2000000000"))
        # ...unless the caller says it was printed to the hundred million.
        self.assertFalse(ec.rounding_consistent("2400000000", "2000000000", exponent=8))
        self.assertTrue(ec.rounding_consistent("2040000000", "2000000000", exponent=8))

    def test_zero(self):
        self.assertFalse(ec.rounding_consistent("0.3", "0"))
        self.assertTrue(ec.rounding_consistent("0.3", "0", exponent=0))
        self.assertTrue(ec.rounding_consistent("0", "0.0"))

    def test_long_values_not_misread_by_context_precision(self):
        # Decimal.normalize() rounds to 28 digits and would place this value's last
        # digit at 10**3, making the hundreds-rounded figure look finer than it.
        exact = "1234567890123456789012345678901"     # 31 significant digits
        self.assertTrue(ec.rounding_consistent(exact, "1234567890123456789012345678900"))
        self.assertFalse(ec.rounding_consistent(exact, "1234567890123456789012345678000"))

    def test_settle(self):
        self.assertEqual(ec.settle([("2104000000", True), ("2100000000", False),
                                    ("2104000000.0", True)]), "2104000000")
        self.assertEqual(ec.settle([("5", False), ("5.0", False)]), "5")
        self.assertIsNone(ec.settle([("2104", True), ("2105", True)]))
        self.assertIsNone(ec.settle([("2104", True), ("2300", False)]))
        self.assertIsNone(ec.settle([("2100", False), ("2000", False)]))   # nothing precise
        self.assertIsNone(ec.settle([("2104", True), ("oops", False)]))
        self.assertIsNone(ec.settle([]))
        self.assertIsNone(ec.settle([("2400000000", True), ("2000000000", False, 8)]))


if __name__ == "__main__":
    unittest.main()
