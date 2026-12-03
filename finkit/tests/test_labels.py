from __future__ import annotations

import gzip
import unittest
from html import escape
from pathlib import Path

from finkit import ixbrl, labels, metrics

METRICS = metrics.load()
HEADER = """<div style="display:none"><ix:header>
<xbrli:context id="fy"><xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="py"><xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="seg"><xbrli:entity><xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementBusinessSegmentsAxis">x:AMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
<xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>
</ix:header></div>"""


def fig(tag, text="1", context="fy"):
    return f'<ix:nonFraction name="us-gaap:{tag}" contextRef="{context}" unitRef="usd">{text}</ix:nonFraction>'


def table(*rows):
    return "<table>" + "".join(
        "<tr>" + "".join(cell if cell.startswith("<td") else f"<td>{cell}</td>" for cell in row) + "</tr>"
        for row in rows) + "</table>"


def read(*parts):
    return ixbrl.read_page("<html><body>" + HEADER + "".join(parts) + "</body></html>")


def table_index(page):
    return next(i for i, block in enumerate(page.blocks) if block.kind == "table")


INCOME_ROWS = (
    ("", "2025", "2024"),
    ("Revenues", fig("Revenues", "100"), fig("Revenues", "90", "py")),
    ("Operating income", fig("OperatingIncomeLoss", "20"), fig("OperatingIncomeLoss", "18", "py")),
    ("Income taxes", fig("IncomeTaxExpenseBenefit", "5"), ""),
    ("Net income", fig("NetIncomeLoss", "15"), ""),
    ("Earnings per share", fig("EarningsPerShareBasic", "1.5"), ""),
)


