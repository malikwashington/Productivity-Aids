from __future__ import annotations

import os
import tempfile
import unittest

from devtools.testkit import assert_matches, captured_output
from xlkit.parity import Link, PathError, check, get_path, main, table_links
from xlkit.tests import books
from xlkit.workbook import Sheet, Workbook, read_workbook


def cell(value, formula=None):
    return {"value": value, "formula": formula, "type": "number"}


def workbook():
    return Workbook(
        sheets={
            "Model": Sheet("Model", "visible", {
                "A2": cell("X-1"),
                "B2": cell(10000),
                "C2": cell(True),
                "D2": cell(600, 'IF($B2=0,"",B2*Inputs!$B$1)'),
                "A3": cell("X-2"),
                "B3": cell(14000),
                "C3": cell(False),
                "D3": cell(840, 'IF($B3=0,"",B3*Inputs!$B$1)'),
                "D4": cell("", 'IF($B4=0,"",B4*Inputs!$B$1)'),
                "D10": cell(1440, "SUM(D2:D6)"),
                "E10": cell(1800.0000000000002, "D10/(1-$B$8)"),
            }),
            "Inputs": Sheet("Inputs", "visible", {"B1": cell(0.06)}),
        },
        defined_names={},
        vba_modules={},
    )


def output():
    return {
        "items": [
            {"code": "X-1", "value": 10000, "flag": True, "cost": 600.0},
            {"code": "X-2", "value": 14000, "flag": False, "cost": 840.0000000000001},
        ],
        "totals": {"cost": 1440, "grossed_up": 1800.0},
    }


ITEM_LINKS = table_links("Model", first_row=2, count=2, list_path="items", columns={
    "A": "code", "B": "value", "C": "flag", "D": "cost",
})

TOTAL_LINKS = [Link("Model!D10", "totals.cost"), Link("Model!E10", "totals.grossed_up")]


class GetPathTest(unittest.TestCase):
    def test_keys_and_indexes(self):
        assert_matches(self, get_path(output(), "items[1].code"), "X-2")
        assert_matches(self, get_path(output(), "totals.cost"), 1440)

    def test_missing_key_raises(self):
        with self.assertRaises(PathError):
            get_path(output(), "items[0].tax")

    def test_index_out_of_range_raises(self):
        with self.assertRaises(PathError):
            get_path(output(), "items[5].value")

    def test_malformed_path_raises(self):
        with self.assertRaises(PathError):
            get_path(output(), "items[x]")

    def test_index_into_a_string_raises(self):
        # Regression: "items[0].code[0]" returned "X", the first character of the code.
        with self.assertRaises(PathError):
            get_path(output(), "items[0].code[0]")

    def test_index_into_a_mapping_raises(self):
        # Regression: an index step on a dict with integer keys looked the key up.
        with self.assertRaises(PathError):
            get_path({"by_id": {0: "zero"}}, "by_id[0]")

    def test_key_on_a_list_raises(self):
        with self.assertRaises(PathError):
            get_path(output(), "items.code")

    def test_tuples_index_like_lists(self):
        assert_matches(self, get_path({"pair": (1, 2)}, "pair[1]"), 2)


class TableLinksTest(unittest.TestCase):
    def test_one_link_per_column_per_row(self):
        assert_matches(self, [[l.cell, l.path] for l in ITEM_LINKS], [
            ["Model!A2", "items[0].code"], ["Model!B2", "items[0].value"],
            ["Model!C2", "items[0].flag"], ["Model!D2", "items[0].cost"],
            ["Model!A3", "items[1].code"], ["Model!B3", "items[1].value"],
            ["Model!C3", "items[1].flag"], ["Model!D3", "items[1].cost"],
        ])


