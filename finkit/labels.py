"""What a tagged figure is printed as, and which statement its table is.

An XBRL tag says what a number is meant to be; the printed row label says what
the filer actually showed. Filers reuse tags loosely (OperatingIncomeLoss on a
segment table's "Total segment profit", Revenues on a reconciliation), so a
metric is only trusted when its printed label and its table agree with the
tag. This module reads both from a finkit.ixbrl.Page:

- `normalise(label)`: lower case, curly apostrophe made straight, note
  references "(1)", "(a)", "(note 3)" and footnote digits glued to a word
  ("Revenue1") removed, everything but letters, "&" and "'" made a space.
- `is_generic(normalised)`: the label says nothing about the figure ("Total",
  "Balance at end of year", "December 31", blank). A generic row label falls
  back to the section heading above it, then to the column headings over it.
- `passes(rule, normalised)`: one accept regex matches and no reject regex does
  (finkit.metrics label rules).
- `places(page, ordinals)`: where each figure of one fact is printed in a
  table: row label, section heading, covering column headings.
- `statements_of(page, block)`: which primary statements a table is: "income",
  "balance_sheet", "cash_flow", from the us-gaap tags it holds and its caption.
- `check(definition, page, ordinals)`: the verdict for one fact against a
  metric's label and statement rules.

Input shape. `page` is a finkit.ixbrl.Page, or anything with the same
attributes: `page.blocks[i].kind` ("prose" or "table"); a prose block's
`words`; a table block's `rows`, each a list of cells with `words` (strings),
`figures` (ordinals), `colspan` and `column` (first grid column, so rowspans
are already accounted for); and `page.figures[ordinal]` with `name`
("us-gaap:Revenues") and `context` (None, or an object whose `members` is
empty for an undimensioned total). A cell's text is its words joined by one
space. A fact is the list of figure ordinals that print it (a filing may print
one fact in the statement and again in a note).

Traps:
- Tag co-occurrence only counts figures in table cells whose context has no
  members, and it matches the literal prefix "us-gaap:". A filing that binds
  the US GAAP namespace to another prefix is not recognised by tags; its
  caption can still classify it.
- A statement title counts only at the end of a caption, optionally followed
  by a complete period ("for the years ended December 31, 2025 and 2024") and,
  in prose, a unit note of up to 58 characters in brackets. Captions naming a
  reconciliation, supplemental schedule, segment information or selected
  figures are rejected even when they contain a statement title.
"""
from __future__ import annotations

import re
from typing import Dict, List, Sequence, Set, Tuple

__all__ = ["STATEMENTS", "normalise", "is_generic", "passes", "cell_text", "places",
           "statements_of", "check"]

STATEMENTS = ("income", "balance_sheet", "cash_flow")

_NOTE_REFERENCE = re.compile(r"\(\s*(?:note\s+\d+[a-z]?|\d+|[a-z])\s*\)")
_FOOTNOTE_DIGITS = re.compile(r"(?<=[^\W\d_])\d+\b")
_GENERIC_WORDS = frozenset(
    "total totals consolidated company companies worldwide combined reported gaap as the "
    "and of for at in amount amounts balance balances end ending period year quarter "
    "unaudited january february march april may june july august september october "
    "november december".split()
)


