// Convert a Markdown document to Word, for readers who get a ZIP or an email and not
// GitHub. Covers headings, paragraphs, bullet and numbered lists (nested two levels),
// block quotes, pipe tables (with <br> line breaks in cells), fenced code, inline code,
// bold, italic and links. Anything else comes through as plain text.
//
//   node md2docx.js IN.md OUT.docx

const fs = require("fs");
const {
  AlignmentType, BorderStyle, Document, ExternalHyperlink, HeadingLevel, LevelFormat, Packer,
  Paragraph, ShadingType, Table, TableCell, TableRow, TextRun, WidthType,
} = require("docx");

const PAGE_WIDTH = 12240, MARGIN = 1080;            // US Letter, 0.75 in margins
const TEXT_WIDTH = PAGE_WIDTH - 2 * MARGIN;          // 10,080 DXA
const BODY = "Calibri", CODE = "Consolas";
const MAX_LEVEL = 2;

const FENCE = /^ {0,3}(```|~~~)/;
const HEADING = /^(#{1,6}) +(.*?)\s*#*\s*$/;
const LIST_ITEM = /^( *)([-*+]|\d{1,9}[.)]) +(.*)$/;
const QUOTE = /^ {0,3}> ?(.*)$/;
const TABLE_ROW = /^\s*\|/;

const isBlockStart = (line) =>
  FENCE.test(line) || HEADING.test(line) || LIST_ITEM.test(line) || QUOTE.test(line) || TABLE_ROW.test(line);

// Inline Markdown to runs: `code`, **bold**, *italic*, [text](url). A link to a web or
// mail address becomes a hyperlink; a relative link (another file in the repo) means
// nothing in a Word file, so only its text is kept.
function runs(text, base = {}) {
  const out = [];
  const pattern = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*\s][^*]*\*|\[[^\]]+\]\([^)]+\))/g;
  let last = 0, m;
  while ((m = pattern.exec(text))) {
    if (m.index > last) out.push(new TextRun({ text: text.slice(last, m.index), ...base }));
    const t = m[0];
    if (t.startsWith("`")) {
      out.push(new TextRun({ text: t.slice(1, -1), font: CODE, size: 19, ...strip(base, "font") }));
    } else if (t.startsWith("**")) {
      out.push(...runs(t.slice(2, -2), { ...base, bold: true }));
    } else if (t.startsWith("[")) {
      const split = t.indexOf("](");
      const label = t.slice(1, split), target = t.slice(split + 2, -1).trim().replace(/^<|>$/g, "");
      if (/^(https?:|mailto:)/i.test(target)) {
        out.push(new ExternalHyperlink({
          link: target,
          children: runs(label, { ...base, color: "0563C1", underline: {} }),
        }));
      } else {
        out.push(...runs(label, base));
      }
    } else {
      out.push(...runs(t.slice(1, -1), { ...base, italics: true }));
    }
    last = m.index + t.length;
  }
  if (last < text.length) out.push(new TextRun({ text: text.slice(last), ...base }));
  return out;
}

function strip(obj, key) {
  const copy = { ...obj };
  delete copy[key];
  return copy;
}

function splitRow(line) {
  // \| inside a cell is a literal pipe, not a column break.
  return line.trim().replace(/^\|/, "").replace(/(?<!\\)\|$/, "").split(/(?<!\\)\|/)
    .map((c) => c.trim().replace(/\\\|/g, "|"));
}

