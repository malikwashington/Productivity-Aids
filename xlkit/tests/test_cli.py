from __future__ import annotations

import json
import os
import tempfile
import unittest

from devtools.testkit import captured_output
from xlkit import parity, workbook
from xlkit.tests import books, cfb

MODULE = 'Attribute VB_Name = "Module1"\nFunction Twice(x)\n    Twice = 2 * x\nEnd Function\n'
SHEET_MODULE = 'Attribute VB_Name = "Sheet1"\nAttribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"\n'

LINKS_CSV = "cell,path\nInputs!A2,rows[0].amount\nInputs!B2,rows[0].scaled\n"


def run(main, *args):
    with captured_output() as (out, err):
        code = main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class TempDirTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name

    def write(self, name, text, encoding="utf-8"):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding=encoding, newline="") as f:
            f.write(text)
        return path


class WorkbookCliTest(TempDirTest):
    def setUp(self):
        super().setUp()
        project = cfb.vba_project({"Sheet1": SHEET_MODULE, "Module1": MODULE})
        self.book = books.save(self.dir, "book.xlsm", **{"xl/vbaProject.bin": project})

    def test_text_listing(self):
        code, out, _ = run(workbook.main, self.book)
        self.assertEqual(code, 0)
        self.assertIn("Inputs!B3\t=A3*$B$1\t150", out)
        self.assertIn("Inputs!A1\t\tValue", out)
        self.assertIn("name Rate\tInputs!$B$1", out)
        self.assertIn('vba Module1\nAttribute VB_Name = "Module1"\nFunction Twice(x)', out)

    def test_modules_with_only_attributes_are_left_out_of_the_listing(self):
        _, out, _ = run(workbook.main, self.book)
        self.assertNotIn('VB_Name = "Sheet1"', out)

    def test_one_sheet(self):
        _, out, _ = run(workbook.main, self.book, "--sheet", "Hidden")
        self.assertNotIn("Inputs!", out)
        self.assertIn("Hidden!A1", out)

    def test_unknown_sheet_exits_2(self):
        # Regression: a misspelt --sheet printed nothing and exited 0.
        code, out, err = run(workbook.main, self.book, "--sheet", "Hiden")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("Hiden", err)

    def test_json(self):
        code, out, _ = run(workbook.main, self.book, "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["sheets"]["Inputs"]["cells"]["B3"]["value"], 150)
        self.assertEqual(data["vba_modules"]["Module1"], MODULE)

    def test_missing_file(self):
        code, _, err = run(workbook.main, "/no/such/book.xlsx")
        self.assertEqual(code, 2)
        self.assertIn("not found", err)

    def test_not_a_workbook_exits_2(self):
        code, _, err = run(workbook.main, self.write("notes.xlsx", "plain text"))
        self.assertEqual(code, 2)
        self.assertIn("notes.xlsx", err)


class ParityCliTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.book = books.save(self.dir)
        self.links = self.write("links.csv", LINKS_CSV)

    def write_output(self, data):
        return self.write("output.json", json.dumps(data))

    def test_read_links(self):
        self.assertEqual([(l.cell, l.path) for l in parity.read_links(self.links)], [
            ("Inputs!A2", "rows[0].amount"), ("Inputs!B2", "rows[0].scaled"),
        ])

    def test_read_links_saved_by_excel_with_a_byte_order_mark(self):
        # Regression: Excel's "CSV UTF-8" starts with a BOM, so the first column was
        # named "﻿cell" and row["cell"] raised KeyError.
        path = self.write("excel.csv", "﻿" + LINKS_CSV.replace("\n", "\r\n"))
        self.assertEqual([(l.cell, l.path) for l in parity.read_links(path)], [
            ("Inputs!A2", "rows[0].amount"), ("Inputs!B2", "rows[0].scaled"),
        ])

    def test_read_links_without_the_columns_raises(self):
        with self.assertRaisesRegex(ValueError, "cell and path"):
            parity.read_links(self.write("bad.csv", "ref,where\nInputs!A2,x\n"))

    def test_passing_run_exits_0(self):
        output = self.write_output({"rows": [{"amount": 10000, "scaled": 600}]})
        code, out, _ = run(parity.main, self.book, output, self.links, "--cover", "")
        self.assertEqual(code, 0)
        self.assertIn("2 checked: 2 match, 0 mismatch, 0 missing", out)

    def test_failing_run_exits_1(self):
        output = self.write_output({"rows": [{"amount": 10001, "scaled": 600}]})
        code, out, _ = run(parity.main, self.book, output, self.links, "--cover", "")
        self.assertEqual(code, 1)
        self.assertIn("mismatch\tInputs!A2", out)

    def test_coverage_defaults_to_linked_sheets(self):
        output = self.write_output({"rows": [{"amount": 10000, "scaled": 600}]})
        code, out, _ = run(parity.main, self.book, output, self.links)
        self.assertEqual(code, 1)
        self.assertIn("unmapped\tInputs!B3", out)
        self.assertIn("unmapped\tInputs!C2", out)

    def test_missing_file_exits_2(self):
        code, _, err = run(parity.main, self.book, "/no/such/output.json", self.links)
        self.assertEqual(code, 2)
        self.assertIn("not found", err)

    def test_bad_inputs_exit_2_not_1(self):
        # Regression: these raised, and an uncaught exception exits 1, the same code as
        # a failed parity check.
        output = self.write_output({"rows": []})
        cases = [
            (self.book, self.write("broken.json", "{"), self.links),
            (self.write("notes.xlsx", "plain text"), output, self.links),
            (self.book, output, self.write("typo.csv", "cell,path\nInptus!A1,x\n")),
        ]
        for args in cases:
            with self.subTest(args=args):
                code, _, err = run(parity.main, *args)
                self.assertEqual(code, 2)
                self.assertTrue(err)


if __name__ == "__main__":
    unittest.main()
