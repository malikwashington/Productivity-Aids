import sys
import types
import unittest
from unittest import mock

from llmkit import sheets


class FakeSpreadsheet:
    def __init__(self, meta):
        self.meta = meta
        self.batches = []

    def fetch_sheet_metadata(self):
        return self.meta

    def batch_update(self, body):
        self.batches.append(body)


class FakeWorksheet:
    def __init__(self, id=7, fail=False):
        self.id = id
        self.fail = fail
        self.updates = []
        self.formats = []

    def update(self, range_name, values):
        self.updates.append((range_name, values))

    def format(self, rng, fmt):
        if self.fail:
            raise RuntimeError("quota")
        self.formats.append((rng, fmt))


class AddressingTest(unittest.TestCase):
    def test_col_letter(self):
        for idx, want in [(0, "A"), (25, "Z"), (26, "AA"), (51, "AZ"), (52, "BA"),
                          (701, "ZZ"), (702, "AAA")]:
            self.assertEqual(sheets.col_letter(idx), want)
        with self.assertRaises(ValueError):
            sheets.col_letter(-1)

    def test_a1_past_column_z(self):
        self.assertEqual(sheets.a1(2, 4), "C4")
        self.assertEqual(sheets.a1(26, 1), "AA1")


class BuilderTest(unittest.TestCase):
    def test_grid_ranges(self):
        grid = {"sheetId": 3, "startRowIndex": 0, "endRowIndex": 10,
                "startColumnIndex": 1, "endColumnIndex": 2}
        self.assertEqual(sheets.checkbox_validation_request(3, 0, 10, 1, 2),
                         {"setDataValidation": {"range": grid, "rule": {
                             "condition": {"type": "BOOLEAN"}, "showCustomUi": True}}})
        self.assertEqual(sheets.basic_filter_request(3, 0, 10, 1, 2),
                         {"setBasicFilter": {"filter": {"range": grid}}})
        props = {"firstBandColor": {"red": 1}}
        self.assertEqual(sheets.banding_request(3, 0, 10, 1, 2, props),
                         {"addBanding": {"bandedRange": {"range": grid,
                                                         "rowProperties": props}}})

    def test_column_widths(self):
        reqs = sheets.column_width_requests(3, {0: 120, 4: 60})
        self.assertEqual(len(reqs), 2)
        body = reqs[1]["updateDimensionProperties"]
        self.assertEqual(body["range"], {"sheetId": 3, "dimension": "COLUMNS",
                                         "startIndex": 4, "endIndex": 5})
        self.assertEqual(body["properties"], {"pixelSize": 60})
        self.assertEqual(body["fields"], "pixelSize")

    def test_clear_canvas_and_autosize(self):
        req = sheets.clear_canvas_request(3)["repeatCell"]
        self.assertEqual(req["range"], {"sheetId": 3})
        fmt = req["cell"]["userEnteredFormat"]
        self.assertEqual(set(fmt), {"backgroundColor", "wrapStrategy", "borders"})
        self.assertEqual(req["fields"].split(","),
                         ["userEnteredFormat." + k for k in
                          ("backgroundColor", "wrapStrategy", "borders")])
        self.assertEqual(sheets.autosize_rows_request(3, 50),
                         {"autoResizeDimensions": {"dimensions": {
                             "sheetId": 3, "dimension": "ROWS",
                             "startIndex": 0, "endIndex": 50}}})


class GspreadHelperTest(unittest.TestCase):
    META = {"sheets": [
        {"properties": {"sheetId": 1}, "bandedRanges": [{"bandedRangeId": 99}],
         "conditionalFormats": [{}]},
        {"properties": {"sheetId": 7}, "bandedRanges": [{"bandedRangeId": 5}, {"bandedRangeId": 6}],
         "conditionalFormats": [{}, {}, {}]},
    ]}

    def test_cleanup_requests_target_only_this_worksheet(self):
        sh, ws = FakeSpreadsheet(self.META), FakeWorksheet(7)
        self.assertEqual(sheets.delete_banding_requests(sh, ws),
                         [{"deleteBanding": {"bandedRangeId": 5}},
                          {"deleteBanding": {"bandedRangeId": 6}}])
        self.assertEqual([r["deleteConditionalFormatRule"]["index"]
                          for r in sheets.clear_conditional_format_requests(sh, ws)],
                         [2, 1, 0])
        self.assertEqual(sheets.delete_banding_requests(sh, FakeWorksheet(404)), [])

    def test_apply_requests_skips_empty(self):
        sh = FakeSpreadsheet({})
        sheets.apply_requests(sh, [])
        sheets.apply_requests(sh, [{"x": 1}])
        self.assertEqual(sh.batches, [{"requests": [{"x": 1}]}])

    def test_write_columns_side_by_side(self):
        ws = FakeWorksheet()
        sheets.write_columns(ws, {0: (["a"], [[1], [2]]), 27: (("b",), [(3,)])})
        self.assertEqual(ws.updates, [("A1", [["a"], [1], [2]]), ("AB1", [["b"], [3]])])

    def test_bold_headers_is_best_effort(self):
        ws = FakeWorksheet()
        self.assertTrue(sheets.bold_headers(ws, [("A1", "C1")]))
        self.assertEqual(ws.formats[0][0], "A1:C1")
        self.assertFalse(sheets.bold_headers(FakeWorksheet(fail=True), [("A1", "C1")]))

    def test_get_or_create_and_client_import_gspread_lazily(self):
        class NotFound(Exception):
            pass
        fake = types.SimpleNamespace(WorksheetNotFound=NotFound,
                                     service_account=mock.Mock(return_value="gc"))
        existing, created = mock.Mock(), mock.Mock()
        sh = mock.Mock()
        sh.worksheet.side_effect = [existing, NotFound()]
        sh.add_worksheet.return_value = created
        gc = mock.Mock()
        gc.open_by_key.return_value = sh
        with mock.patch.dict(sys.modules, {"gspread": fake}):
            self.assertEqual(sheets.client("creds.json"), "gc")
            fake.service_account.assert_called_once_with(filename="creds.json")
            self.assertIs(sheets.get_or_create_worksheet(gc, "key", "Tab")[1], existing)
            existing.clear.assert_called_once_with()
            self.assertIs(sheets.get_or_create_worksheet(gc, "key", "New", 10, 5)[1], created)
            sh.add_worksheet.assert_called_once_with(title="New", rows=10, cols=5)


if __name__ == "__main__":
    unittest.main()
