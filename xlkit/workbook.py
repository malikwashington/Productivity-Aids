"""Read an .xlsx or .xlsm with the standard library: every cell's cached value, formula
and type, the defined names and the VBA source.

Values are the ones Excel cached at the last save. Nothing is recalculated, so a
workbook saved with calculation off, or written by a tool that does not cache results,
gives formulas with no values.

    python3 -m xlkit.workbook BOOK [--sheet NAME] [--json]

prints one tab-separated line per cell (Sheet!Ref, =formula, cached value), then the
defined names, then each VBA module that holds code.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from dataclasses import dataclass, field

from .cells import read_cells, read_shared_strings, read_sheet_list
from .vba import read_vba_modules

__all__ = ["Workbook", "Sheet", "read_workbook"]


@dataclass
class Sheet:
    name: str
    state: str
    cells: dict[str, dict] = field(default_factory=dict)


@dataclass
class Workbook:
    sheets: dict[str, Sheet]
    defined_names: dict[str, str]
    vba_modules: dict[str, str]

    def value(self, sheet: str, ref: str):
        return self.sheets[sheet].cells.get(ref, {}).get("value")

    def formula(self, sheet: str, ref: str):
        return self.sheets[sheet].cells.get(ref, {}).get("formula")

    def to_dict(self) -> dict:
        return {
            "sheets": {s.name: {"state": s.state, "cells": s.cells} for s in self.sheets.values()},
            "defined_names": self.defined_names,
            "vba_modules": self.vba_modules,
        }


def read_workbook(source) -> Workbook:
    """Read a workbook from a path or a binary file object."""
    with zipfile.ZipFile(source) as z:
        shared_strings = read_shared_strings(z)
        sheet_list, defined_names = read_sheet_list(z)
        sheets = {
            name: Sheet(name, state, read_cells(z.read(part), shared_strings))
            for name, state, part in sheet_list
        }
        names = z.namelist()
        vba = read_vba_modules(z.read("xl/vbaProject.bin")) if "xl/vbaProject.bin" in names else {}
    return Workbook(sheets, defined_names, vba)


def has_code(source: str) -> bool:
    return any(line.strip() and not line.startswith("Attribute ") for line in source.splitlines())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m xlkit.workbook")
    parser.add_argument("book")
    parser.add_argument("--sheet", help="only this sheet")
    parser.add_argument("--json", action="store_true", help="print the whole workbook as JSON")
    args = parser.parse_args(argv)

    try:
        wb = read_workbook(args.book)
    except FileNotFoundError:
        print(f"{args.book}: not found", file=sys.stderr)
        return 2
    except zipfile.BadZipFile:
        print(f"{args.book}: not an .xlsx or .xlsm file", file=sys.stderr)
        return 2
    if args.sheet and args.sheet not in wb.sheets:
        print(f"{args.book}: no sheet named {args.sheet!r}; it has {', '.join(map(repr, wb.sheets))}",
              file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(wb.to_dict(), indent=2))
        return 0

    for sheet in wb.sheets.values():
        if args.sheet and sheet.name != args.sheet:
            continue
        for ref, cell in sheet.cells.items():
            formula = "=" + cell["formula"] if cell["formula"] is not None else ""
            value = "" if cell["value"] is None else cell["value"]
            print(f"{sheet.name}!{ref}\t{formula}\t{value}")
    if args.sheet:
        return 0
    for name, ref in wb.defined_names.items():
        print(f"name {name}\t{ref}")
    for name, source in wb.vba_modules.items():
        if has_code(source):
            print(f"\nvba {name}\n{source}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
