"""Gaps found while verifying the parity work, each with a test.

An expected failure states what a user would want where the reader or parity check
falls short today; when someone fixes the gap the test turns into an unexpected
success and has to be promoted to an ordinary test. The other tests pin behaviour
that was chosen on purpose, so a later change cannot move it unnoticed."""
from __future__ import annotations

import json
import unittest

from devtools.testkit import assert_matches
from xlkit import parity, workbook
from xlkit.parity import Link, check
from xlkit.tests import books
from xlkit.tests.books import sheet
from xlkit.tests.test_cli import TempDirTest, run
from xlkit.workbook import Sheet, Workbook, read_workbook


def book(xml, **parts):
    return read_workbook(books.make_xlsx(**{"xl/worksheets/sheet1.xml": xml}, **parts))


def formula_cell(value, formula="1+1"):
    return {"value": value, "formula": formula, "type": "number"}


def rate_book():
    """Inputs!B1 is a formula with no cached value."""
    return book(books.SHEET1.replace("<v>0.06</v>", "<f>6/100</f>"))


class ReferenceFormInLinkTest(unittest.TestCase):
    """ad452ce F1: the reader keys cells by the upper-case address, but a link is looked
    up as written. A link written the way Excel writes a defined name (Inputs!$B$1) or
    in lower case finds no cell, so an uncached formula there reads as blank and
    "matches" an empty output. Open: nothing normalises the reference at this commit."""

    def check(self, cell):
        return check(rate_book(), {"rate": ""}, [Link(cell, "rate")], cover=[])

    @unittest.expectedFailure
    def test_absolute_link_to_an_uncached_formula_is_uncached(self):
        report = self.check("Inputs!$B$1")
        assert_matches(self, report.status("Inputs!$B$1"), "uncached")
        self.assertFalse(report.ok)

    @unittest.expectedFailure
    def test_lower_case_link_to_an_uncached_formula_is_uncached(self):
        report = self.check("Inputs!b1")
        assert_matches(self, report.status("Inputs!b1"), "uncached")
        self.assertFalse(report.ok)

    @unittest.expectedFailure
    def test_defined_name_target_of_an_uncached_formula_is_uncached(self):
        wb = rate_book()
        ref = wb.defined_names["Rate"]
        report = check(wb, {"rate": ""}, [Link(ref, "rate")], cover=[])
        assert_matches(self, report.status(ref), "uncached")
        self.assertFalse(report.ok)

    @unittest.expectedFailure
    def test_absolute_link_to_a_cached_cell_compares_its_value(self):
        # Inputs!B2 caches 600; the link must reach it through "$B$2", not read blank.
        report = check(read_workbook(books.make_xlsx()), {"x": 600}, [Link("Inputs!$B$2", "x")], cover=[])
        assert_matches(self, report.results[0].expected, 600)
        assert_matches(self, report.status("Inputs!$B$2"), "match")

    @unittest.expectedFailure
    def test_absolute_link_covers_its_cell(self):
        # Linked through "$B$2", the cell is linked: it must not also be listed unmapped.
        out = {"b2": 600, "b3": 150, "c2": "x"}
        links = [Link("Inputs!$B$2", "b2"), Link("Inputs!B3", "b3"), Link("Inputs!C2", "c2")]
        report = check(read_workbook(books.make_xlsx()), out, links)
        assert_matches(self, report.unmapped, [])
        self.assertTrue(report.ok, report.to_text())


class CellsWithoutAddressTest(unittest.TestCase):
    """ad452ce F2: a `<c>` with no r attribute is stored under the key None, so the
    next such cell overwrites it. Excel writes r, other writers may not. Open: the
    reader does not place cells by their position in the row."""

    def xml(self):
        return sheet((1, ['<c r="A1"><v>1</v></c>', "<c><f>A1+1</f></c>", "<c><v>3</v></c>"]))

    @unittest.expectedFailure
    def test_uncached_formula_without_r_is_reported_at_its_position(self):
        report = check(book(self.xml()), {"a": 1}, [Link("Inputs!A1", "a")])
        assert_matches(self, report.uncached, ["Inputs!B1"])
        self.assertFalse(report.ok)

    @unittest.expectedFailure
    def test_cells_without_r_are_not_stored_under_none(self):
        cells = book(self.xml()).sheets["Inputs"].cells
        assert_matches(self, list(cells), ["A1", "B1", "C1"])

    @unittest.expectedFailure
    def test_rows_without_r_are_numbered_in_order(self):
        xml = sheet((None, ['<c><v>1</v></c>']), (None, ["<c><f>A1+1</f></c>"]))
        report = check(book(xml), {"a": 1}, [Link("Inputs!A1", "a")])
        assert_matches(self, report.uncached, ["Inputs!A2"])


