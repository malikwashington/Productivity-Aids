"""Compare a model's output with the values a workbook cached, cell by cell.

A Link ties a workbook cell to a place in the output, written as a path such as
`items[1].total`. `check` reads both sides of every link and also lists formula
cells that hold a value but have no link, so a calculation the port left out shows up
as a failure rather than as silence.

    python3 -m xlkit.parity BOOK OUTPUT.json LINKS.csv [--cover SHEET,SHEET] [--rel-tol X] [--abs-tol X]

prints every mismatch, missing path and unlinked formula cell, then a summary.
Exit 0 when everything matches and is linked, 1 when not, 2 when an input is missing
or unreadable (not a workbook, invalid JSON, a link to a sheet the workbook lacks).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field

__all__ = ["Link", "PathError", "Result", "Report", "check", "get_path", "read_links", "split_cell",
           "table_links"]

PATH_TOKEN = re.compile(r"\.?([A-Za-z_]\w*)|\[([0-9]+)\]")


class PathError(LookupError):
    pass


@dataclass(frozen=True)
class Link:
    cell: str
    path: str


@dataclass
class Result:
    link: Link
    expected: object
    actual: object
    status: str


@dataclass
class Report:
    results: list[Result]
    unmapped: list[str] = field(default_factory=list)
    uncached: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return (not self.unmapped and not self.uncached
                and all(r.status == "match" for r in self.results))

    def counts(self) -> dict[str, int]:
        counts = {"match": 0, "mismatch": 0, "missing": 0, "uncached": 0}
        for r in self.results:
            counts[r.status] += 1
        return counts

    def status(self, cell: str) -> str:
        """Status of the first link from `cell`, written as in the link; KeyError if none."""
        for r in self.results:
            if r.link.cell == cell:
                return r.status
        raise KeyError(cell)

    def problems(self) -> list[Result]:
        return [r for r in self.results if r.status != "match"]

    def uncached_cells(self) -> list[str]:
        """Formula cells without a cached value: those on covered sheets, then each
        linked cell outside them once."""
        cells = list(self.uncached)
        for r in self.results:
            if r.status == "uncached":
                ref = "!".join(split_cell(r.link.cell))
                if ref not in cells:
                    cells.append(ref)
        return cells

    def to_text(self) -> str:
        lines = []
        for r in self.problems():
            if r.status == "uncached":
                continue  # listed once, from self.uncached
            if r.status == "missing":
                lines.append(f"missing\t{r.link.cell}\t{r.link.path}\tworkbook {r.expected}")
            else:
                lines.append(f"mismatch\t{r.link.cell}\t{r.link.path}\tworkbook {r.expected}\toutput {r.actual}")
        lines += [f"unmapped\t{ref}" for ref in self.unmapped]
        uncached = self.uncached_cells()
        lines += [f"uncached\t{ref}" for ref in uncached]
        c = self.counts()
        lines.append(
            f"{len(self.results)} checked: {c['match']} match, {c['mismatch']} mismatch, {c['missing']} missing; "
            f"{len(self.unmapped)} formula cells unmapped; "
            f"{len(uncached)} formula cells without a cached value"
        )
        return "\n".join(lines) + "\n"


def get_path(data, path: str):
    """The value at `path` in nested dicts and lists; PathError if any step is absent."""
    pos, value = 0, data
    while pos < len(path):
        m = PATH_TOKEN.match(path, pos)
        if not m or (pos == 0 and path.startswith(".")):
            raise PathError(f"malformed path {path!r} at {pos}")
        key, index = m.group(1), m.group(2)
        # Keys only into mappings and indexes only into lists, so "[0]" on a string
        # is absent rather than its first character.
        if key is not None and isinstance(value, Mapping) and key in value:
            value = value[key]
        elif index is not None and isinstance(value, (list, tuple)) and int(index) < len(value):
            value = value[int(index)]
        else:
            raise PathError(f"{path!r}: nothing at {path[:m.end()]!r}")
        pos = m.end()
    return value


def table_links(sheet: str, first_row: int, count: int, list_path: str, columns: dict[str, str]) -> list[Link]:
    """Links for a table laid out one item per row: row first_row + i is item i of
    list_path, and each column letter maps to a field of that item."""
    return [
        Link(f"{sheet}!{col}{first_row + i}", f"{list_path}[{i}].{name}")
        for i in range(count)
        for col, name in columns.items()
    ]


def read_links(path) -> list[Link]:
    """Links from a CSV with `cell` and `path` columns. A byte-order mark, which Excel
    writes at the start of a "CSV UTF-8" file, is skipped."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not {"cell", "path"} <= set(reader.fieldnames or ()):
            raise ValueError(f"{path}: needs cell and path columns, has {reader.fieldnames}")
        return [Link(row["cell"], row["path"]) for row in reader]


