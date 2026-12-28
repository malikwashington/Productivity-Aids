"""A small synthetic workbook, built in memory, for the reader, CLI and parity tests."""
from __future__ import annotations

import io
import os
import zipfile

NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
RNS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'

WORKBOOK = f"""<workbook {NS} {RNS}>
<sheets>
  <sheet name="Inputs" sheetId="1" r:id="rId1"/>
  <sheet name="Hidden" sheetId="2" state="hidden" r:id="rId2"/>
</sheets>
<definedNames><definedName name="Rate">Inputs!$B$1</definedName></definedNames>
</workbook>"""

# One relative and one absolute target: Excel writes both forms.
RELS = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="x"/>
<Relationship Id="rId2" Target="/xl/worksheets/sheet2.xml" Type="x"/>
</Relationships>"""

# The second string is rich text with a phonetic run, which must not leak into the value.
SHARED_STRINGS = f"""<sst {NS}>
<si><t>Value</t></si>
<si><r><t>Rich </t></r><r><t>text</t></r><rPh><t>phonetic</t></rPh></si>
</sst>"""

SHEET1 = f"""<worksheet {NS}><sheetData>
<row r="1">
  <c r="A1" t="s"><v>0</v></c>
  <c r="B1"><v>0.06</v></c>
  <c r="C1" t="b"><v>1</v></c>
  <c r="D1" t="s"><v>1</v></c>
  <c r="E1" t="e"><v>#N/A</v></c>
  <c r="F1" t="inlineStr"><is><t>inline</t></is></c>
  <c r="G1" s="3"/>
</row>
<row r="2">
  <c r="A2"><v>10000</v></c>
  <c r="B2"><f t="shared" ref="B2:B3" si="0">A2*$B$1</f><v>600</v></c>
  <c r="C2" t="str"><f>IF(A2=0,"",Hidden!A1)</f><v>x</v></c>
</row>
<row r="3">
  <c r="A3"><v>2.5E3</v></c>
  <c r="B3"><f t="shared" si="0"/><v>150</v></c>
</row>
</sheetData></worksheet>"""

SHEET2 = f"""<worksheet {NS}><sheetData>
<row r="1"><c r="A1" t="s"><v>0</v></c></row>
</sheetData></worksheet>"""

EXPECTED = {
    "sheets": {
        "Inputs": {
            "state": "visible",
            "cells": {
                "A1": {"value": "Value", "formula": None, "type": "string"},
                "B1": {"value": 0.06, "formula": None, "type": "number"},
                "C1": {"value": True, "formula": None, "type": "boolean"},
                "D1": {"value": "Rich text", "formula": None, "type": "string"},
                "E1": {"value": "#N/A", "formula": None, "type": "error"},
                "F1": {"value": "inline", "formula": None, "type": "string"},
                "A2": {"value": 10000, "formula": None, "type": "number"},
                "B2": {"value": 600, "formula": "A2*$B$1", "type": "number"},
                "C2": {"value": "x", "formula": 'IF(A2=0,"",Hidden!A1)', "type": "string"},
                "A3": {"value": 2500.0, "formula": None, "type": "number"},
                "B3": {"value": 150, "formula": "A3*$B$1", "type": "number"},
            },
        },
        "Hidden": {
            "state": "hidden",
            "cells": {"A1": {"value": "Value", "formula": None, "type": "string"}},
        },
    },
    "defined_names": {"Rate": "Inputs!$B$1"},
    "vba_modules": {},
}


def make_xlsx(**parts):
    """The workbook above as a file object. A keyword replaces the part of that name
    (`**{"xl/sharedStrings.xml": None}` removes it, a new name adds a part)."""
    files = {
        "xl/workbook.xml": WORKBOOK,
        "xl/_rels/workbook.xml.rels": RELS,
        "xl/sharedStrings.xml": SHARED_STRINGS,
        "xl/worksheets/sheet1.xml": SHEET1,
        "xl/worksheets/sheet2.xml": SHEET2,
    }
    files.update(parts)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, content in files.items():
            if content is not None:
                z.writestr(name, content)
    buf.seek(0)
    return buf


def save(directory: str, name: str = "book.xlsx", **parts) -> str:
    path = os.path.join(directory, name)
    with open(path, "wb") as f:
        f.write(make_xlsx(**parts).read())
    return path


def sheet(*rows) -> str:
    """A worksheet part. Each row is (r, [cell XML, ...]); r None writes a `<row>` with no
    r attribute. Cell XML is written as given, so a cell may carry no r either."""
    body = "".join(
        f'<row r="{r}">{"".join(cells)}</row>' if r is not None else f'<row>{"".join(cells)}</row>'
        for r, cells in rows
    )
    return f"<worksheet {NS}><sheetData>{body}</sheetData></worksheet>"