class Normalise(unittest.TestCase):
    def test_cases(self):
        cases = {
            "Net Income (Loss)": "net income loss",
            "Revenues(1)": "revenues",
            "Revenues (a)": "revenues",
            "Revenue (Note 3)": "revenue",
            "Revenue1": "revenue",
            "Total revenues:": "total revenues",
            "Owners’ equity": "owners' equity",
            "Research &\n development": "research & development",
            "2025": "",
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(labels.normalise(text), want)
                self.assertEqual(labels.normalise(want), want)

    def test_generic_labels(self):
        for text in ("", "total", "Balance at end of year", "December 31", "Consolidated total"):
            self.assertTrue(labels.is_generic(labels.normalise(text)), text)
        for text in ("Total revenues", "Net income"):
            self.assertFalse(labels.is_generic(labels.normalise(text)), text)

    def test_passes_needs_an_accept_and_no_reject(self):
        rule = {"accept": [r"\brevenues?\b"], "reject": [r"\bsegment\b"]}
        self.assertTrue(labels.passes(rule, "total revenues"))
        self.assertFalse(labels.passes(rule, "segment revenues"))
        self.assertFalse(labels.passes(rule, "net sales"))
        self.assertFalse(labels.passes(rule, ""))


class Places(unittest.TestCase):
    def test_row_label_heading_and_column_headings(self):
        page = read(table(
            ("", "<td colspan='2'>Year ended</td>"),
            ("", "Products", "Services"),
            ("Revenue by type", "", ""),
            ("Total", fig("Revenues", "7"), fig("Revenues", "8", "py")),
        ))
        first, second = labels.places(page, [1, 0])
        self.assertEqual((first["ordinal"], first["row"], first["position"]), (0, 3, 1))
        self.assertEqual((first["row_label"], first["heading"]), ("Total", "Revenue by type"))
        # Spans that only touch still count: "Services" (column 2) and the
        # row label above (column 0) both count for the figure in column 1.
        self.assertEqual(first["column_headings"], ["Year ended", "Products", "Services", "Revenue by type"])
        self.assertEqual(second["column_headings"], ["Year ended", "Products", "Services"])

    def test_a_rowspan_shifts_the_grid(self):
        page = read(table(
            ("<td rowspan='2'>Side</td>", "A", "B", "C", "D"),
            ("x", "y", "z", "w"),
            ("Label", "", "", "", fig("Revenues")),
        ))
        place, = labels.places(page, [0])
        self.assertEqual(place["column_headings"], ["C", "D", "z", "w"])

    def test_notes_and_numbers_are_not_headings(self):
        page = read(table(
            ("Operating expenses", ""),
            ("(in millions)", ""),
            ("Year ended December 31", ""),
            ("Item 7", ""),
            ("Total", fig("Revenues")),
        ))
        self.assertEqual(labels.places(page, [0])[0]["heading"], "Operating expenses")

    def test_a_figure_in_prose_has_no_place(self):
        self.assertEqual(labels.places(read(f"<p>Revenue was {fig('Revenues')}</p>"), [0]), [])


class StatementsOf(unittest.TestCase):
    def test_an_income_statement_by_its_tags(self):
        page = read(table(*INCOME_ROWS))
        self.assertEqual(labels.statements_of(page, table_index(page)), {"income"})

    def test_each_income_condition_is_needed(self):
        for dropped in ("NetIncomeLoss", "EarningsPerShareBasic", "Revenues"):
            rows = [row for row in INCOME_ROWS if dropped not in "".join(row)]
            if dropped == "Revenues":
                rows = [row for row in rows if "IncomeTax" not in "".join(row)]
            page = read(table(*rows))
            with self.subTest(dropped=dropped):
                self.assertEqual(labels.statements_of(page, table_index(page)), set())

    def test_dimensioned_figures_do_not_count(self):
        rows = [tuple(cell.replace('contextRef="fy"', 'contextRef="seg"') for cell in row) for row in INCOME_ROWS]
        page = read(table(*rows))
        self.assertEqual(labels.statements_of(page, 0), set())

    def test_balance_sheet_and_cash_flow_by_tags(self):
        page = read(table(("Total assets", fig("Assets")), ("Total liabilities", fig("Liabilities"))))
        self.assertEqual(labels.statements_of(page, 0), {"balance_sheet"})
        page = read(table(("Operating", fig("NetCashProvidedByUsedInOperatingActivities")),
                          ("Investing", fig("NetCashProvidedByUsedInInvestingActivities"))))
        self.assertEqual(labels.statements_of(page, 0), {"cash_flow"})
        page = read(table(("Operating", fig("NetCashProvidedByUsedInOperatingActivities"))))
        self.assertEqual(labels.statements_of(page, 0), set())

    def caption(self, text):
        page = read(f"<p>{escape(text)}</p>", table(("Item", fig("Revenues"))))
        return labels.statements_of(page, table_index(page))

    def test_captions_that_classify(self):
        cases = {
            "Consolidated Statement of earnings for the fiscal year ended June 30, 2025": {"income"},
            "STATEMENTS OF OPERATIONS FOR THE FISCAL YEARS ENDED 2025 AND 2024": {"income"},
            "Statements of income for the nine months ended September 30, 2025": {"income"},
            "Consolidated statements of income (in thousands)": {"income"},
            "The statements follow. Consolidated statements of income": {"income"},
            "Consolidated statements of cash flows for the fiscal years ended 2025 and 2024 (in millions)": {"cash_flow"},
            "Balance sheets for the periods ended December 31, 2025 and 2024": {"balance_sheet"},
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.caption(text), want)

    def test_captions_that_do_not(self):
        for text in (
            "Segment information for the years ended December 31, 2025, 2024 and 2023",
            "Segment information comparing consolidated statements of income for the years ended December 31, 2025",
            "Selected figures from statements of operations for the year ended June 30, 2025",
            "Reconciliation to consolidated statements of income",
            "Consolidated statements of income (supplemental, in thousands)",
            "Statements of income for the years ended December 31, 2025 and 2024 by segment",
            "Statements of income for the year ending December 31, 2025",
            "Statements of income for the year ended December 31, 2025 (" + "x" * 59 + ")",
            "Consolidated statements of income are discussed below.",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.caption(text), set())

    def test_the_caption_is_the_nearest_prose_within_three_blocks(self):
        title = "<p>Consolidated balance sheets</p>"
        other = table(("x",))
        page = read(title, other, other, table(("Item", fig("Revenues"))))
        self.assertEqual(labels.statements_of(page, 3), {"balance_sheet"})
        page = read(title, other, other, other, table(("Item", fig("Revenues"))))
        self.assertEqual(labels.statements_of(page, 4), set())

    def test_a_title_in_the_first_three_rows_counts_and_in_the_fourth_does_not(self):
        rows = [("",), ("",), ("Statements of operations for the year ended December 31, 2025",), ("Item", fig("Revenues"))]
        self.assertEqual(labels.statements_of(read(table(*rows)), 0), {"income"})
        self.assertEqual(labels.statements_of(read(table(("",), *rows)), 0), set())

    def test_a_table_row_keeps_its_unit_note(self):
        # Only prose drops a trailing unit note when no period follows the title.
        rows = [("Consolidated balance sheets (in millions)",), ("Item", fig("Revenues"))]
        self.assertEqual(labels.statements_of(read(table(*rows)), 0), set())


class Check(unittest.TestCase):
    OPERATING = METRICS["operating_income"]

    def test_operating_income_in_the_income_statement_passes(self):
        page = read(table(*INCOME_ROWS))
        self.assertEqual(labels.check(self.OPERATING, page, [2]),
                         {"ok": True, "cause": None, "label": "Operating income", "ordinal": 2})

    def test_a_passing_label_outside_the_statement_is_refused(self):
        page = read("<p>Segment information for the years ended December 31, 2025 and 2024</p>",
                    table(("Total operating profit*", fig("OperatingIncomeLoss"))))
        self.assertEqual(labels.check(self.OPERATING, page, [0]),
                         {"ok": False, "cause": "not in statement", "label": "Total operating profit*", "ordinal": None})

    def test_a_label_that_does_not_mean_the_metric_is_refused(self):
        rows = list(INCOME_ROWS)
        rows[2] = ("Total segment operating income(1)", fig("OperatingIncomeLoss"), "")
        self.assertEqual(labels.check(self.OPERATING, read(table(*rows)), [2])["cause"], "label mismatch")

    def test_a_generic_row_label_takes_the_heading(self):
        page = read(table(("Revenues:",), ("Products", fig("Assets", "5")), ("Total", fig("Revenues", "9"))))
        verdict = labels.check(METRICS["revenue"], page, [1])
        self.assertEqual((verdict["ok"], verdict["label"]), (True, "Revenues: Total"))

    def test_a_figure_only_in_prose_has_no_printed_label(self):
        verdict = labels.check(METRICS["revenue"], read(f"<p>Revenue was {fig('Revenues')}.</p>"), [0])
        self.assertEqual(verdict["cause"], "no printed label")

    def test_no_label_rule_always_passes(self):
        self.assertTrue(labels.check({"kind": "duration"}, read("<p>x</p>"), [])["ok"])

    def test_label_strict_refuses_a_rejected_place_even_after_a_clean_one(self):
        definition = METRICS["depreciation_amortization"]
        page = read(table(("Depreciation and amortization", fig("DepreciationDepletionAndAmortization")),
                          ("Accumulated depreciation and amortization", fig("DepreciationDepletionAndAmortization"))))
        verdict = labels.check(definition, page, [0, 1])
        self.assertEqual((verdict["ok"], verdict["cause"]), (False, "label mismatch"))

    def test_a_long_label_is_cut_and_quotes_made_single(self):
        page = read(table(('Segment "A" ' + "x" * 90, fig("Revenues"))))
        label = labels.check(METRICS["revenue"], page, [0])["label"]
        self.assertEqual((len(label), label[-1], label[8]), (80, "…", "'"))


class DisneyPage(unittest.TestCase):
    """The pinned Disney 10-Q (quarter ended 2025-12-27) read end to end."""

    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parent / "fixtures" / "dis-20251227.htm.gz"
        cls.page = ixbrl.read_page(gzip.decompress(path.read_bytes()))

    def ordinals(self, name):
        """Every printed figure of the undimensioned quarter fact `name`."""
        return [f.ordinal for f in self.page.figures
                if f.name == name and f.context and not f.context.members
                and (f.context.period_start, f.context.period_end) == ("2025-09-28", "2025-12-27")]

    def test_the_three_statements_are_found(self):
        found = {i: labels.statements_of(self.page, i)
                 for i, block in enumerate(self.page.blocks) if block.kind == "table"}
        self.assertEqual({i: s for i, s in found.items() if s},
                         {13: {"income"}, 17: {"balance_sheet"}, 19: {"cash_flow"}})

    def test_revenue_passes_and_segment_operating_income_is_refused(self):
        revenue = labels.check(METRICS["revenue"], self.page, self.ordinals("us-gaap:Revenues"))
        self.assertEqual((revenue["ok"], revenue["label"]), (True, "Total revenues"))
        operating = labels.check(METRICS["operating_income"], self.page, self.ordinals("us-gaap:OperatingIncomeLoss"))
        self.assertEqual((operating["ok"], operating["cause"], operating["label"]),
                         (False, "label mismatch", "Total segment operating income(1)"))


if __name__ == "__main__":
    unittest.main()
