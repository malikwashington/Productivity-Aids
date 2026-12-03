"""What an SEC inline XBRL filing page says: its words, tables and tagged figures.

Nothing here depends on an extractor. Use this module as the independent
reading that an extraction pipeline is checked against: if the checker shared
the extractor's code, a bug in it would pass its own check.

A page is inline XBRL: ordinary HTML in which each reported figure is wrapped
in an ix:nonFraction element. The element names a context (declared once, in
the hidden ix:header), and the context gives the period and any breakdown the
figure belongs to. Units are read separately, by finkit.units.

The reading rules below are the contract an extractor is held to.

Seen and unseen. Nothing inside head, script, style, title or an inline XBRL
header is seen, nor inside an element with a `hidden` attribute or a style of
display:none or visibility:hidden. Unseen content yields no words, no cells and
no rows; a figure in it is listed with visible false and belongs to no block.

Words. Character references are read as a browser reads them. Zero-width
characters are dropped. A word ends at whitespace (a non-breaking space
included), at the start or end of an element in BLOCK, and nowhere else: text
split across inline elements is one word.

Blocks. The page is a sequence of prose runs and tables. A table is a <table>
that is not inside another; a table nested in a cell is part of that cell's
words. Its rows are its <tr> elements and its cells their <td> and <th>, each
with its own colspan and rowspan, in source order.
Text inside a table but outside every cell, such as a caption, is in no block;
a figure there belongs to the prose run after the table. A colspan or rowspan
that is not a positive whole number written in ASCII digits is 1.

Namespaces. An inline XBRL or XBRL element is known by the part of its name
after the colon, whatever the prefix; tag and attribute names are compared
without regard to case. A figure is nil when any attribute ending ":nil" is
"true" or "1" (the two XML Schema spellings of true).

Figures. Every ix:nonFraction element is a figure, numbered from 0 in page
order, seen or not. Its printed text is all the text inside it, zero-width
characters dropped and the ends trimmed. Its value is that text read by its
format (figure_value below): the dot-decimal and comma-decimal number formats
and the two formats that mean zero are read; any other format, a number
written as a word included, has no value and the reason format_unsupported.
A number format reads digits with an optional decimal point and optional
leading sign; an exponent or an underscore makes the text unparsable.
The value is multiplied by ten to the power of `scale`, exactly, and negated
when `sign` is "-". A figure whose context is not declared has no value
(no_context).

Contexts. A context's period is its instant, or its start and end dates. Its
members are the (dimension, text) of each explicit or typed member, sorted.

Canonical form. canonical() writes a reading as plain data with one spelling
for everything: prose runs and tables in page order, each figure once in
ordinal order, members sorted, and a value as a plain decimal string with no
exponent and no trailing zeros ("18120000000", "0.25", "0"). digest() is the
SHA-256 of that form. Two readings are the same reading exactly when their
digests are equal, so nothing is compared field by field and no field can be
left out of a comparison. Three things a reading holds are left out of the
form on purpose: a figure's printed text (the cell's words already hold it),
its context id (the period and members it resolves to are in the form), and a
cell's grid column (it follows from the spans).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from decimal import Context as DecimalContext
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple, Union

__all__ = ["READER_VERSION", "Context", "TaggedFigure", "Cell", "Block", "Page",
           "figure_value", "place_cells", "read_page", "decimal_text", "canonical", "digest"]

UNSEEN = {"head", "script", "style", "title"}
# Elements that have no end tag, so they must not be pushed on the open stack.
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
BLOCK = {
    "address", "article", "aside", "blockquote", "body", "br", "caption", "center", "dd", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr",
    "li", "main", "nav", "ol", "p", "pre", "section", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
}
# ZERO WIDTH SPACE, NON-JOINER, JOINER, WORD JOINER, and the BOM.
ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"))

# Inline XBRL transformation names with the registry prefix and hyphens
# removed, so ixt:num-dot-decimal and ixt:numdotdecimal are one format. In the
# older names the first separator named is the thousands separator:
# numcommadot is 1,234.56 and numdotcomma is 1.234,56.
DOT_DECIMAL = {"numdotdecimal", "numcommadot", "numspacedot"}
COMMA_DECIMAL = {"numcommadecimal", "numdotcomma", "numspacecomma"}
ZERO = {"zerodash", "fixedzero"}
# Decimal() alone would also take "1e5", "1_000", "NaN" and "Infinity".
_PLAIN_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)")
MAX_SCALE = 30   # far beyond any real scale; a larger one is a broken attribute
# Enough digits that scaling or normalising never rounds a figure a filing could print.
EXACT = DecimalContext(prec=200)
# Bump when a change to this file changes any reading. Pinned digests name the
# version that made them, so a stale pin says so instead of looking like a bad page.
READER_VERSION = "2"


@dataclass(frozen=True)
class Context:
    period_start: Optional[str]                  # None for a figure at a point in time
    period_end: str
    members: Tuple[Tuple[str, str], ...]         # (axis, member), sorted; empty for a total


@dataclass
class TaggedFigure:
    ordinal: int                 # position among the page's ix:nonFraction elements
    name: str                    # as written, prefix included: "us-gaap:Revenues"
    context_ref: str
    unit_ref: Optional[str]
    printed: str
    visible: bool
    value: Optional[Decimal]     # None when skip says why
    skip: Optional[str]          # no_context | nil | format_unsupported | unparsable
    context: Optional[Context] = None


@dataclass
class Cell:
    colspan: int
    rowspan: int
    words: List[str] = field(default_factory=list)
    figures: List[int] = field(default_factory=list)
    column: int = 0              # first grid column the cell occupies, set by place_cells


@dataclass
class Block:
    kind: str                                               # "prose" or "table"
    words: List[str] = field(default_factory=list)          # prose only
    figures: List[int] = field(default_factory=list)        # prose only
    rows: List[List[Cell]] = field(default_factory=list)    # table only


@dataclass
class Page:
    blocks: List[Block] = field(default_factory=list)
    figures: List[TaggedFigure] = field(default_factory=list)
    contexts: Dict[str, Context] = field(default_factory=dict)
    nested_tables: int = 0
    words_outside_cells: int = 0


def figure_value(printed: str, fmt: Optional[str], scale: Optional[str],
                 sign: Optional[str]) -> Tuple[Optional[Decimal], Optional[str]]:
    """The number a tagged figure reports, or None and the reason it cannot be read."""
    kind = (fmt or "numdotdecimal").split(":")[-1].replace("-", "").lower()
    if kind in ZERO:
        number = Decimal(0)
    elif kind in DOT_DECIMAL or kind in COMMA_DECIMAL:
        digits = "".join(printed.split())
        if kind in COMMA_DECIMAL:
            digits = digits.replace(".", "").replace(",", ".")
        else:
            digits = digits.replace(",", "")
        if not _PLAIN_NUMBER.fullmatch(digits):
            return None, "unparsable"
        try:
            number = Decimal(digits)
        except InvalidOperation:
            return None, "unparsable"
    else:
        return None, "format_unsupported"
    try:
        power = int(scale or 0)
    except ValueError:
        return None, "unparsable"
    if abs(power) > MAX_SCALE:
        return None, "unparsable"
    number = number.scaleb(power, EXACT)
    return (-number if sign == "-" else number), None


def place_cells(rows: List[List[Cell]]) -> None:
    """Set each cell's first grid column, as a browser lays the table out: a
    cell goes in the first column not taken by a cell spanning down from an
    earlier row."""
    spanning: Dict[int, int] = {}      # column -> rows it is still taken for
    for row in rows:
        started: Dict[int, int] = {}
        column = 0
        for cell in row:
            while spanning.get(column, 0) > 0:
                column += 1
            cell.column = column
            if cell.rowspan > 1:
                for c in range(column, column + cell.colspan):
                    started[c] = cell.rowspan - 1
            column += cell.colspan
        spanning = {c: n - 1 for c, n in spanning.items() if n > 1}
        spanning.update(started)


def _span(value: Optional[str]) -> int:
    # isdigit() alone is true for "²", which int() then refuses.
    if value and value.isascii() and value.isdigit() and int(value) > 0:
        return int(value)
    return 1


def _xbrl(tag: str) -> Optional[str]:
    """Local name of a namespaced element; None for a plain HTML element, so
    HTML's own <header> is never taken for the inline XBRL one."""
    return tag.split(":")[-1] if ":" in tag else None


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.page = Page()
        self.open: List[Tuple[str, bool]] = []     # (tag, unseen), outermost first
        self.figures_open: List[Tuple[TaggedFigure, dict, List[str]]] = []
        self.context: Optional[dict] = None        # the xbrli:context being read
        self.capture: Optional[str] = None         # which context field the next text fills
        self.run = Block("prose")                  # the prose run being built
        self.table: Optional[Block] = None
        self.table_depth = 0
        self.row: Optional[List[Cell]] = None
        self.cell: Optional[Cell] = None
        self.word_open = False                     # the last word may still grow

    @property
    def unseen(self) -> bool:
        return bool(self.open) and self.open[-1][1]

    def target(self) -> Union[Cell, Block]:
        return self.cell if self.cell is not None else self.run

    def end_run(self) -> None:
        if self.run.words or self.run.figures:
            self.page.blocks.append(self.run)
        self.run = Block("prose")

    def handle_starttag(self, tag, attrs) -> None:
        a = dict(attrs)
        local = _xbrl(tag)
        if tag not in VOID:
            style = (a.get("style") or "").replace(" ", "").lower()
            hidden = (tag in UNSEEN or local == "header" or "hidden" in a
                      or "display:none" in style or "visibility:hidden" in style)
            self.open.append((tag, self.unseen or hidden))
        if not self.unseen:
            self.start_seen(tag, a)
        if local == "nonfraction":
            figure = TaggedFigure(len(self.page.figures), a.get("name", ""), a.get("contextref", ""),
                                  a.get("unitref"), "", not self.unseen, None, None)
            self.page.figures.append(figure)
            self.figures_open.append((figure, a, []))
            if not self.unseen:
                self.target().figures.append(figure.ordinal)
        elif local == "context":
            self.context = {"id": a.get("id", ""), "start": None, "end": None, "members": []}
        elif self.context is not None:
            if local in ("instant", "enddate"):
                self.capture = "end"
            elif local == "startdate":
                self.capture = "start"
            elif local in ("explicitmember", "typedmember"):
                self.context["members"].append([a.get("dimension", ""), ""])
                self.capture = "member"

    def start_seen(self, tag: str, a: dict) -> None:
        if tag in BLOCK:
            self.word_open = False
        if tag == "table":
            self.table_depth += 1
            if self.table_depth == 1:
                self.end_run()
                self.table = Block("table")
            else:
                self.page.nested_tables += 1
        elif self.table_depth == 1 and tag == "tr":
            self.row = []
            self.table.rows.append(self.row)
        elif self.table_depth == 1 and tag in ("td", "th"):
            if self.row is None:       # a cell with no <tr> around it starts a row
                self.row = []
                self.table.rows.append(self.row)
            self.cell = Cell(_span(a.get("colspan")), _span(a.get("rowspan")))
            self.row.append(self.cell)

    def handle_startendtag(self, tag, attrs) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        local = _xbrl(tag)
        if local == "nonfraction" and self.figures_open:
            figure, a, parts = self.figures_open.pop()
            figure.printed = "".join(parts).translate(ZERO_WIDTH).strip()
            if any(k.endswith(":nil") and v in ("true", "1") for k, v in a.items()):
                figure.skip = "nil"
            else:
                figure.value, figure.skip = figure_value(figure.printed, a.get("format"), a.get("scale"), a.get("sign"))
        elif local == "context" and self.context is not None:
            c = self.context
            if c["end"]:
                self.page.contexts[c["id"]] = Context(c["start"], c["end"], tuple(sorted((x, m) for x, m in c["members"])))
            self.context = None
        self.capture = None
        # A stray end tag closes nothing; a real one closes through any element
        # sloppy markup left open inside it.
        if not any(t == tag for t, _ in self.open):
            return
        while True:
            closed, was_unseen = self.open.pop()
            if not was_unseen:
                self.end_seen(closed)
            if closed == tag:
                return

    def end_seen(self, tag: str) -> None:
        if tag in BLOCK:
            self.word_open = False
        if tag == "table" and self.table_depth:
            self.table_depth -= 1
            if self.table_depth == 0:
                place_cells(self.table.rows)
                self.page.blocks.append(self.table)
                self.table, self.row, self.cell = None, None, None
        elif self.table_depth == 1 and tag == "tr":
            self.row, self.cell = None, None
        elif self.table_depth == 1 and tag in ("td", "th"):
            self.cell = None

    def handle_data(self, data: str) -> None:
        for _, _, parts in self.figures_open:
            parts.append(data)
        if self.context is not None and self.capture and data.strip():
            if self.capture == "member":
                self.context["members"][-1][1] += data.strip()
            else:
                self.context[self.capture] = data.strip()
        if self.unseen:
            return
        data = data.translate(ZERO_WIDTH)
        if not data:
            return
        if self.table_depth == 1 and self.cell is None:
            # Counted so that a page with much text outside cells is noticed.
            self.page.words_outside_cells += len(data.split())
            return
        words = self.target().words
        pieces = data.split()
        if pieces and self.word_open and not data[0].isspace() and words:
            words[-1] += pieces.pop(0)
        words.extend(pieces)
        self.word_open = not data[-1].isspace()