class WorkbookLookupFormTest(unittest.TestCase):
    """The lookups take the reference as the reader keys it. A "$B$1" or "b3" gets
    None, the same answer as an empty cell, instead of the cell it names. Open at
    this commit: Workbook.value and formula do not resolve other spellings."""

    def setUp(self):
        self.wb = read_workbook(books.make_xlsx())

    @unittest.expectedFailure
    def test_value_resolves_a_dollar_marked_reference(self):
        assert_matches(self, self.wb.value("Inputs", "$B$3"), 150)

    @unittest.expectedFailure
    def test_value_resolves_a_lower_case_reference(self):
        assert_matches(self, self.wb.value("Inputs", "b3"), 150)

    @unittest.expectedFailure
    def test_formula_resolves_a_dollar_marked_reference(self):
        assert_matches(self, self.wb.formula("Inputs", "$B$3"), "A3*$B$1")

    @unittest.expectedFailure
    def test_formula_resolves_a_lower_case_reference(self):
        assert_matches(self, self.wb.formula("Inputs", "b3"), "A3*$B$1")


class SelfInconsistentSheetTest(unittest.TestCase):
    """ad452ce re-review (round 4): a sheet that contradicts itself is read without
    complaint and one of the cells wins silently, which can erase a formula. A user
    wants a ValueError naming the address. Open: the reader never compares addresses."""

    def read(self, *rows):
        return book(sheet(*rows))

    @unittest.expectedFailure
    def test_two_cells_at_one_address_are_an_error(self):
        with self.assertRaisesRegex(ValueError, "B1"):
            self.read((1, ['<c r="B1"><f>A1+1</f></c>', '<c r="B1"><v>3</v></c>']))

    @unittest.expectedFailure
    def test_a_repeated_row_with_the_same_address_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "B1"):
            self.read((1, ['<c r="B1"><f>A1+1</f></c>']), (1, ['<c r="B1"><v>3</v></c>']))

    @unittest.expectedFailure
    def test_a_cell_in_the_wrong_row_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "B2"):
            self.read((1, ['<c r="A1"><v>1</v></c>', '<c r="B2"><v>2</v></c>']))


class MarkupCompatibilityTest(unittest.TestCase):
    """6a4c90a F1 (code not on this branch): cells inside mc:AlternateContent in a row
    are cells. Excel and other writers wrap extension cells that way; a reader that
    only looks at the row's direct children drops them and parity passes falsely."""

    CELLS = '<c r="B1"><f>A1+1</f></c><c r="C1"><f>A1+2</f><v>3</v></c>'
    BLOCK = (
        '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
        f"<mc:Choice Requires=\"x14\">{CELLS}</mc:Choice><mc:Fallback>{CELLS}</mc:Fallback>"
        "</mc:AlternateContent>"
    )

    def wb(self):
        return book(sheet((1, ['<c r="A1"><v>1</v></c>', self.BLOCK])))

    def test_every_cell_in_the_block_is_read(self):
        cells = self.wb().sheets["Inputs"].cells
        assert_matches(self, list(cells), ["A1", "B1", "C1"])
        assert_matches(self, cells["B1"]["value"], None)
        assert_matches(self, cells["C1"]["value"], 3)

    def test_parity_fails_on_the_uncached_and_unmapped_formulas_inside_it(self):
        report = check(self.wb(), {"a": 1}, [Link("Inputs!A1", "a")])
        self.assertFalse(report.ok)
        assert_matches(self, report.uncached, ["Inputs!B1"])
        assert_matches(self, report.unmapped, ["Inputs!C1"])


class DirectWorkbookKeysTest(unittest.TestCase):
    """6a4c90a F2 (code not on this branch): a Workbook built by hand with the public
    Sheet constructor is compared by the keys it was given. A link that names a
    lower-case key finds that key, so a cached mismatch is a mismatch and an uncached
    formula is uncached, never a silent "match"."""

    def test_lower_case_keys_are_compared_as_given(self):
        cells = {"b2": formula_cell(None), "c2": formula_cell(2)}
        wb = Workbook({"S": Sheet("S", "visible", cells)}, {}, {})
        report = check(wb, {"x": ""}, [Link("S!b2", "x"), Link("S!c2", "x")], cover=[])
        assert_matches(self, [r.status for r in report.results], ["uncached", "mismatch"])
        self.assertFalse(report.ok)