class CheckTest(unittest.TestCase):
    def test_everything_matches(self):
        report = check(workbook(), output(), ITEM_LINKS + TOTAL_LINKS)
        self.assertTrue(report.ok)
        assert_matches(self, report.counts(), {"match": 10, "mismatch": 0, "missing": 0, "uncached": 0})

    def test_floats_within_tolerance_match_and_ints_equal_floats(self):
        report = check(workbook(), output(), ITEM_LINKS)
        assert_matches(self, report.status("Model!D3"), "match")
        assert_matches(self, report.status("Model!D2"), "match")

    def test_number_outside_tolerance_is_a_mismatch(self):
        out = output()
        out["items"][1]["cost"] = 839.99
        report = check(workbook(), out, ITEM_LINKS)
        self.assertFalse(report.ok)
        assert_matches(self, report.status("Model!D3"), "mismatch")

    def test_tolerance_is_adjustable(self):
        out = output()
        out["items"][1]["cost"] = 839.99
        assert_matches(self, check(workbook(), out, ITEM_LINKS, abs_tol=0.05).status("Model!D3"), "match")

    def test_boolean_does_not_match_number(self):
        out = output()
        out["items"][0]["flag"] = 1
        assert_matches(self, check(workbook(), out, ITEM_LINKS).status("Model!C2"), "mismatch")

    def test_strings_compare_exactly(self):
        out = output()
        out["items"][1]["code"] = "x-2"
        assert_matches(self, check(workbook(), out, ITEM_LINKS).status("Model!A3"), "mismatch")

    def test_path_absent_from_output_is_missing(self):
        report = check(workbook(), output(), [Link("Model!D4", "items[2].cost")])
        self.assertFalse(report.ok)
        assert_matches(self, report.status("Model!D4"), "missing")

    def test_blank_cell_matches_none(self):
        out = {"x": None, "y": ""}
        report = check(workbook(), out, [Link("Model!D4", "x"), Link("Model!Z1", "y")], cover=[])
        self.assertTrue(report.ok)

    def test_blank_cell_does_not_match_zero(self):
        report = check(workbook(), {"x": 0}, [Link("Model!D4", "x")])
        assert_matches(self, report.status("Model!D4"), "mismatch")

    def test_unknown_sheet_raises_naming_it(self):
        # Was a bare KeyError('Nope') from deep inside the workbook lookup.
        with self.assertRaisesRegex(ValueError, "'Nope'"):
            check(workbook(), output(), [Link("Nope!A1", "items[0].value")])

    def test_unknown_cover_sheet_raises_naming_it(self):
        with self.assertRaisesRegex(ValueError, "'Outputs'"):
            check(workbook(), output(), ITEM_LINKS, cover=["Model", "Outputs"])

    def test_cell_without_a_sheet_raises(self):
        with self.assertRaisesRegex(ValueError, "'D2'"):
            check(workbook(), output(), [Link("D2", "items[0].cost")])


class SheetNamesInLinksTest(unittest.TestCase):
    """Regression: the cell was split with split("!"), so a quoted sheet name stayed
    quoted (KeyError) and a sheet name containing "!" did not unpack (ValueError)."""

    def book(self):
        return Workbook(sheets={
            "My Sheet": Sheet("My Sheet", "visible", {"A1": cell(1)}),
            "Q1!Plan": Sheet("Q1!Plan", "visible", {"A1": cell(2)}),
            "Bob's": Sheet("Bob's", "visible", {"A1": cell(3, "1+2")}),
        }, defined_names={}, vba_modules={})

    def test_quoted_and_unquoted_names(self):
        links = [
            Link("'My Sheet'!A1", "a"), Link("My Sheet!A1", "a"),
            Link("'Q1!Plan'!A1", "b"), Link("Q1!Plan!A1", "b"),
            Link("'Bob''s'!A1", "c"),
        ]
        report = check(self.book(), {"a": 1, "b": 2, "c": 3}, links)
        assert_matches(self, [r.status for r in report.results], ["match"] * 5)

    def test_a_quoted_link_covers_its_cell(self):
        report = check(self.book(), {"c": 3}, [Link("'Bob''s'!A1", "c")])
        assert_matches(self, report.unmapped, [])
        self.assertTrue(report.ok)


