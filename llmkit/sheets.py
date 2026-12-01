"""Google Sheets helpers: `batch_update` request builders and a few gspread calls.

The `*_request(s)` builders are pure: plain values in, dicts out, in the Sheets API
`spreadsheets.batchUpdate` request shape. Collect them in a list and send the list once
with `apply_requests`. Row and column indexes in the builders are 0-based, with the
end index exclusive, as the API expects.

The remaining functions take gspread objects. gspread is imported inside the functions
that need it, so code paths that only build requests (dry runs, tests) do not need it
installed.
"""
from __future__ import annotations

__all__ = ["col_letter", "a1", "client", "get_or_create_worksheet", "write_columns",
           "apply_requests", "bold_headers", "delete_banding_requests",
           "clear_conditional_format_requests", "clear_canvas_request",
           "checkbox_validation_request", "column_width_requests", "banding_request",
           "autosize_rows_request", "basic_filter_request"]


def col_letter(col0: int) -> str:
    """0-based column index to its letters: 0 -> 'A', 25 -> 'Z', 26 -> 'AA'."""
    if col0 < 0:
        raise ValueError(f"column index must be >= 0, got {col0}")
    s, n = "", col0 + 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def a1(col0: int, row1: int) -> str:
    """0-based column and 1-based row to A1 notation: a1(2, 4) -> 'C4'."""
    return f"{col_letter(col0)}{row1}"


def _grid(sheet_id: int, start_row: int, end_row: int, start_col: int, end_col: int) -> dict:
    return {"sheetId": sheet_id, "startRowIndex": start_row, "endRowIndex": end_row,
            "startColumnIndex": start_col, "endColumnIndex": end_col}


def clear_canvas_request(sheet_id: int) -> dict:
    """White fill, no borders and wrapped text over the whole sheet, to reset formatting
    left by an earlier publish before redrawing."""
    none = {"style": "NONE"}
    return {"repeatCell": {
        "range": {"sheetId": sheet_id},
        "cell": {"userEnteredFormat": {
            "backgroundColor": {"red": 1, "green": 1, "blue": 1},
            "wrapStrategy": "WRAP",
            "borders": {"top": none, "bottom": none, "left": none, "right": none}}},
        "fields": "userEnteredFormat.backgroundColor,userEnteredFormat.wrapStrategy,"
                  "userEnteredFormat.borders"}}


def checkbox_validation_request(sheet_id: int, start_row: int, end_row: int,
                                start_col: int, end_col: int) -> dict:
    """A BOOLEAN validation rule, which Sheets renders as checkboxes."""
    return {"setDataValidation": {
        "range": _grid(sheet_id, start_row, end_row, start_col, end_col),
        "rule": {"condition": {"type": "BOOLEAN"}, "showCustomUi": True}}}


def column_width_requests(sheet_id: int, widths: dict) -> list:
    """`widths` maps a 0-based column to a width in pixels; one request per column."""
    return [{"updateDimensionProperties": {
                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",
                          "startIndex": col, "endIndex": col + 1},
                "properties": {"pixelSize": width}, "fields": "pixelSize"}}
            for col, width in widths.items()]


def banding_request(sheet_id: int, start_row: int, end_row: int, start_col: int,
                    end_col: int, row_props: dict) -> dict:
    """Alternating row colours. `row_props` is the API's BandingProperties, e.g.
    `{"headerColor": {...}, "firstBandColor": {...}, "secondBandColor": {...}}`.
    A range can hold only one banding, so clear old ones first on a re-publish
    (`delete_banding_requests`)."""
    return {"addBanding": {"bandedRange": {
        "range": _grid(sheet_id, start_row, end_row, start_col, end_col),
        "rowProperties": row_props}}}


def autosize_rows_request(sheet_id: int, row_count: int) -> dict:
    """Fit rows 0..row_count to their content."""
    return {"autoResizeDimensions": {"dimensions": {
        "sheetId": sheet_id, "dimension": "ROWS", "startIndex": 0, "endIndex": row_count}}}


def basic_filter_request(sheet_id: int, start_row: int, end_row: int,
                         start_col: int, end_col: int) -> dict:
    """The filter dropdowns on a table's header row."""
    return {"setBasicFilter": {"filter": {
        "range": _grid(sheet_id, start_row, end_row, start_col, end_col)}}}


def _sheet_metadata(sh, ws) -> dict:
    for s in sh.fetch_sheet_metadata().get("sheets", []):
        if s["properties"]["sheetId"] == ws.id:
            return s
    return {}


def delete_banding_requests(sh, ws) -> list:
    """deleteBanding requests for every banded range already on `ws`. Fetches metadata."""
    return [{"deleteBanding": {"bandedRangeId": b["bandedRangeId"]}}
            for b in _sheet_metadata(sh, ws).get("bandedRanges", [])]


def clear_conditional_format_requests(sh, ws) -> list:
    """deleteConditionalFormatRule requests for every rule on `ws`. Fetches metadata.

    Highest index first: rules are addressed by position, so deleting rule 0 first would
    renumber the rest and the later requests in the same batch would miss."""
    n = len(_sheet_metadata(sh, ws).get("conditionalFormats", []))
    return [{"deleteConditionalFormatRule": {"sheetId": ws.id, "index": i}}
            for i in range(n - 1, -1, -1)]


def client(creds_path: str):
    """A gspread client authenticated as the service account in the JSON at
    `creds_path`. gspread opens the file itself; nothing here reads or logs it."""
    import gspread
    return gspread.service_account(filename=creds_path)


def get_or_create_worksheet(gc, spreadsheet_key: str, title: str,
                            rows: int = 200, cols: int = 26):
    """`(spreadsheet, worksheet)` for the tab named `title`. An existing tab has its
    values cleared (formatting and size stay); a missing one is created at rows x cols."""
    import gspread
    sh = gc.open_by_key(spreadsheet_key)
    try:
        ws = sh.worksheet(title)
        ws.clear()
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=title, rows=rows, cols=cols)
    return sh, ws


def write_columns(ws, blocks: dict) -> None:
    """`blocks` maps a 0-based start column to `(header, rows)`; each table is written
    from row 1 of that column, side by side. Leave a blank column between tables, or
    sorting one in the Sheets UI will drag its neighbour's rows along."""
    for col, (header, rows) in blocks.items():
        ws.update(range_name=a1(col, 1), values=[list(header)] + [list(r) for r in rows])


def apply_requests(sh, requests: list) -> None:
    """Send built requests in one batch_update call. An empty list sends nothing."""
    if requests:
        sh.batch_update({"requests": requests})


def bold_headers(ws, ranges: list) -> bool:
    """Bold each `(start_a1, end_a1)` range. Returns False instead of raising if
    formatting fails: losing bold headers should not fail a publish whose data is
    already written."""
    try:
        for start, end in ranges:
            ws.format(f"{start}:{end}", {"textFormat": {"bold": True}})
    except Exception:
        return False
    return True
