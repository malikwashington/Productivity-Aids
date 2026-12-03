"""HTML to plain text, one line per block and one line per table row.

    text = htmltext.html_to_text(markup)            # or: html_to_text(markup, drop={"nav"})
    markup, replaced = htmltext.decode(raw_bytes)

A row's cells are joined with " | ". Empty cells are left out: pages pad tables with
spacer cells, and " |  |  | 12" helps nobody. A table nested in a cell ends the outer
row's line so far, gives each of its own rows a line, and the outer row carries on on
the next line, so everything stays in document order. Blank lines are not kept, and
runs of whitespace (non-breaking spaces included) collapse to one space.

What a browser would not show is dropped: head, script, style, title, template,
iframe, noembed and noframes, any element with a `hidden` attribute or a style of
display:none or visibility:hidden, and whatever names the caller adds in `drop`
(metadata blocks embedded in a page, navigation). Hidden text is also where injected
instructions hide, so this matters more for text going to a model than for a person.
A child that sets visibility:visible inside a visibility:hidden parent stays dropped.

Nothing is lost silently. A comment, a CDATA section, or a dropped element that is
opened and never closed would swallow the rest of the document, so UnclosedElement is
raised instead. A <head> left open is closed by <body>, as a browser does, and a hidden
element whose end tag is optional (p, li, td, tr ...) ends where a browser would end it.

Comments and "<![" sections are parsed here, to the HTML spec, rather than by
html.parser: its rules changed in 2025 security releases, and older interpreters such
as 3.9 print `<!-- x --!>` and `<!-->` as visible text, comment body included. Other
edge cases still tokenize differently across Python versions: 3.9 parses tags inside
<textarea> where newer versions keep them as text, ends a script only at a plain
`</script>` (so `</script foo>` leaves it open and the document is refused), and treats
`</ p>` as an end tag where newer versions read a comment. Well-formed pages give the
same text on every supported interpreter.

Stored text should record TEXT_VERSION. Any change to what this module outputs for
some input needs a new version, so derived data built from older text can be found
and rebuilt instead of mixing two conversions.

`place_cells` is the other half of reading a table: it puts rowspan/colspan cells on
the grid the way a browser lays them out, for code that needs columns, not lines.
"""
from __future__ import annotations

from html.parser import HTMLParser

__all__ = ["TEXT_VERSION", "HIDDEN_ELEMENTS", "UnclosedElement", "html_to_text", "decode",
           "place_cells"]

TEXT_VERSION = "1"

HIDDEN_ELEMENTS = frozenset({"head", "script", "style", "title", "template", "iframe",
                             "noembed", "noframes"})
CELLS = frozenset({"td", "th"})
BLOCKS = frozenset({
    "address", "article", "aside", "blockquote", "body", "br", "caption", "center",
    "dd", "details", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer",
    "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "html", "li", "main",
    "nav", "ol", "p", "pre", "section", "summary", "tbody", "tfoot", "thead", "ul",
})
# No end tag, so a hidden one has nothing to hide and must not wait for a close.
VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
                  "meta", "source", "track", "wbr"})

_P_CLOSERS = frozenset({
    "address", "article", "aside", "blockquote", "details", "div", "dl", "fieldset",
    "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
    "header", "hgroup", "hr", "main", "menu", "nav", "ol", "p", "pre", "section",
    "table", "ul",
})
_SECTIONS = frozenset({"tbody", "thead", "tfoot"})
# Elements whose end tag may be left out, and the start tags that end them implicitly.
_CLOSED_BY = {
    "p": _P_CLOSERS,
    "li": frozenset({"li"}),
    "dt": frozenset({"dt", "dd"}),
    "dd": frozenset({"dt", "dd"}),
    "tr": frozenset({"tr"}) | _SECTIONS,
    "td": CELLS | {"tr"} | _SECTIONS,
    "th": CELLS | {"tr"} | _SECTIONS,
    "thead": _SECTIONS,
    "tbody": _SECTIONS,
    "tfoot": _SECTIONS,
    "option": frozenset({"option", "optgroup"}),
    "optgroup": frozenset({"optgroup"}),
}
# An implicit end reaches only so far: an <li> start ends an open <li> unless a list
# opened in between, a <td> start ends a <td> unless a table did, and so on.
_TABLE_SCOPE = frozenset({"table"})
_SCOPE = {
    "p": frozenset({"button", "table", "td", "th", "caption", "object", "template"}),
    "li": frozenset({"ul", "ol"}),
    "dt": frozenset({"dl"}),
    "dd": frozenset({"dl"}),
    "option": frozenset({"select", "datalist"}),
    "optgroup": frozenset({"select", "datalist"}),
}