def read_page(markup: Union[str, bytes]) -> Page:
    """Blocks, tagged figures and contexts of one filing page. Bytes are
    decoded as UTF-8 with bad bytes replaced."""
    if isinstance(markup, bytes):
        markup = markup.decode("utf-8", errors="replace")
    reader = _Reader()
    reader.feed(markup)
    reader.close()
    reader.end_run()
    page = reader.page
    for figure in page.figures:
        figure.context = page.contexts.get(figure.context_ref)
        if figure.context is None:
            figure.value, figure.skip = None, "no_context"
    return page


def decimal_text(number: Decimal) -> str:
    """A number in the canonical spelling: plain digits, no exponent, no
    trailing zeros, and zero always "0". Raises ValueError for a number that
    is not finite."""
    if not number.is_finite():
        raise ValueError("not a finite number")
    if number == 0:
        return "0"
    return format(number.normalize(EXACT), "f")


def canonical(page: Page) -> dict:
    """The reading as plain data in its one canonical spelling."""
    blocks = []
    for block in page.blocks:
        if block.kind == "prose":
            blocks.append({"kind": "prose", "words": list(block.words), "figures": list(block.figures)})
        else:
            blocks.append({"kind": "table", "rows": [
                [{"colspan": c.colspan, "rowspan": c.rowspan, "words": list(c.words), "figures": list(c.figures)}
                 for c in row] for row in block.rows]})
    figures = []
    for f in page.figures:
        context = f.context
        figures.append({
            "ordinal": f.ordinal, "name": f.name, "unit": f.unit_ref, "visible": f.visible,
            "value": None if f.value is None else decimal_text(f.value), "skip": f.skip,
            "period_start": context.period_start if context else None,
            "period_end": context.period_end if context else None,
            "members": [list(m) for m in context.members] if context else []})
    return {"blocks": blocks, "figures": figures}


def digest(canonical_form: dict) -> str:
    """SHA-256 of a canonical form. Keys are sorted and the encoding is fixed,
    so equal forms always give equal digests."""
    text = json.dumps(canonical_form, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
