"""Cells, formulas and defined names from the XML parts of an .xlsx or .xlsm package."""

from __future__ import annotations

import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile

MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"

CELL_TYPES = {
    "n": "number", "b": "boolean", "s": "string", "str": "string", "inlineStr": "string", "e": "error",
    "d": "date",
}

# A quoted sheet name, a string literal, a bracketed part (a table column such as
# [Q1], or an external workbook index such as [1]), or a cell reference that is not
# part of a longer name and not a function call (LOG10( looks like column LOG, row 10).
FORMULA_TOKEN = re.compile(
    r"'(?:[^']|'')*'"
    r'|"(?:[^"]|"")*"'
    r"|\[[^\[\]]*\]"
    r"|(?<![A-Za-z0-9_.])(\$?)([A-Z]{1,3})(\$?)([0-9]+)(?![A-Za-z0-9_(])"
)


def column_number(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


def column_letters(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def split_ref(ref: str) -> tuple[int, int]:
    m = re.fullmatch(r"([A-Z]+)([0-9]+)", ref)
    return int(m.group(2)), column_number(m.group(1))


def shift_formula(formula: str, rows: int, cols: int) -> str:
    """Move the relative references in a formula by rows and cols, as Excel does when
    it fills a shared formula into the other cells of its range."""

    def move(m):
        if m.group(2) is None:
            return m.group(0)
        col_abs, col, row_abs, row = m.groups()
        if not col_abs:
            col = column_letters(column_number(col) + cols)
        if not row_abs:
            row = str(int(row) + rows)
        return f"{col_abs}{col}{row_abs}{row}"

    return FORMULA_TOKEN.sub(move, formula)


def _text(element) -> str:
    """Text of a shared or inline string. Phonetic runs (rPh) are reading aids for East
    Asian text, not part of the value, so only t elements directly under the string or
    under a rich-text run count."""
    parts = [t.text or "" for t in element.findall(f"{MAIN}t")]
    parts += [t.text or "" for t in element.findall(f"{MAIN}r/{MAIN}t")]
    return "".join(parts)


def _number(text: str):
    value = float(text)
    if value.is_integer() and re.fullmatch(r"-?[0-9]+", text):
        return int(text)
    return value


def _part_path(target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join("xl", target))


def read_shared_strings(z: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in z.namelist():
        return []
    root = ET.fromstring(z.read("xl/sharedStrings.xml"))
    return [_text(si) for si in root.findall(f"{MAIN}si")]


def read_sheet_list(z: zipfile.ZipFile) -> tuple[list[tuple[str, str, str]], dict[str, str]]:
    """(name, state, part path) per sheet in workbook order, and the defined names.

    A workbook-scoped name is keyed by itself ("Rate"). A name scoped to one sheet
    (localSheetId) is keyed "Sheet!Name", with the sheet's name unquoted, so it does not
    replace a workbook-scoped name of the same spelling. A defined name cannot contain
    "!", so key.rpartition("!") splits it back."""
    workbook = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    targets = {r.get("Id"): r.get("Target") for r in rels.iter(f"{PKG_REL}Relationship")}
    sheets = [
        (s.get("name"), s.get("state", "visible"), _part_path(targets[s.get(f"{REL}id")]))
        for s in workbook.iter(f"{MAIN}sheet")
    ]
    names = {}
    for d in workbook.iter(f"{MAIN}definedName"):
        key, local = d.get("name"), d.get("localSheetId")
        if local is not None:
            if not (local.isascii() and local.isdigit()) or int(local) >= len(sheets):
                raise ValueError(f"defined name {key!r} has localSheetId {local}, "
                                 f"but the workbook has {len(sheets)} sheets")
            key = f"{sheets[int(local)][0]}!{key}"
        names[key] = d.text or ""
    return sheets, names


def read_cells(xml: bytes, shared_strings: list[str]) -> dict[str, dict]:
    """Cells that hold a value or a formula, keyed by reference, in sheet order."""
    cells = {}
    shared_formulas = {}
    for c in ET.fromstring(xml).iter(f"{MAIN}c"):
        ref, kind = c.get("r"), c.get("t", "n")
        v, f = c.find(f"{MAIN}v"), c.find(f"{MAIN}f")

        formula = None
        if f is not None:
            if f.get("t") == "shared" and f.text:
                shared_formulas[f.get("si")] = (ref, f.text)
                formula = f.text
            elif f.get("t") == "shared":
                master_ref, master = shared_formulas[f.get("si")]
                (row, col), (master_row, master_col) = split_ref(ref), split_ref(master_ref)
                formula = shift_formula(master, row - master_row, col - master_col)
            else:
                # An empty <f/> (a data table cell) with no cached value is still a
                # formula cell, so parity reports it uncached; with a cache it reads as
                # a plain value, as before.
                cached = v is not None and v.text is not None
                formula = f.text if f.text or cached else ""

        if kind == "inlineStr":
            inline = c.find(f"{MAIN}is")
            value = _text(inline) if inline is not None else None
        elif v is not None and v.text is None and kind == "str" and f is not None:
            # `<v/>` on a string formula is a cached empty string; no `<v>` at all is no cache.
            value = ""
        elif v is None or v.text is None:
            value = None
        elif kind == "s":
            value = shared_strings[int(v.text)]
        elif kind == "b":
            value = v.text == "1"
        elif kind in ("str", "e", "d"):
            value = v.text
        else:
            value = _number(v.text)

        if value is None and formula is None:
            continue
        cells[ref] = {"value": value, "formula": formula, "type": CELL_TYPES.get(kind, kind)}
    return cells
