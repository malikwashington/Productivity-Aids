from __future__ import annotations

import json
import os
import tempfile
import unittest

from devtools.testkit import assert_matches
from xlkit.cells import shift_formula
from xlkit.tests.books import EXPECTED, NS, RNS, make_xlsx
from xlkit.workbook import read_workbook


class ReadWorkbookTest(unittest.TestCase):
    def setUp(self):
        self.wb = read_workbook(make_xlsx())

    def test_whole_workbook(self):
        assert_matches(self, self.wb.to_dict(), EXPECTED)

    def test_sheet_order_follows_the_workbook_not_the_alphabet(self):
        self.assertEqual(list(self.wb.to_dict()["sheets"]), ["Inputs", "Hidden"])

    def test_dict_survives_json(self):
        assert_matches(self, json.loads(json.dumps(self.wb.to_dict())), EXPECTED)

    def test_lookups(self):
        assert_matches(self, self.wb.value("Inputs", "B3"), 150)
        assert_matches(self, self.wb.formula("Inputs", "B3"), "A3*$B$1")
        assert_matches(self, self.wb.value("Inputs", "Z99"), None)
        assert_matches(self, self.wb.formula("Inputs", "A2"), None)

    def test_unknown_sheet_raises(self):
        with self.assertRaises(KeyError):
            self.wb.value("Nope", "A1")

    def test_workbook_without_shared_strings(self):
        sheet = f'<worksheet {NS}><sheetData><row r="1"><c r="A1"><v>1</v></c></row></sheetData></worksheet>'
        wb = read_workbook(make_xlsx(**{
            "xl/sharedStrings.xml": None,
            "xl/worksheets/sheet1.xml": sheet,
            "xl/worksheets/sheet2.xml": sheet,
        }))
        assert_matches(self, wb.value("Inputs", "A1"), 1)

    def test_reads_from_a_path(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "book.xlsx")
            with open(path, "wb") as f:
                f.write(make_xlsx().read())
            assert_matches(self, read_workbook(path).to_dict(), EXPECTED)

    def test_iso_date_cells_read_as_text(self):
        # Regression: t="d" (an ISO 8601 date, written by some tools other than Excel)
        # went to the number parser and raised ValueError, so the workbook did not open.
        sheet = (f'<worksheet {NS}><sheetData><row r="1">'
                 f'<c r="A1" t="d"><v>2024-03-31T00:00:00</v></c></row></sheetData></worksheet>')
        wb = read_workbook(make_xlsx(**{"xl/worksheets/sheet1.xml": sheet}))
        assert_matches(self, wb.sheets["Inputs"].cells["A1"],
                       {"value": "2024-03-31T00:00:00", "formula": None, "type": "date"})


class DefinedNamesTest(unittest.TestCase):
    """Regression: names were a dict keyed by name alone, so a sheet-scoped name
    replaced a workbook-scoped name of the same spelling (and two sheets' print areas
    replaced each other)."""

    WORKBOOK = f"""<workbook {NS} {RNS}>
<sheets>
  <sheet name="Inputs" sheetId="1" r:id="rId1"/>
  <sheet name="Hidden" sheetId="2" state="hidden" r:id="rId2"/>
</sheets>
<definedNames>
  <definedName name="_xlnm.Print_Area" localSheetId="0">Inputs!$A$1:$F$3</definedName>
  <definedName name="_xlnm.Print_Area" localSheetId="1">Hidden!$A$1</definedName>
  <definedName name="Rate">Inputs!$B$1</definedName>
  <definedName name="Rate" localSheetId="1">Hidden!$A$1</definedName>
</definedNames>
</workbook>"""

    def test_sheet_scoped_names_are_kept_under_the_sheet_name(self):
        wb = read_workbook(make_xlsx(**{"xl/workbook.xml": self.WORKBOOK}))
        assert_matches(self, wb.defined_names, {
            "Inputs!_xlnm.Print_Area": "Inputs!$A$1:$F$3",
            "Hidden!_xlnm.Print_Area": "Hidden!$A$1",
            "Rate": "Inputs!$B$1",
            "Hidden!Rate": "Hidden!$A$1",
        })

    def test_sheet_index_out_of_range_raises(self):
        bad = self.WORKBOOK.replace('localSheetId="1">Hidden!$A$1</definedName>\n  <definedName name="Rate">',
                                    'localSheetId="7">Hidden!$A$1</definedName>\n  <definedName name="Rate">')
        with self.assertRaisesRegex(ValueError, "localSheetId 7"):
            read_workbook(make_xlsx(**{"xl/workbook.xml": bad}))


class ShiftFormulaTest(unittest.TestCase):
    def test_relative_parts_move_absolute_parts_stay(self):
        assert_matches(self, shift_formula("A1+$A1+A$1+$A$1", 2, 1), "B3+$A3+B$1+$A$1")

    def test_sheet_qualified_references_move(self):
        assert_matches(self, shift_formula("Inputs!C7*F22", 1, 0), "Inputs!C8*F23")

    def test_quoted_sheet_names_and_string_literals_untouched(self):
        assert_matches(self, shift_formula("'Sheet A1'!B2&\"A1\"", 1, 0), "'Sheet A1'!B3&\"A1\"")

    def test_function_names_that_look_like_references_untouched(self):
        assert_matches(self, shift_formula("LOG10(A1)+ATAN2(B1,C1)", 1, 0), "LOG10(A2)+ATAN2(B2,C2)")

    def test_ranges(self):
        assert_matches(self, shift_formula("SUM(O22:O26)", 0, 1), "SUM(P22:P26)")

    def test_columns_past_z(self):
        assert_matches(self, shift_formula("Z1+AZ1", 0, 1), "AA1+BA1")

    def test_structured_reference_column_names_untouched(self):
        # Regression: a table column named like a cell ("Q1", "FY2024") was moved as
        # if it were a reference.
        assert_matches(self, shift_formula("Sales[[#This Row],[Q1]]*A1+SUM(Sales[FY2024])", 1, 0),
                       "Sales[[#This Row],[Q1]]*A2+SUM(Sales[FY2024])")

    def test_external_workbook_index_untouched(self):
        assert_matches(self, shift_formula("[1]Inputs!A1", 1, 0), "[1]Inputs!A2")


if __name__ == "__main__":
    unittest.main()