class StatusSpellingTest(unittest.TestCase):
    """6a4c90a F3 (code not on this branch): two links to one cell may quote the sheet
    differently ('Model'!D2 and Model!D2). Report.status(cell) answers for the link
    written exactly as queried, not for the first link to the same cell."""

    def test_status_follows_the_spelling_queried(self):
        from xlkit.tests.test_parity import workbook as model

        links = [Link("'Model'!D2", "a"), Link("Model!D2", "b")]
        report = check(model(), {"a": 600, "b": 0}, links, cover=[])
        assert_matches(self, report.status("'Model'!D2"), "match")
        assert_matches(self, report.status("Model!D2"), "mismatch")


class RulingsTest(unittest.TestCase):
    """Behaviour chosen by ruling, pinned."""

    def book(self, value):
        return Workbook({"Sheet1": Sheet("Sheet1", "visible", {
            "A1": {"value": 1, "formula": None, "type": "number"}, "B2": formula_cell(value, "A1*2"),
        })}, {}, {})

    def test_summary_counts_linked_uncached_cells_outside_cover(self):
        """ad452ce F3, parked by ruling: Report.uncached lists the covered sheets' cells
        only, while the text summary counts every distinct uncached cell, linked ones
        outside cover included, because two adversary passes wanted opposite readings
        and a linked uncached cell must stay visible in the text."""
        report = check(self.book(None), {"x": ""}, [Link("Sheet1!B2", "x")], cover=[])
        assert_matches(self, report.uncached, [])
        text = report.to_text()
        self.assertIn("uncached\tSheet1!B2\n", text)
        self.assertTrue(text.rstrip().endswith("; 1 formula cells without a cached value"), text)

    def test_covered_cells_are_listed_in_both(self):
        """The same ruling from the other side: with the sheet covered the list and the
        summary agree."""
        report = check(self.book(None), {"a": 1}, [Link("Sheet1!A1", "a")])
        assert_matches(self, report.uncached, ["Sheet1!B2"])
        self.assertTrue(report.to_text().rstrip().endswith("; 1 formula cells without a cached value"))

    def test_uncached_wins_over_missing_for_a_linked_formula(self):
        """79d27c1 F2, ruling: a linked formula cell with no cache is "uncached" by the
        brief's definition even when the output path is absent, so the missing path
        cannot hide that the workbook was never calculated. The output value is None."""
        xml = books.SHEET1.replace("<v>600</v>", "")
        wb = book(xml)
        report = check(wb, {}, [Link("Inputs!B2", "x")], cover=[])
        assert_matches(self, report.status("Inputs!B2"), "uncached")
        assert_matches(self, report.results[0].actual, None)
        assert_matches(self, report.counts()["uncached"], 1)
        self.assertEqual(report.counts()["missing"], 0)
        self.assertFalse(report.ok)


class MinorsTest(TempDirTest):
    def test_cell_linked_twice_and_uncached_is_listed_once(self):
        # Through a file; the unit version is EvidenceTest.test_two_links_to_one_uncached_cell_list_it_once.
        wb = rate_book()
        links = [Link("Inputs!B1", "x"), Link("Inputs!B1", "y")]
        report = check(wb, {"x": 1, "y": 1}, links, cover=["Inputs"])
        assert_matches(self, report.uncached, ["Inputs!B1"])
        self.assertEqual(report.to_text().count("uncached\tInputs!B1\n"), 1)

    def test_cli_exits_1_with_an_uncached_line_on_stdout(self):
        path = books.save(self.dir, **{"xl/worksheets/sheet1.xml": books.SHEET1.replace("<v>600</v>", "")})
        out = self.write("out.json", json.dumps({"rows": [{"amount": 10000, "scaled": 600}]}))
        links = self.write("links.csv", "cell,path\nInputs!A2,rows[0].amount\nInputs!B2,rows[0].scaled\n")
        code, stdout, stderr = run(parity.main, path, out, links, "--cover", "")
        self.assertEqual(code, 1)
        self.assertIn("uncached\tInputs!B2\n", stdout)
        self.assertEqual(stderr, "")

    @unittest.expectedFailure
    def test_shared_formula_follower_without_a_master_is_a_clean_error(self):
        """Review of ad452ce, deferred: a shared-formula follower whose master has not
        been read (it is absent or comes later) raises a bare KeyError from the reader.
        A user wants a ValueError that names the cell, which the CLIs turn into exit 2."""
        xml = sheet((1, ['<c r="B1"><f t="shared" si="0"/><v>2</v></c>']))
        with self.assertRaisesRegex(ValueError, "B1"):
            book(xml)

    def test_data_table_cell_is_not_dumped_as_a_bare_equals_sign(self):
        """Review of ad452ce: the workbook dump printed "=" for a data-table cell (an
        empty <f/>), which reads as a formula with no body. Closed by audit d844713 for
        a cached cell, which reads as a plain value again, as at the base."""
        xml = books.SHEET1.replace("""<c r="G1" s="3"/>""", """<c r="G1"><f t="dataTable" ref="G1"/><v>5</v></c>""")
        path = books.save(self.dir, **{"xl/worksheets/sheet1.xml": xml})
        _, out, _ = run(workbook.main, path)
        line = next(l for l in out.splitlines() if l.startswith("Inputs!G1\t"))
        self.assertNotEqual(line.split("\t")[1], "=")

    @unittest.expectedFailure
    def test_uncached_data_table_cell_is_not_dumped_as_a_bare_equals_sign(self):
        """Review of audit d844713, deferred: an uncached data-table cell (an empty <f/>
        with no <v>) is kept as a formula cell so parity can report it when linked, and
        the workbook dump prints it as "=". The base dropped the cell. A user wants the
        formula column to say something other than a lone "="."""
        xml = books.SHEET1.replace("""<c r="G1" s="3"/>""", """<c r="G1"><f t="dataTable" ref="G1"/></c>""")
        path = books.save(self.dir, **{"xl/worksheets/sheet1.xml": xml})
        _, out, _ = run(workbook.main, path)
        lines = [l for l in out.splitlines() if l.startswith("Inputs!G1\t")]
        self.assertFalse(lines and lines[0].split("\t")[1] == "=")


