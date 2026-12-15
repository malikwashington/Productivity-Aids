"""Render a markdown table that also reads as a table in plain text.

Columns are padded to fixed widths, every row fits in 80 characters, and long
cells are word-wrapped onto continuation rows. Generate tables with this
rather than hand-padding them.

    from mdtable import table
    print(table(["Key", "Value"], [["a", "long text ..."]], [20, 50]))
"""
import textwrap


def table(headers, rows, widths):
    budget = 80 - 4 - 3 * (len(widths) - 1)
    if sum(widths) > budget:
        raise ValueError(f"column widths sum to {sum(widths)}, max {budget} for {len(widths)} columns")

    def wrap(cell, w):
        lines = []
        for para in str(cell).split('\n'):
            lines.extend(textwrap.wrap(para, w, break_long_words=True,
                                       break_on_hyphens=False) or [''])
        return lines

    def line(cells):
        return '| ' + ' | '.join(c.ljust(w) for c, w in zip(cells, widths)) + ' |'

    out = [line(headers), '|' + '|'.join('-' * (w + 2) for w in widths) + '|']
    for row in rows:
        cols = [wrap(c, w) for c, w in zip(row, widths)]
        for i in range(max(len(c) for c in cols)):
            out.append(line([c[i] if i < len(c) else '' for c in cols]))
    text = '\n'.join(out)
    if any(len(l) > 80 for l in out):
        raise ValueError(f"a row is {max(len(l) for l in out)} characters, more than 80")
    return text


if __name__ == "__main__":
    import csv
    import sys
    if len(sys.argv) < 3:
        sys.exit("usage: mdtable.py <file.csv> <width,width,...>")
    with open(sys.argv[1], newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    print(table(rows[0], rows[1:], [int(w) for w in sys.argv[2].split(",")]))