def split_cell(cell: str) -> tuple[str, str]:
    """("Sheet", "A1") from "Sheet!A1". The sheet may be quoted as Excel writes it
    ('My Sheet'!A1, with '' for a quote) and may itself contain "!"."""
    sheet, bang, ref = cell.rpartition("!")
    if not bang or not sheet or not ref:
        raise ValueError(f"link cell {cell!r} is not Sheet!Ref")
    if len(sheet) >= 2 and sheet[0] == sheet[-1] == "'":
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, ref


def _blank(value) -> bool:
    # A formula like IF($F25=0,"",...) caches an empty string for an unused row.
    return value is None or value == ""


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _same(expected, actual, rel_tol: float, abs_tol: float) -> bool:
    if _blank(expected) or _blank(actual):
        return _blank(expected) and _blank(actual)
    if _is_number(expected) and _is_number(actual):
        return math.isclose(expected, actual, rel_tol=rel_tol, abs_tol=abs_tol)
    return type(expected) is type(actual) and expected == actual


def check(workbook, output, links, *, rel_tol: float = 1e-9, abs_tol: float = 1e-9, cover=None) -> Report:
    """Compare every link. Numbers match within the tolerances (Excel has no separate
    integer type, so 600 matches 600.0); booleans and strings must be equal and of the
    same type. `cover` names the sheets whose formula cells must all be linked; it
    defaults to the sheets the links point at. A formula cell with no cached value
    (None, as when the file was never calculated) is "uncached", not blank; one cached
    as "" is a formula known to return empty. No links is a ValueError, since nothing
    was compared. A link cell that is not Sheet!Ref, or a
    sheet (linked or in `cover`) that the workbook lacks, is a ValueError."""
    links = list(links)
    if not links:
        raise ValueError("no links: nothing to compare")
    results = []
    cells = [split_cell(link.cell) for link in links]
    if cover is None:
        cover = list(dict.fromkeys(sheet for sheet, _ in cells))
    unknown = [name for name in dict.fromkeys([s for s, _ in cells] + list(cover)) if name not in workbook.sheets]
    if unknown:
        raise ValueError(f"no sheet named {', '.join(map(repr, unknown))} in the workbook")
    for link, (sheet, ref) in zip(links, cells):
        expected = workbook.value(sheet, ref)
        try:
            actual, found = get_path(output, link.path), True
        except PathError:
            actual, found = None, False
        if expected is None and workbook.formula(sheet, ref) is not None:
            status = "uncached"
        elif not found:
            status = "missing"
        else:
            status = "match" if _same(expected, actual, rel_tol, abs_tol) else "mismatch"
        results.append(Result(link, expected, actual, status))

    linked = {f"{sheet}!{ref}" for sheet, ref in cells}
    unmapped = [
        f"{name}!{ref}"
        for name in cover
        for ref, c in workbook.sheets[name].cells.items()
        if c["formula"] is not None and c["value"] != "" and c["value"] is not None
        and f"{name}!{ref}" not in linked
    ]
    uncached = [
        f"{name}!{ref}"
        for name in cover
        for ref, c in workbook.sheets[name].cells.items()
        if c["formula"] and c["value"] is None  # an empty <f/> (data table) is not listed
    ]
    return Report(results, unmapped, uncached)


def main(argv: list[str] | None = None) -> int:
    from .workbook import read_workbook

    parser = argparse.ArgumentParser(prog="python3 -m xlkit.parity")
    parser.add_argument("book")
    parser.add_argument("output", help="the model's output as JSON")
    parser.add_argument("links", help="CSV with cell and path columns")
    parser.add_argument("--cover", help="comma-separated sheets whose formula cells must all be linked; "
                                        "empty for none; default: the sheets the links use")
    parser.add_argument("--rel-tol", type=float, default=1e-9)
    parser.add_argument("--abs-tol", type=float, default=1e-9)
    args = parser.parse_args(argv)

    try:
        workbook = read_workbook(args.book)
        with open(args.output) as f:
            output = json.load(f)
        links = read_links(args.links)
        cover = None if args.cover is None else [s for s in args.cover.split(",") if s]
        report = check(workbook, output, links, rel_tol=args.rel_tol, abs_tol=args.abs_tol, cover=cover)
    except FileNotFoundError as e:
        print(f"{e.filename}: not found", file=sys.stderr)
        return 2
    except (ValueError, zipfile.BadZipFile) as e:
        # Exit 1 means the check ran and failed; a bad input must not look like that.
        print(e, file=sys.stderr)
        return 2

    print(report.to_text(), end="")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
