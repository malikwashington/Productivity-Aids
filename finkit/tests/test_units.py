from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError

from finkit.units import ISO4217, XBRLI, Measure, Unit, read_units

CUSTOM = "http://example.test/custom"
USD = Measure(ISO4217, "USD")
SHARES = Measure(XBRLI, "shares")

DECLARATIONS = """
<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
<xbrli:unit id="same_usd"><xbrli:measure>currency:USD</xbrli:measure></xbrli:unit>
<xbrli:unit id="USD_per_share"><xbrli:divide>
  <xbrli:unitNumerator><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unitNumerator>
  <xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unitDenominator>
</xbrli:divide></xbrli:unit>
<xbrli:unit id="customUSD"><xbrli:measure>custom:USD</xbrli:measure></xbrli:unit>
"""


def page(declarations=DECLARATIONS, body=""):
    return (f'<html xmlns:xbrli="{XBRLI}" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL" '
            f'xmlns:iso4217="{ISO4217}" xmlns:currency="{ISO4217}" xmlns:custom="{CUSTOM}">'
            f'<body><div style="display:none"><ix:header>{declarations}</ix:header></div>{body}</body></html>').encode()


class ReadUnitsTests(unittest.TestCase):
    def test_plain_aliased_divided_and_custom_units(self):
        self.assertEqual(read_units(page()), {
            "usd": Unit((USD,), (), False),
            "same_usd": Unit((USD,), (), False),
            "USD_per_share": Unit((USD,), (SHARES,), False),
            "customUSD": Unit((Measure(CUSTOM, "USD"),), (), False),
        })

    def test_str_and_bytes_read_the_same(self):
        self.assertEqual(read_units(page()), read_units(page().decode()))

    def test_measures_are_sorted_and_repeats_are_kept(self):
        markup = b'''<html xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:iso="http://www.xbrl.org/2003/iso4217" xmlns:z="urn:z" xmlns:x="urn:x"><ix:header>
<xbrli:unit id="mixed"><xbrli:divide><xbrli:unitNumerator>
<xbrli:measure>z:Beta</xbrli:measure><xbrli:measure>iso:USD</xbrli:measure>
<xbrli:measure>z:Alpha</xbrli:measure><xbrli:measure>iso:USD</xbrli:measure>
</xbrli:unitNumerator><xbrli:unitDenominator>
<xbrli:measure>x:Zed</xbrli:measure><xbrli:measure>x:Alpha</xbrli:measure>
</xbrli:unitDenominator></xbrli:divide></xbrli:unit></ix:header></html>'''
        self.assertEqual(read_units(markup), {"mixed": Unit(
            (USD, USD, Measure("urn:z", "Alpha"), Measure("urn:z", "Beta")),
            (Measure("urn:x", "Alpha"), Measure("urn:x", "Zed")), False,
        )})

    def test_prefixes_are_resolved_in_the_scope_of_the_measure(self):
        markup = b'''<html xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:p="urn:outer"><ix:header>
<xbrli:unit id="outer"><xbrli:measure>p:Thing</xbrli:measure></xbrli:unit>
<xbrli:unit id="inner" xmlns:p="urn:inner"><xbrli:measure>p:Thing</xbrli:measure></xbrli:unit>
</ix:header></html>'''
        self.assertEqual(read_units(markup), {
            "outer": Unit((Measure("urn:outer", "Thing"),), (), False),
            "inner": Unit((Measure("urn:inner", "Thing"),), (), False),
        })

    def test_prefix_case_does_not_matter(self):
        markup = (f'<html xmlns:XBRLI="{XBRLI}" xmlns:ISO="{ISO4217}"><ix:header>'
                  '<XBRLI:unit id="u"><XBRLI:measure>ISO:USD</XBRLI:measure></XBRLI:unit></ix:header></html>')
        self.assertTrue(read_units(markup)["u"].is_usd())

    def test_a_unit_outside_the_header_is_not_read(self):
        outside = '<xbrli:unit id="stray"><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unit>'
        self.assertNotIn("stray", read_units(page(body=outside)))

    def test_a_declared_inline_namespace_under_another_prefix_is_the_header(self):
        markup = (f'<html xmlns:xbrli="{XBRLI}" xmlns:i="http://www.xbrl.org/2013/inlineXBRL" xmlns:iso="{ISO4217}">'
                  '<i:header><xbrli:unit id="u"><xbrli:measure>iso:USD</xbrli:measure></xbrli:unit></i:header></html>')
        self.assertTrue(read_units(markup)["u"].is_usd())

    def test_no_declarations(self):
        self.assertEqual(read_units(page(declarations="")), {})

    def test_conflicting_declarations_are_marked_and_are_not_usd(self):
        declarations = DECLARATIONS + '''
<xbrli:unit id="clash"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
<xbrli:unit id="clash"><xbrli:measure>custom:USD</xbrli:measure></xbrli:unit>'''
        units = read_units(page(declarations))
        self.assertTrue(units["clash"].conflict)
        self.assertFalse(units["clash"].is_usd())
        self.assertEqual(units["clash"].numerator, (USD,))     # the first declaration is kept

    def test_identical_duplicate_declarations_do_not_conflict(self):
        declarations = DECLARATIONS + '''
<xbrli:unit id="duplicate"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
<xbrli:unit id="duplicate"><xbrli:measure>currency:USD</xbrli:measure></xbrli:unit>'''
        self.assertEqual(read_units(page(declarations))["duplicate"], Unit((USD,), (), False))


class UnitBehaviourTests(unittest.TestCase):
    def test_label_joins_numerators_and_marks_the_denominator(self):
        cases = [
            (Unit((USD,), (), False), "USD"),
            (Unit((USD, SHARES), (), False), "USD*shares"),
            (Unit((USD,), (SHARES,), False), "USD/shares"),
            (Unit((), (), False), ""),
        ]
        for unit, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(unit.label(), expected)

    def test_is_usd_requires_the_exact_measure_no_denominator_and_no_conflict(self):
        cases = [
            (Unit((USD,), (), False), True),
            (Unit((Measure(CUSTOM, "USD"),), (), False), False),
            (Unit((Measure(ISO4217, "usd"),), (), False), False),
            (Unit((USD, USD), (), False), False),
            (Unit((USD,), (SHARES,), False), False),
            (Unit((USD,), (), True), False),
            (Unit((), (), False), False),
        ]
        for unit, expected in cases:
            with self.subTest(unit=unit):
                self.assertIs(unit.is_usd(), expected)

    def test_measure_and_unit_are_frozen(self):
        unit = Unit((USD,), (), False)
        for instance, name in ((USD, "local"), (unit, "conflict")):
            with self.subTest(instance=type(instance).__name__):
                with self.assertRaises(FrozenInstanceError):
                    setattr(instance, name, "changed")


if __name__ == "__main__":
    unittest.main()