// Column widths in proportion to each column's longest line, so a short "Flag" column
// does not take a third of the page. Each column is at least wide enough for its longest
// word (up to 14 characters) so a heading such as "Requirement" is not broken mid-word,
// unless the table has so many columns that the minimums alone overflow the page; then
// every column is scaled down alike.
function columnWidths(rows, columns) {
  const cell = (r, i) => (r[i] || "").replace(/<br>/g, "\n");
  const longest = [...Array(columns).keys()].map((i) =>
    Math.min(90, Math.max(4, ...rows.map((r) => Math.max(...cell(r, i).split("\n").map((s) => s.length))))));
  const minimum = [...Array(columns).keys()].map((i) => Math.max(1000, 230 + 120 * Math.min(14,
    Math.max(0, ...rows.map((r) => Math.max(0, ...cell(r, i).split(/\s+/).map((w) => w.length)))))));
  const minTotal = minimum.reduce((a, b) => a + b, 0);
  if (minTotal >= TEXT_WIDTH) return fitExactly(minimum.map((w) => (w * TEXT_WIDTH) / minTotal));
  const total = longest.reduce((a, b) => a + b, 0);
  const widths = longest.map((n, i) => Math.max(minimum[i], (TEXT_WIDTH * n) / total));
  // Raising short columns to their minimum overshoots the page; take the excess from the
  // columns above their minimum, in proportion to their slack.
  const over = widths.reduce((a, b) => a + b, 0) - TEXT_WIDTH;
  const slack = widths.map((w, i) => w - minimum[i]);
  const slackTotal = slack.reduce((a, b) => a + b, 0);
  return fitExactly(widths.map((w, i) => w - (slackTotal > 0 ? (over * slack[i]) / slackTotal : 0)));
}

// Whole DXA that add up to the text width exactly.
function fitExactly(widths) {
  const rounded = widths.map(Math.floor);
  rounded[rounded.indexOf(Math.max(...rounded))] += TEXT_WIDTH - rounded.reduce((a, b) => a + b, 0);
  return rounded;
}

function table(lines) {
  const rows = lines.filter((l, i) => !(i === 1 && /^\s*\|?[\s:|-]+\|?\s*$/.test(l))).map(splitRow);
  // A row with more cells than the header widens the table rather than losing the cell.
  const columns = Math.max(...rows.map((r) => r.length));
  const widths = columnWidths(rows, columns);
  const border = { style: BorderStyle.SINGLE, size: 4, color: "BFBFBF" };
  const borders = { top: border, bottom: border, left: border, right: border };
  return new Table({
    width: { size: TEXT_WIDTH, type: WidthType.DXA },
    columnWidths: widths,
    rows: rows.map((cells, r) => new TableRow({
      tableHeader: r === 0,
      cantSplit: true,
      children: widths.map((w, i) => new TableCell({
        width: { size: w, type: WidthType.DXA },
        borders,
        margins: { top: 60, bottom: 60, left: 100, right: 100 },
        shading: r === 0 ? { type: ShadingType.CLEAR, color: "auto", fill: "E7E6E6" } : undefined,
        children: (cells[i] || "").split("<br>").map((part) => new Paragraph({
          spacing: { after: 0 },
          children: runs(part, { size: 19, ...(r === 0 ? { bold: true } : {}) }),
        })),
      })),
    })),
  });
}

function codeBlock(lines) {
  return lines.map((line, i) => new Paragraph({
    shading: { type: ShadingType.CLEAR, color: "auto", fill: "F2F2F2" },
    spacing: { before: i === 0 ? 60 : 0, after: i === lines.length - 1 ? 160 : 0 },
    indent: { left: 120, right: 120 },
    children: [new TextRun({ text: line || " ", font: CODE, size: 18 })],
  }));
}

const HEADINGS = [HeadingLevel.TITLE, HeadingLevel.HEADING_1, HeadingLevel.HEADING_2, HeadingLevel.HEADING_3];