class CoverageTest(unittest.TestCase):
    def test_formula_cells_with_a_value_and_no_link_are_listed(self):
        report = check(workbook(), output(), ITEM_LINKS)
        assert_matches(self, report.unmapped, ["Model!D10", "Model!E10"])

    def test_formulas_that_evaluate_blank_are_not_listed(self):
        report = check(workbook(), output(), ITEM_LINKS + TOTAL_LINKS)
        assert_matches(self, report.unmapped, [])

    def test_only_sheets_the_links_touch_are_covered_by_default(self):
        wb = workbook()
        wb.sheets["Inputs"].cells["B2"] = cell(0.02, "B1/3")
        assert_matches(self, check(wb, output(), ITEM_LINKS + TOTAL_LINKS).unmapped, [])
        assert_matches(
            self,
            check(wb, output(), ITEM_LINKS + TOTAL_LINKS, cover=["Model", "Inputs"]).unmapped,
            ["Inputs!B2"],
        )

    def test_unmapped_formulas_fail_the_report(self):
        self.assertFalse(check(workbook(), output(), ITEM_LINKS).ok)


class ReportTest(unittest.TestCase):
    def test_status_of_an_unlinked_cell_raises_key_error(self):
        # Regression: next() on an empty generator leaked StopIteration.
        report = check(workbook(), output(), ITEM_LINKS)
        with self.assertRaises(KeyError):
            report.status("Model!Z99")

    def test_lists_problems_then_a_summary(self):
        out = output()
        out["items"][1]["cost"] = 839.99
        text = check(workbook(), out, ITEM_LINKS + [Link("Model!D4", "items[2].cost")]).to_text()
        self.assertIn("mismatch\tModel!D3\titems[1].cost\tworkbook 840\toutput 839.99", text)
        self.assertIn("missing\tModel!D4\titems[2].cost", text)
        self.assertIn("unmapped\tModel!D10", text)
        self.assertTrue(text.rstrip().endswith("9 checked: 7 match, 1 mismatch, 1 missing; 2 formula cells unmapped; 0 formula cells without a cached value"))

    def test_matches_are_not_listed(self):
        text = check(workbook(), output(), ITEM_LINKS + TOTAL_LINKS).to_text()
        self.assertNotIn("Model!D3", text)


