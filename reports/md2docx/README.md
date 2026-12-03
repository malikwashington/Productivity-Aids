# md2docx

Converts a Markdown document to Word, for readers who will get a ZIP or an email attachment rather than the repository on GitHub. US Letter, Calibri, tables with shaded header rows and widths sized to their content.

```bash
cd reports/md2docx
npm install
node md2docx.js IN.md OUT.docx
```

To give every Markdown file in a repository a Word copy beside it:

```bash
git ls-files '*.md' | while read -r f; do node reports/md2docx/md2docx.js "$f" "${f%.md}.docx"; done
```

## What it reads

Headings (`#` is the document title; `####` and deeper become Heading 3), paragraphs, `-`/`*`/`+` and numbered lists nested up to three levels by two-space indents (each numbered list restarts at 1), block quotes, pipe tables with `<br>` line breaks and `\|` in cells, fenced code, inline code, bold, italic and links. A link to `http(s):` or `mailto:` stays a link. A relative link to another file in the repo keeps only its text, because the target does not travel with the Word file.

Anything else comes through as plain text: images, HTML other than `<br>` in a table cell, footnotes, task-list boxes, setext (underlined) headings, and line continuations that are not indented under a list item. Check the output when a document uses any of those.

## Tests

```bash
cd reports/md2docx && npm test
```

13 tests, run with Node 26. They build each document and read the paragraphs back out of `word/document.xml`, so they need `unzip` on the path.

Ported from a take-home write-up's build script. The port fixes cases where the original changed content without saying so: a numbered list straight after a paragraph was merged into the paragraph, a nested bullet was merged into its parent, `####` headings and `>` quotes were printed with their markers, a table row with more cells than the header lost the extra cells, and link targets were dropped. On the documents it was written for, the only difference in the text is a numbered list that is now a list.