function convert(markdown) {
  const lines = markdown.replace(/\r\n?/g, "\n").split("\n");
  const blocks = [];
  // Each numbered list restarts at 1: Word continues a numbering instance across the
  // whole document unless each list gets its own.
  let numberedList = 0, inNumberedList = false;
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const item = LIST_ITEM.exec(line);
    if (!item) inNumberedList = inNumberedList && !line.trim() ? inNumberedList : false;
    if (FENCE.test(line)) {
      const fence = FENCE.exec(line)[1];
      const body = [];
      for (i++; i < lines.length && !lines[i].trimStart().startsWith(fence); i++) body.push(lines[i]);
      i++;
      blocks.push(...codeBlock(body));
    } else if (HEADING.test(line)) {
      const [, hashes, text] = HEADING.exec(line);
      blocks.push(new Paragraph({ heading: HEADINGS[Math.min(hashes.length, 4) - 1], children: runs(text) }));
      i++;
    } else if (TABLE_ROW.test(line)) {
      const rows = [];
      for (; i < lines.length && TABLE_ROW.test(lines[i]); i++) rows.push(lines[i]);
      blocks.push(table(rows), new Paragraph({ spacing: { after: 60 }, children: [] }));
    } else if (item) {
      const [, indent, marker, first] = item;
      const level = Math.min(Math.floor(indent.length / 2), MAX_LEVEL);
      const numbered = /\d/.test(marker);
      if (numbered && !inNumberedList) numberedList++;
      if (numbered) inNumberedList = true;
      else if (level === 0) inNumberedList = false;
      // Continuation lines are indented past the marker and start no block of their own.
      const contentIndent = indent.length + marker.length + 1;
      let text = first;
      for (i++; i < lines.length && lines[i].trim() && !isBlockStart(lines[i])
             && lines[i].length - lines[i].trimStart().length >= Math.min(contentIndent, 2); i++) {
        text += " " + lines[i].trim();
      }
      blocks.push(new Paragraph({
        numbering: numbered
          ? { reference: "numbers", level, instance: numberedList }
          : { reference: "bullets", level },
        children: runs(text),
      }));
    } else if (QUOTE.test(line)) {
      const quoted = [];
      for (; i < lines.length && QUOTE.test(lines[i]); i++) quoted.push(QUOTE.exec(lines[i])[1].trim());
      blocks.push(new Paragraph({
        indent: { left: 360 },
        border: { left: { style: BorderStyle.SINGLE, size: 12, color: "BFBFBF", space: 8 } },
        children: runs(quoted.filter(Boolean).join(" "), { color: "595959" }),
      }));
    } else if (!line.trim()) {
      i++;
    } else {
      let text = line.trim();
      for (i++; i < lines.length && lines[i].trim() && !isBlockStart(lines[i]); i++) text += " " + lines[i].trim();
      blocks.push(new Paragraph({ children: runs(text) }));
    }
  }
  return blocks;
}

const heading = (size, before) => ({
  run: { font: BODY, size, bold: true, color: "1F3864" },
  paragraph: { spacing: { before, after: 120 }, keepNext: true },
});

const listLevels = (format, text) => [...Array(MAX_LEVEL + 1).keys()].map((level) => ({
  level, format, text: text(level), alignment: AlignmentType.LEFT,
  style: { paragraph: { indent: { left: 360 * (level + 1), hanging: 260 } } },
}));

function build(markdown) {
  return new Document({
    styles: {
      default: { document: { run: { font: BODY, size: 22 }, paragraph: { spacing: { after: 140, line: 276 } } } },
      paragraphStyles: [
        { id: "Title", name: "Title", basedOn: "Normal", next: "Normal", ...heading(40, 0) },
        { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", ...heading(30, 320) },
        { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", ...heading(25, 240) },
        { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", ...heading(22, 200) },
      ],
    },
    numbering: {
      config: [
        { reference: "bullets", levels: listLevels(LevelFormat.BULLET, (l) => ["•", "◦", "▪"][l]) },
        { reference: "numbers", levels: listLevels(LevelFormat.DECIMAL, (l) => `%${l + 1}.`) },
      ],
    },
    sections: [{
      properties: { page: { size: { width: PAGE_WIDTH, height: 15840 },
                            margin: { top: MARGIN, bottom: MARGIN, left: MARGIN, right: MARGIN } } },
      children: convert(markdown),
    }],
  });
}

module.exports = { build, convert, columnWidths, splitRow, TEXT_WIDTH };

if (require.main === module) {
  const [input, output] = process.argv.slice(2);
  if (!input || !output) {
    console.error("usage: node md2docx.js IN.md OUT.docx");
    process.exit(2);
  }
  Packer.toBuffer(build(fs.readFileSync(input, "utf8")))
    .then((buffer) => fs.writeFileSync(output, buffer))
    .catch((err) => { console.error(err.message); process.exit(1); });
}