class EvidenceTest(unittest.TestCase):
    """A pass needs a comparison, and a formula with no cached value is not a blank."""

    def book(self, value):
        return Workbook(sheets={
            "Sheet1": Sheet("Sheet1", "visible", {"A1": cell(1), "B2": cell(value, "A1*2")}),
        }, defined_names={}, vba_modules={})

    def test_empty_links_is_invalid(self):
        with self.assertRaisesRegex(ValueError, "no links: nothing to compare"):
            check(workbook(), {}, [])
        with tempfile.TemporaryDirectory() as d:
            paths = {}
            for name, text in (("out.json", "{}"), ("links.csv", "cell,path\n")):
                paths[name] = os.path.join(d, name)
                with open(paths[name], "w") as f:
                    f.write(text)
            with captured_output() as (_, err):
                code = main([books.save(d), paths["out.json"], paths["links.csv"]])
            self.assertEqual(code, 2)
            self.assertIn("no links", err.getvalue())

    def test_unlinked_formula_without_cache_is_uncovered(self):
        report = check(self.book(None), {"a": 1}, [Link("Sheet1!A1", "a")])
        self.assertFalse(report.ok)
        assert_matches(self, report.uncached, ["Sheet1!B2"])
        self.assertIn("\nuncached\tSheet1!B2\n", "\n" + report.to_text())

    def test_formula_cached_empty_string_still_exempt(self):
        report = check(self.book(""), {"a": 1}, [Link("Sheet1!A1", "a")])
        assert_matches(self, report.unmapped, [])
        assert_matches(self, report.uncached, [])
        self.assertTrue(report.ok)

    def test_linked_formula_without_cache_not_a_match(self):
        report = check(self.book(None), {"b": ""}, [Link("Sheet1!B2", "b")], cover=[])
        assert_matches(self, report.status("Sheet1!B2"), "uncached")
        self.assertFalse(report.ok)
        self.assertEqual(report.counts()["uncached"], 1)

    @unittest.expectedFailure
    def test_one_shot_cover_iterator_still_scans(self):
        """Open, the same as at the base: `cover` is iterated more than once, so a
        one-shot iterator is spent by the sheet check and nothing is scanned. Only an
        in-process caller can pass one (the CLI passes a list); audit d844713 removed
        the defensive copy that closed it."""
        report = check(self.book(None), {"a": 1}, [Link("Sheet1!A1", "a")], cover=iter(["Sheet1"]))
        self.assertFalse(report.ok)
        assert_matches(self, report.uncached, ["Sheet1!B2"])

    def test_two_links_to_one_uncached_cell_list_it_once(self):
        links = [Link("Sheet1!B2", "x"), Link("Sheet1!B2", "y")]
        for cover, listed in ((["Sheet1"], ["Sheet1!B2"]), ([], [])):
            with self.subTest(cover=cover):
                report = check(self.book(None), {"x": 2, "y": 2}, links, cover=cover)
                assert_matches(self, [r.status for r in report.results], ["uncached", "uncached"])
                assert_matches(self, report.uncached, listed)
                self.assertFalse(report.ok)
                text = report.to_text()
                self.assertEqual(text.count("uncached\tSheet1!B2\n"), 1)
                self.assertIn("1 formula cells without a cached value", text)

    def test_uncached_result_keeps_the_output_value(self):
        result = check(self.book(None), {"x": 42}, [Link("Sheet1!B2", "x")]).results[0]
        assert_matches(self, result.status, "uncached")
        assert_matches(self, result.actual, 42)

    def test_uncached_wins_over_a_missing_path(self):
        report = check(self.book(None), {}, [Link("Sheet1!B2", "x")], cover=[])
        assert_matches(self, report.status("Sheet1!B2"), "uncached")
        assert_matches(self, report.results[0].actual, None)
        self.assertEqual(report.counts()["uncached"], 1)
        self.assertIn("uncached\tSheet1!B2\n", report.to_text())

    def test_a_sheet_named_twice_in_cover_is_scanned_twice_as_at_the_base(self):
        # Audit d844713: cover is used as given, as at the base; the branch had deduped it.
        report = check(self.book(None), {"a": 1}, [Link("Sheet1!A1", "a")], cover=["Sheet1", "Sheet1"])
        assert_matches(self, report.uncached, ["Sheet1!B2", "Sheet1!B2"])
        self.assertFalse(report.ok)
        wb = self.book(7)
        report = check(wb, {"a": 1}, [Link("Sheet1!A1", "a")], cover=["Sheet1", "Sheet1"])
        assert_matches(self, report.unmapped, ["Sheet1!B2", "Sheet1!B2"])