class UnclosedElement(ValueError):
    """A comment, a CDATA section or a dropped element is opened and never closed.

    Everything after its opening would be lost, so the document is refused instead of
    being returned short."""


def _collapse(parts: list) -> str:
    # str.split() with no argument also splits on non-breaking spaces.
    return " ".join("".join(parts).split())


def _is_hidden(tag: str, attrs: list, drop: frozenset) -> bool:
    if tag in HIDDEN_ELEMENTS or tag in drop:
        return True
    for name, value in attrs:
        if name == "hidden":
            return True
        if name == "style" and value:
            style = "".join(value.split()).lower()
            if "display:none" in style or "visibility:hidden" in style:
                return True
    return False


class _TextBuilder(HTMLParser):
    # The newer parser's raw-text list, set here so 3.9 reads these elements the same way.
    CDATA_CONTENT_ELEMENTS = ("script", "style", "xmp", "iframe", "noembed", "noframes")

    def __init__(self, drop: frozenset) -> None:
        super().__init__(convert_charrefs=True)
        self.drop = drop
        self.lines: list = []
        self.parts: list = []        # text of the line or table cell being built
        # One entry per open <table>, innermost last: the finished cells of its open
        # row, or None between rows.
        self.tables: list = []
        self.hiding = ""             # the hidden element being skipped, if any
        self.hidden_open: list = []  # elements opened inside it and not yet closed

    def parse_comment(self, i, report=1):
        rawdata = self.rawdata
        body = i + 4
        if rawdata.startswith(">", body):
            return body + 1                     # "<!-->" is a whole, empty comment
        if rawdata.startswith("->", body):
            return body + 2                     # and so is "<!--->"
        ends = [(at, at + len(closer)) for closer in ("-->", "--!>")
                for at in (rawdata.find(closer, body),) if at != -1]
        if not ends:
            raise UnclosedElement("<!-- is never closed")
        return min(ends)[1]

    def parse_html_declaration(self, i):
        rawdata = self.rawdata
        if not rawdata.startswith("<![", i):
            return super().parse_html_declaration(i)
        # Outside SVG and MathML a browser reads "<![" as a comment ending at the next
        # ">"; "]]>" is kept as the end of a CDATA section because the parsers did.
        # Office's "<![if !supportLists]>" falls in the first case.
        if rawdata.startswith("<![CDATA[", i):
            end = rawdata.find("]]>", i + 9)
            if end == -1:
                raise UnclosedElement("<![CDATA[ is never closed")
            return end + 3
        end = rawdata.find(">", i + 3)
        if end == -1:
            raise UnclosedElement("<![ is never closed")
        return end + 1

    def in_row(self) -> bool:
        return bool(self.tables) and self.tables[-1] is not None

    def end_line(self) -> None:
        text = _collapse(self.parts)
        if text:
            self.lines.append(text)
        self.parts = []

    def end_cell(self) -> None:
        text = _collapse(self.parts)
        if text:
            self.tables[-1].append(text)
        self.parts = []

    def write_row(self, still_open: bool) -> None:
        self.end_cell()
        if self.tables[-1]:
            self.lines.append(" | ".join(self.tables[-1]))
        self.tables[-1] = [] if still_open else None

    def block_boundary(self) -> None:
        if self.in_row():
            # Cells wrap their value in a <div> or <p>; breaking there would split one
            # table row over several lines.
            self.parts.append(" ")
        else:
            self.end_line()

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if self.hiding:
            scope = _SCOPE.get(self.hiding, _TABLE_SCOPE)
            ends_it = (tag == "body" and self.hiding == "head") or (
                tag in _CLOSED_BY.get(self.hiding, ())
                and not any(name in scope for name in self.hidden_open))
            if not ends_it:
                if tag not in VOID:
                    self.hidden_open.append(tag)
                return
            self.hiding, self.hidden_open = "", []
        if _is_hidden(tag, attrs, self.drop):
            if tag in VOID:
                return
            if tag in CELLS or tag == "tr":
                # End the cell or row before it, so its neighbours stay apart.
                self.open_structure(tag)
            self.hiding, self.hidden_open = tag, []
            return
        self.open_structure(tag)

    def open_structure(self, tag: str) -> None:
        if tag == "table":
            if self.in_row():
                # A table nested in a cell: write the outer row's cells so far, so the
                # inner rows keep a line each and stay in document order.
                self.write_row(still_open=True)
            else:
                self.end_line()
            self.tables.append(None)
        elif tag == "tr":
            if not self.tables:
                self.tables.append(None)
            if self.in_row():
                self.write_row(still_open=False)
            else:
                self.end_line()
            self.tables[-1] = []
        elif tag in CELLS:
            if self.in_row():
                self.end_cell()
            elif self.tables:
                # A cell with no <tr> before it starts a row, as in a browser.
                self.end_line()
                self.tables[-1] = []
            else:
                # Outside any table there is no row to join; separate lines stop two
                # adjacent figures reading as one.
                self.end_line()
        elif tag in BLOCKS:
            self.block_boundary()

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID:
            return                              # "<br/>" already broke the line at its start
        if self.hiding:
            if tag in self.hidden_open:
                del self.hidden_open[len(self.hidden_open) - 1 - self.hidden_open[::-1].index(tag):]
                return
            if tag == self.hiding:
                self.hiding = ""
                return
            if self.hiding not in _CLOSED_BY:
                return                          # a stray end tag inside hidden content
            # An ancestor's end tag also ends a hidden <p>, <li>, <td> ... left open.
            self.hiding, self.hidden_open = "", []
        if tag == "table":
            if self.tables:
                if self.in_row():
                    self.write_row(still_open=False)
                self.tables.pop()
            self.block_boundary()
        elif tag == "tr":
            if self.in_row():
                self.write_row(still_open=False)
        elif tag in CELLS:
            if self.in_row():
                self.end_cell()
            else:
                self.end_line()
        elif tag in BLOCKS:
            self.block_boundary()

    def handle_data(self, data: str) -> None:
        if not self.hiding:
            self.parts.append(data)

    def finish(self) -> str:
        self.close()
        if self.hiding and self.hiding not in _CLOSED_BY:
            raise UnclosedElement(f"<{self.hiding}> is never closed")
        while self.tables:
            if self.in_row():
                self.write_row(still_open=False)
            self.tables.pop()
        self.end_line()
        return "".join(line + "\n" for line in self.lines)