def normalise(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = _NOTE_REFERENCE.sub("", text)
    text = _FOOTNOTE_DIGITS.sub("", text)
    text = "".join(char if char.isalpha() or char in "&'" else " " for char in text)
    return " ".join(text.split())


def is_generic(normalised: str) -> bool:
    """True for a label made only of generic words, and for a blank one."""
    return all(word in _GENERIC_WORDS for word in normalised.split())


def passes(label_rule: dict, normalised: str) -> bool:
    return (
        bool(normalised)
        and any(re.search(pattern, normalised) for pattern in label_rule["accept"])
        and not any(re.search(pattern, normalised) for pattern in label_rule["reject"])
    )


def cell_text(cell) -> str:
    return " ".join(cell.words)


_HEADING_UNIT_PREFIXES = (
    "in millions", "in thousands", "in billions", "in u.s. dollars", "in dollars",
    "amounts in", "dollars in", "dollars and shares in", "shares in",
    "millions of", "thousands of", "billions of", "millions,", "thousands,", "billions,",
    "u.s. dollars", "$ in", "except per share",
)
_HEADING_DATE_PREFIX = re.compile(
    r"(?:(?:(?:for the|fiscal) )?years? ended|as of|"
    r"(?:three|six|nine|twelve) months ended)\b"
)
_HEADING_DATE = re.compile(
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
    r"(?: [0-9]{1,2})?|[0-9]{4}"
)
# How far above a figure's row a section heading is looked for.
_HEADING_REACH = 15


def _holds_letter(text: str) -> bool:
    return any(char.isalpha() for char in text)


def _is_heading_note(text: str) -> bool:
    """A units or dates note ("(in millions)", "Year ended", "2025"), not a heading."""
    caption = " ".join(text.lower().split())
    if caption.startswith("(") and caption.endswith(")"):
        depth = 0
        for index, char in enumerate(caption):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    return index == len(caption) - 1
    return bool(
        caption.startswith(_HEADING_UNIT_PREFIXES)
        or _HEADING_DATE_PREFIX.match(caption)
        or _HEADING_DATE.fullmatch(caption)
    )


_Grid = List[List[Tuple[int, str, int, int]]]     # per row: (position, text, start column, end column)


def _section_heading(grid: _Grid, row: int) -> str:
    """The nearest row above with one or two cells of words and no number."""
    for previous in range(row - 1, max(-1, row - _HEADING_REACH - 1), -1):
        texts = [text for _, text, _, _ in grid[previous] if text.strip()]
        if 1 <= len(texts) <= 2 and all(
            _holds_letter(text)
            and not any(char.isnumeric() for char in text)
            and not _is_heading_note(text)
            for text in texts
        ):
            return texts[0]
    return ""


def _grid(table) -> Tuple[_Grid, List[Tuple[str, int, int]]]:
    """Cells with their grid spans, and the column headings: cells with a
    letter in the rows above the table's first row that holds a figure."""
    grid = [
        [(position, cell_text(cell), cell.column, cell.column + cell.colspan)
         for position, cell in enumerate(row)]
        for row in table.rows
    ]
    first_tagged = next(
        (index for index, row in enumerate(table.rows) if any(cell.figures for cell in row)),
        len(table.rows),
    )
    headings = [
        (text, start, end)
        for cells in grid[:first_tagged]
        for _, text, start, end in cells if _holds_letter(text)
    ]
    return grid, headings


def _locations(page) -> Dict[int, Tuple[int, int, int]]:
    """Figure ordinal -> (block, row, position) for every figure in a table cell."""
    found = {}
    for block_index, block in enumerate(page.blocks):
        if block.kind != "table":
            continue
        for row_index, row in enumerate(block.rows):
            for position, cell in enumerate(row):
                for ordinal in cell.figures:
                    found.setdefault(ordinal, (block_index, row_index, position))
    return found


def places(page, ordinals: Sequence[int]) -> List[dict]:
    """One entry per figure of the fact that is printed in a table cell, in
    ordinal order. A figure in prose or hidden has no place.

    Each entry: ordinal, block, row, position (cell index in the row),
    row_label (the row's first cell with a letter, as printed), heading
    (section heading above, or ""), column_headings (headings whose span
    covers or touches the figure's cell)."""
    locations = _locations(page)
    grids: Dict[int, tuple] = {}
    result = []
    for ordinal in sorted(ordinals):
        if ordinal not in locations:
            continue
        block, row, position = locations[ordinal]
        if block not in grids:
            grids[block] = _grid(page.blocks[block])
        grid, column_headings = grids[block]
        cells = grid[row]
        _, _, start, end = cells[position]
        result.append({
            "ordinal": ordinal,
            "block": block,
            "row": row,
            "position": position,
            "row_label": next((text for _, text, _, _ in cells if _holds_letter(text)), ""),
            "heading": _section_heading(grid, row),
            # Ends are exclusive, so equal endpoints mean the spans are directly
            # beside each other; a heading one column off still counts.
            "column_headings": [
                text for text, left, right in column_headings if left <= end and start <= right
            ],
        })
    return result


_NET_INCOME_TAGS = {
    "NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic",
}
_INCOME_SUPPORT_TAGS = {
    "IncomeTaxExpenseBenefit",
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "RevenuesNetOfInterestExpense",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxes",
}
_EPS_TAGS = {"EarningsPerShareBasic", "EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"}
_LIABILITY_TAGS = {"Liabilities", "LiabilitiesAndStockholdersEquity"}
_CASH_FLOW_TOTALS = {
    "NetCashProvidedByUsedInOperatingActivities",
    "NetCashProvidedByUsedInInvestingActivities",
    "NetCashProvidedByUsedInFinancingActivities",
}
_STATEMENT_TITLES = {
    "income": re.compile(r"\bstatements? of (?:income|operations|earnings|profit and loss)$", re.I),
    "balance_sheet": re.compile(r"\b(?:balance sheets?|statements? of financial position)$", re.I),
    "cash_flow": re.compile(r"\bstatements? of cash flows?$", re.I),
}
_TRAILING_UNIT_NOTE = re.compile(r"\s*\([^()]{0,58}\)$")
_CAPTION_QUALIFIER = re.compile(r"\b(?:reconciliation|supplemental)\b", re.I)
_PERIOD_CAPTION_SUBJECT = re.compile(r"\b(?:segment information|selected figures)\b", re.I)
_CAPTION_DATE = (
    r"(?:(?:january|february|march|april|may|june|july|august|september|october|november|december)"
    r" [0-9]{1,2}|[0-9]+(?:-[0-9]{2}-[0-9]{2})?)"
)
_TRAILING_PERIOD = re.compile(
    r" for the (?:fiscal )?(?:years?|quarters?|periods?|(?:three|six|nine|twelve|[0-9]+) months)"
    rf" ended {_CAPTION_DATE}(?:(?:, (?:and )?| and | ){_CAPTION_DATE})*,?$",
    re.I,
)
# The prose caption is looked for this many blocks before the table.
_CAPTION_REACH = 3
# The title is looked for in this many rows at the top of the table.
_CAPTION_ROWS = 3


def _caption_title(caption: str, *, prose: bool = False) -> str:
    """The caption with a trailing period removed, ready for a `$`-anchored
    title match, or "" for a caption that must not classify a table. Only
    prose also drops a trailing unit note when no period follows the title."""
    if _CAPTION_QUALIFIER.search(caption):
        return ""
    without_note = _TRAILING_UNIT_NOTE.sub("", caption.rstrip())
    title = " ".join(without_note.split())
    period = _TRAILING_PERIOD.search(title)
    if period:
        prefix = title[:period.start()]
        if _PERIOD_CAPTION_SUBJECT.search(prefix):
            return ""
        return prefix
    return title if prose else " ".join(caption.split())


def statements_of(page, block: int) -> Set[str]:
    """The primary statements table `block` is, by tags and by caption.

    By tags: income needs a net income tag, a revenue, tax or pre-tax tag, and
    an EPS tag; balance sheet needs Assets and a liabilities total; cash flow
    needs two of the three activity totals. By caption: the last prose run
    within three blocks before the table, and each of the table's first three
    rows read as one line."""
    table = page.blocks[block]
    tags = set()
    for row in table.rows:
        for cell in row:
            for ordinal in cell.figures:
                figure = page.figures[ordinal]
                if figure.context is None or figure.context.members:
                    continue
                if figure.name.startswith("us-gaap:"):
                    tags.add(figure.name[len("us-gaap:"):])
    statements = set()
    if tags & _NET_INCOME_TAGS and tags & _INCOME_SUPPORT_TAGS and tags & _EPS_TAGS:
        statements.add("income")
    if "Assets" in tags and tags & _LIABILITY_TAGS:
        statements.add("balance_sheet")
    if len(tags & _CASH_FLOW_TOTALS) >= 2:
        statements.add("cash_flow")

    captions = []
    for previous in range(block - 1, max(-1, block - _CAPTION_REACH - 1), -1):
        if page.blocks[previous].kind == "prose":
            captions.append(_caption_title(" ".join(page.blocks[previous].words), prose=True))
            break
    captions.extend(
        _caption_title(" ".join(cell_text(cell) for cell in row))
        for row in table.rows[:_CAPTION_ROWS] if row
    )
    statements.update(
        statement for statement, title in _STATEMENT_TITLES.items()
        if any(title.search(caption) for caption in captions)
    )
    return statements


def _verdict(cause=None, label=None, ordinal=None) -> dict:
    if label is not None:
        label = " ".join(label.split()).replace('"', "'")
        if len(label) > 80:
            label = label[:79] + "…"
    return {"ok": cause is None, "cause": cause, "label": label, "ordinal": ordinal}


def _passing_label(rule: dict, place: dict, row_label: str):
    if not is_generic(row_label):
        return place["row_label"] if passes(rule, row_label) else None
    for heading in (place["heading"], *place["column_headings"]):
        if passes(rule, normalise(heading)):
            if row_label:
                return f'{heading.rstrip().removesuffix(":")}: {place["row_label"]}'
            return heading
    return None


def check(definition: dict, page, ordinals: Sequence[int]) -> dict:
    """Whether one fact, printed at `ordinals`, may answer a metric.

    Returns {"ok", "cause", "label", "ordinal"}: cause is None, "label
    mismatch", "not in statement" or "no printed label"; label is the printed
    label that decided (whitespace collapsed, double quotes made single, cut
    to 80 characters); ordinal is the figure that passed. A definition with no
    label rule always passes.

    The first place that passes decides. A blank row label inside one of the
    metric's statements passes as "(no row label)": an unlabelled line in the
    statement itself is the statement's own figure."""
    if "label" not in definition:
        return _verdict()

    rule = definition["label"]
    found = [(place, normalise(place["row_label"])) for place in places(page, ordinals)]
    if definition.get("label_strict"):
        for place, row_label in found:
            if any(re.search(pattern, row_label) for pattern in rule["reject"]):
                return _verdict("label mismatch", place["row_label"])

    required = definition.get("statement_required", False)
    statements = set(definition.get("statements", ()))
    primary: Dict[int, bool] = {}
    first_mismatch = first_passing = None
    for place, row_label in found:
        label = _passing_label(rule, place, row_label)
        if label is None and row_label:
            if first_mismatch is None:
                first_mismatch = place["row_label"]
            continue
        if label is not None and not required:
            return _verdict(label=label, ordinal=place["ordinal"])

        block = place["block"]
        if statements and block not in primary:
            primary[block] = bool(statements & statements_of(page, block))
        if primary.get(block):
            return _verdict(label=label or "(no row label)", ordinal=place["ordinal"])
        if first_passing is None:
            first_passing = label

    if first_passing is not None:
        return _verdict("not in statement", first_passing)
    if first_mismatch is not None:
        return _verdict("label mismatch", first_mismatch)
    return _verdict("no printed label")