class ReaderCacheTest(unittest.TestCase):
    """Through a real workbook file: `<v/>` on a string formula is a cached empty
    string, an absent `<v>` is no cache."""

    def check(self, xml):
        book = read_workbook(books.make_xlsx(**{"xl/worksheets/sheet1.xml": xml}))
        return check(book, {"a": 600, "b": 150}, [Link("Inputs!B2", "a"), Link("Inputs!B3", "b")])

    def test_present_but_empty_cached_value_is_not_uncached(self):
        xml = books.SHEET1.replace("A2=0", "A2=10000").replace("<v>x</v>", "<v/>")
        report = self.check(xml)
        self.assertTrue(report.ok, report.to_text())
        assert_matches(self, report.uncached, [])

    def test_absent_value_element_is_uncached(self):
        xml = books.SHEET1.replace("<v>x</v>", "")
        report = self.check(xml)
        self.assertFalse(report.ok)
        assert_matches(self, report.uncached, ["Inputs!C2"])

    def test_empty_formula_element_without_cache_is_uncached(self):
        # A data-table cell: <f/> with no text and no cached value.
        xml = books.SHEET1.replace("""<c r="G1" s="3"/>""", """<c r="G1"><f t="dataTable" ref="G1"/></c>""")
        book = read_workbook(books.make_xlsx(**{"xl/worksheets/sheet1.xml": xml}))
        report = check(book, {"g": 1}, [Link("Inputs!G1", "g")], cover=[])
        assert_matches(self, report.status("Inputs!G1"), "uncached")
        self.assertFalse(report.ok)
        report = check(book, {"a": 600}, [Link("Inputs!B2", "a")])
        self.assertNotIn("Inputs!G1", report.uncached)  # unlinked: not listed, as at the base

    def test_unlinked_uncached_data_table_cell_on_a_covered_sheet_passes_as_at_the_base(self):
        # Audit d844713 fix round 1: the base reader dropped this cell, so the book passed.
        xml = books.sheet((1, ['<c r="A1"><v>600</v></c>',
                               '<c r="B1"><f t="dataTable" ref="B1"/></c>']))
        book = read_workbook(books.make_xlsx(**{"xl/worksheets/sheet1.xml": xml}))
        report = check(book, {"a": 600}, [Link("Inputs!A1", "a")])
        assert_matches(self, report.uncached, [])
        assert_matches(self, report.unmapped, [])
        self.assertTrue(report.ok, report.to_text())

    @unittest.expectedFailure
    def test_unlinked_uncached_data_table_master_is_reported_as_uncached(self):
        """Third pass at a01e308, Task 3 F1, FIX_REGRESSION (held at d844713). Wanted: a data-table master
        cell (<f t="dataTable" ref="B2:B3"/>) with no cached value, on a covered sheet and not linked, is
        listed as uncached and the book does not pass. Now: the cell is read as an empty formula that parity
        skips, so the report is ok with nothing uncached. This is the opposite of the ruling pinned just above
        for a one-cell table."""
        xml = books.sheet(
            (1, ['<c r="B1"><f>D1*2</f><v>6</v></c>', '<c r="D1"><v>3</v></c>']),
            (2, ['<c r="A2"><v>5</v></c>', '<c r="B2"><f t="dataTable" ref="B2:B3" r1="D1"/></c>']),
            (3, ['<c r="A3"><v>7</v></c>', '<c r="B3"><v>14</v></c>']),
        )
        book = read_workbook(books.make_xlsx(**{"xl/worksheets/sheet1.xml": xml}))
        report = check(book, {"total": 6}, [Link("Inputs!B1", "total")])
        self.assertFalse(report.ok)
        assert_matches(self, report.uncached, ["Inputs!B2"])
        self.assertIn("uncached\tInputs!B2\n", report.to_text())

    def test_cached_data_table_cell_is_a_plain_value_as_at_the_base(self):
        # Audit d844713: an empty <f/> with a cached value reads as a value, so an
        # unlinked data-table cell on a covered sheet is not unmapped.
        xml = books.sheet((1, ['<c r="A1"><v>600</v></c>',
                               '<c r="B1"><f t="dataTable" ref="B1"/><v>5</v></c>']))
        book = read_workbook(books.make_xlsx(**{"xl/worksheets/sheet1.xml": xml}))
        assert_matches(self, book.formula("Inputs", "B1"), None)
        report = check(book, {"a": 600}, [Link("Inputs!A1", "a")])
        assert_matches(self, report.unmapped, [])
        assert_matches(self, report.uncached, [])
        self.assertTrue(report.ok, report.to_text())

    def test_empty_v_on_a_non_formula_string_cell_is_still_omitted(self):
        xml = books.SHEET1.replace("""<c r="G1" s="3"/>""", """<c r="G1" t="str"><v/></c>""")
        book = read_workbook(books.make_xlsx(**{"xl/worksheets/sheet1.xml": xml}))
        self.assertNotIn("G1", book.to_dict()["sheets"]["Inputs"]["cells"])


if __name__ == "__main__":
    unittest.main()
