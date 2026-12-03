const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const { Packer } = require("docx");
const { build, columnWidths, splitRow, TEXT_WIDTH } = require("../md2docx.js");

// The document's paragraphs as text, with the style or numbering each one carries.
async function paragraphs(markdown) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "md2docx-"));
  try {
    const file = path.join(dir, "out.docx");
    fs.writeFileSync(file, await Packer.toBuffer(build(markdown)));
    const xml = execFileSync("unzip", ["-p", file, "word/document.xml"], { encoding: "utf8" });
    return [...xml.matchAll(/<w:p[ >][\s\S]*?<\/w:p>/g)].map(([p]) => ({
      text: [...p.matchAll(/<w:t[^>]*>([^<]*)<\/w:t>/g)].map((m) => m[1]).join(""),
      style: (/<w:pStyle w:val="([^"]+)"/.exec(p) || [])[1],
      level: (/<w:ilvl w:val="(\d+)"/.exec(p) || [])[1],
      numId: (/<w:numId w:val="(\d+)"/.exec(p) || [])[1],
      hyperlink: /<w:hyperlink /.test(p),
    })).filter((p) => p.text);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

const texts = async (md) => (await paragraphs(md)).map((p) => p.text);

test("a numbered list after a paragraph is a list, not part of the paragraph", async () => {
  const ps = await paragraphs("Steps:\n1. first\n2. second\n");
  assert.deepEqual(ps.map((p) => p.text), ["Steps:", "first", "second"]);
  assert.ok(ps[1].numId && ps[1].numId === ps[2].numId);
});

test("two numbered lists get separate numbering, so the second restarts at 1", async () => {
  const ps = await paragraphs("1. a\n2. b\n\nBetween.\n\n1. c\n");
  assert.notEqual(ps[0].numId, ps[3].numId);
  assert.equal(ps[0].numId, ps[1].numId);
});

test("a nested bullet is its own item one level down", async () => {
  const ps = await paragraphs("- outer\n  - inner\n- next\n");
  assert.deepEqual(ps.map((p) => [p.text, p.level]), [["outer", "0"], ["inner", "1"], ["next", "0"]]);
});

test("an indented continuation line joins its list item", async () => {
  assert.deepEqual(await texts("- one\n  more of one\n- two\n"), ["one more of one", "two"]);
});

test("headings deeper than ### become Heading 3", async () => {
  const ps = await paragraphs("# T\n## A\n### B\n#### C\n###### D\n");
  assert.deepEqual(ps.map((p) => p.style), ["Title", "Heading1", "Heading2", "Heading3", "Heading3"]);
  assert.deepEqual(ps.map((p) => p.text), ["T", "A", "B", "C", "D"]);
});

test("a block quote loses its marker", async () => {
  assert.deepEqual(await texts("> quoted\n> on two lines\n\nAfter.\n"), ["quoted on two lines", "After."]);
});

test("a table row with more cells than the header keeps every cell", async () => {
  assert.deepEqual(await texts("| A | B |\n|---|---|\n| 1 | 2 | 3 |\n"), ["A", "B", "1", "2", "3"]);
});

test("an escaped pipe is a character in the cell", () => {
  assert.deepEqual(splitRow("| a \\| b | c |"), ["a | b", "c"]);
});

test("a web link stays a link; a relative link keeps only its text", async () => {
  const ps = await paragraphs("See [site](https://example.com) and [file](docs/a.md).\n");
  assert.equal(ps[0].text, "See site and file.");
  assert.ok(ps[0].hyperlink);
  const xml = await paragraphs("[file](docs/a.md)\n");
  assert.equal(xml[0].hyperlink, false);
});

test("fenced code keeps its lines, including Markdown-looking ones", async () => {
  assert.deepEqual(await texts("```\n# not a heading\n- not a bullet\n```\n"), ["# not a heading", "- not a bullet"]);
});

test("column widths fill the text width exactly and none is negative", () => {
  for (const columns of [1, 3, 8, 14]) {
    const header = [...Array(columns).keys()].map((i) => `Requirement${i}`);
    const widths = columnWidths([header, header.map(() => "x")], columns);
    assert.equal(widths.reduce((a, b) => a + b, 0), TEXT_WIDTH, `${columns} columns`);
    assert.ok(widths.every((w) => w > 0), `${columns} columns: ${widths}`);
  }
});

test("a short column is not given a third of the page", () => {
  const rows = [["Flag", "Meaning"], ["--x", "a long explanation ".repeat(5)]];
  const [flag, meaning] = columnWidths(rows, 2);
  assert.ok(flag < meaning / 3, `${flag} vs ${meaning}`);
});

test("the command line refuses missing arguments with a usage line", () => {
  const script = path.join(__dirname, "..", "md2docx.js");
  assert.throws(() => execFileSync("node", [script], { stdio: "pipe" }), (err) => {
    assert.equal(err.status, 2);
    assert.match(err.stderr.toString(), /usage: node md2docx.js IN.md OUT.docx/);
    return true;
  });
});