class BrokenPackageTest(TempDirTest):
    """Review of round 5 / ad452ce, deferred: a damaged workbook.xml, relationships file
    or sharedStrings raises KeyError, ParseError or IndexError out of the reader. A
    user wants a ValueError that names the part, which both CLIs turn into a clean
    message and exit 2, as they already do for a file that is not a zip. Open: only the
    sheet parts and defined names are validated."""

    def assert_clean(self, **parts):
        with self.assertRaises(ValueError):
            read_workbook(books.make_xlsx(**parts))
        path = books.save(self.dir, **parts)
        code, _, err = run(workbook.main, path)
        self.assertEqual(code, 2)
        self.assertTrue(err)

    @unittest.expectedFailure
    def test_workbook_part_missing(self):
        self.assert_clean(**{"xl/workbook.xml": None})

    @unittest.expectedFailure
    def test_workbook_xml_not_well_formed(self):
        self.assert_clean(**{"xl/workbook.xml": "<workbook"})

    @unittest.expectedFailure
    def test_relationships_part_missing(self):
        self.assert_clean(**{"xl/_rels/workbook.xml.rels": None})

    @unittest.expectedFailure
    def test_sheet_relationship_id_without_a_target(self):
        self.assert_clean(**{"xl/_rels/workbook.xml.rels": books.RELS.replace('Id="rId2"', 'Id="rId9"')})

    @unittest.expectedFailure
    def test_relationships_not_well_formed(self):
        self.assert_clean(**{"xl/_rels/workbook.xml.rels": "<Relationships"})

    @unittest.expectedFailure
    def test_shared_strings_not_well_formed(self):
        self.assert_clean(**{"xl/sharedStrings.xml": "<sst"})

    @unittest.expectedFailure
    def test_shared_string_index_out_of_range(self):
        self.assert_clean(**{"xl/sharedStrings.xml": f"<sst {books.NS}><si><t>only</t></si></sst>"})


class WorkbookCliExitCodeTest(TempDirTest):
    """The workbook CLI exits 0 for a readable book and 2 for an input it cannot read.
    The first four are ordinary; the last is open: a ValueError from the reader
    (here a localSheetId past the sheet list) escapes as a traceback and exit 1,
    the code the parity CLI reserves for "checked and failed"."""

    def test_readable_book_exits_0(self):
        code, out, err = run(workbook.main, books.save(self.dir))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Inputs!B2", out)

    def test_missing_file_exits_2(self):
        code, _, err = run(workbook.main, f"{self.dir}/none.xlsx")
        self.assertEqual(code, 2)
        self.assertIn("not found", err)

    def test_not_a_workbook_exits_2(self):
        code, _, err = run(workbook.main, self.write("notes.xlsx", "plain text"))
        self.assertEqual(code, 2)
        self.assertIn("not an .xlsx", err)

    def test_unknown_sheet_exits_2(self):
        code, _, err = run(workbook.main, books.save(self.dir), "--sheet", "Nope")
        self.assertEqual(code, 2)
        self.assertIn("no sheet named", err)

    @unittest.expectedFailure
    def test_a_value_error_from_the_reader_exits_2(self):
        bad = books.WORKBOOK.replace('<definedName name="Rate"', '<definedName localSheetId="9" name="Rate"')
        path = books.save(self.dir, **{"xl/workbook.xml": bad})
        code, _, err = run(workbook.main, path)
        self.assertEqual(code, 2)
        self.assertTrue(err)


if __name__ == "__main__":
    unittest.main()