def html_to_text(markup: str, drop=()) -> str:
    """Text of an HTML document, one line per block and one line per table row, each
    line ending in a newline.

    `drop` names more elements to leave out with their content, compared lowercase
    (tag names are lowercased by the parser; a prefixed name such as "ix:header" is
    matched whole). Raises UnclosedElement as the module docstring describes."""
    builder = _TextBuilder(frozenset(name.lower() for name in drop))
    builder.feed(markup)
    return builder.finish()


def decode(raw: bytes) -> tuple:
    """(text, replaced): the bytes as UTF-8, or as Windows-1252 if they are not UTF-8.

    A UTF-8 byte-order mark is not part of the text. `replaced` counts the bytes that
    have no character in Windows-1252 and became U+FFFD; it is 0 when UTF-8 worked.
    Windows-1252 rather than Latin-1 because that is what pages labelled Latin-1
    actually use: curly quotes and dashes sit in 0x80-0x9F."""
    try:
        return raw.decode("utf-8-sig"), 0
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
        return text, text.count("�")


def place_cells(rows) -> list:
    """The first grid column of every cell, as a browser lays the table out.

    `rows` is a list of rows, each a list of (colspan, rowspan) pairs in source order.
    The result has the same shape, holding column numbers from 0. A cell goes in the
    first column not taken by a cell spanning down from an earlier row. A span below 1
    counts as 1 (HTML's rowspan=0, "to the end of the section", is not modelled).
    Overlapping spans are not resolved: like a browser, the later cell just overlaps."""
    placed = []
    spanning: dict = {}               # column -> rows below this one it still takes
    for row in rows:
        started: dict = {}
        column = 0
        columns = []
        for colspan, rowspan in row:
            colspan, rowspan = max(int(colspan), 1), max(int(rowspan), 1)
            while spanning.get(column, 0) > 0:
                column += 1
            columns.append(column)
            if rowspan > 1:
                for c in range(column, column + colspan):
                    started[c] = rowspan - 1
            column += colspan
        placed.append(columns)
        spanning = {c: n - 1 for c, n in spanning.items() if n > 1}
        spanning.update(started)
    return placed
