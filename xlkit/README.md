# xlkit

Helpers for porting a spreadsheet model to Python and proving the port gives the same numbers: read an `.xlsx` or `.xlsm` without Excel (every cell's cached value, formula and type, the defined names, the VBA source), then compare the Python model's output with the workbook cell by cell and fail on any formula cell the port did not reproduce. Standard library only (Python 3.9+).

Copy the `xlkit/` folder into a project, or put this repo on `PYTHONPATH`.

| Module | Use it for |
|---|---|
| `workbook.py` | `read_workbook(path_or_file) -> Workbook`. `wb.value("Sheet", "B3")`, `wb.formula("Sheet", "B3")`, `wb.sheets[name].cells`, `wb.defined_names`, `wb.vba_modules`, `wb.to_dict()`. |
| `cells.py` | The XML side: shared strings, the sheet list and defined names, cells, and `shift_formula`, which writes out each cell's own copy of a shared (filled-down) formula. |
| `vba.py` | `read_vba_modules(vbaProject_bin) -> {module: source}`: a read-only MS-CFB compound-file reader and MS-OVBA decompression. |
| `parity.py` | `check(workbook, output, links) -> Report`. A `Link` ties a cell (`Model!D3`) to a path in the output (`items[1].cost`); `table_links(...)` writes the links for a table with one item per row; `read_links(csv)` loads them. |

```bash
python3 -m xlkit.workbook BOOK [--sheet NAME] [--json]
python3 -m xlkit.parity BOOK OUTPUT.json LINKS.csv [--cover SHEET,SHEET] [--rel-tol X] [--abs-tol X]
```

`xlkit.workbook` prints one tab-separated line per cell (`Sheet!Ref`, `=formula`, cached value), then the defined names, then each VBA module that holds more than `Attribute` lines. `xlkit.parity` prints only the problems, then a summary:

```
mismatch	Model!D3	items[1].cost	workbook 840	output 839.99
unmapped	Model!D10
2 checked: 1 match, 1 mismatch, 0 missing; 1 formula cells unmapped; 0 formula cells without a cached value
```

A formula cell with no cached value (a file saved without calculating) is reported as `uncached` and fails the check, since there is nothing to compare; a formula cached as an empty string is a known blank. A links file with no links exits 2.

Exit 0 when everything matches and every formula cell on the covered sheets is linked, 1 when not, 2 when an input is missing or unreadable (not a workbook, invalid JSON, a link to a sheet that does not exist). `LINKS.csv` has `cell` and `path` columns; a CSV saved by Excel with a byte-order mark reads fine.

## Tests

```bash
python3 -m unittest discover -s xlkit/tests -t .
python3 devtools/run_tests.py xlkit/tests --fail-on-resource-warning
```

Run from the repo root. 83 tests, all offline, all synthetic; all pass on Python 3.14.8 and 3.9.6. `tests/books.py` builds a small workbook in memory and `tests/cfb.py` builds a `vbaProject.bin` (512-byte sectors, FAT, directory, mini stream, literal and raw compressed chunks), so the VBA path is tested end to end, including a module stream above the 4096-byte mini-stream cutoff. The decompressor is also tested against the three worked examples in MS-OVBA section 3.2.

## Comparison rules

- Numbers match within a relative and an absolute tolerance, both 1e-9 by default. Excel has no integer type, so `600` matches `600.0`.
- Booleans and strings must be equal and of the same type: `True` does not match `1`.
- A blank cell, or a formula that returned `""` for an unused row, matches `None` or `""` and nothing else, not even `0`.
- Coverage counts formula cells only, on the sheets in `cover` (default: the sheets the links use). Input cells are checked when linked, but leaving one out does not fail the report, so link the inputs too.
- Path keys are identifiers (`[A-Za-z_]\w*`); a key step only enters a mapping and an index step only a list or tuple, so `code[0]` on a string is missing, not its first character.
- A link's sheet may be quoted as Excel writes it (`'My Sheet'!A1`, `'Bob''s'!A1`) and may contain `!`.

## What is not obvious

- Values are what Excel cached at the last save. Nothing is recalculated; a workbook written by a tool that does not cache results gives formulas with no values.
- Types are kept: `TRUE` comes back as `True`, a whole number stored without a decimal point as an int. ISO date cells (`t="d"`, not written by Excel itself) come back as their text with type `date`; Excel's own dates are serial numbers.
- Formula text is as stored, without the `=`, so newer functions keep Excel's prefix: `_xlfn.MAXIFS`.
- `defined_names` keys a workbook-scoped name by itself (`Rate`) and a sheet-scoped one as `Sheet!Name` (`Inputs!_xlnm.Print_Area`), sheet name unquoted. A name cannot contain `!`, so `key.rpartition("!")` splits it back.
- VBA source includes the `Attribute` lines the editor hides. Module names and source are decoded with the project's code page; Mac and ISO code pages Python does not know as `cpNNNN` are mapped (`vba.CODEPAGES`), and one with no Python codec at all is a `ValueError`.

## Where it came from

Ported from a spreadsheet-port project of mine as of 2026-12-03, with the hard-coded workbook and its fixtures left behind. Fixed in the port, each with a regression test: an Excel CSV's byte-order mark broke `read_links`; `get_path` indexed into strings; a quoted sheet name or one containing `!` broke `check`, and an unknown sheet was a bare `KeyError`; a sheet-scoped defined name replaced the workbook-scoped one of the same name; code page 10000 (Mac Roman) and other non-`cp` code pages raised `LookupError`; a table column named like a cell (`Sales[Q1]`) was shifted in shared formulas; `t="d"` cells crashed the reader; `Report.status` on an unlinked cell leaked `StopIteration`; a cycle in the compound file's directory or mini FAT hung the reader; a bad copy token raised `IndexError` or read from the previous chunk; a bad input to either command exited 1 like a failed check; `--sheet` with a misspelt name printed nothing and exited 0.

## Limits

- `.xlsb` and `.xls` are not read; neither is Strict Open XML (the `purl.oclc.org` namespace), which comes back with no sheets.
- Shared formulas with whole-row or whole-column references (`A:A`, `1:1`) are not moved.
- A cell without an `r` attribute (allowed by the spec, written by some non-Excel tools) is not placed; Excel always writes it.
- Lookups take refs as Excel stores them: `wb.value("Model", "$D$3")` or `"d3"` is an empty cell, not D3.
- The whole part is read into memory; there is no guard against a zip bomb, so do not point it at untrusted files on a shared service.
- VBA: a version 3 compound file whose writer left junk in the high 32 bits of a stream size (the spec says to ignore them) is read as if the stream were large, giving wrong bytes or a "broken sector chain" error. A file cut off right after its signature raises `struct.error`, not `ValueError`.
