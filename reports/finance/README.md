# Finance report generator

The root-cause report generator (`../root-cause/`) with two additions for client-facing financial briefs: a theme can carry an inline SVG logo, and headings can use their own font. `sample-model.json` is a peer benchmark (EBITDA margins of six restaurant companies, fiscal 2023 to 2025) built from tagged figures in their SEC annual reports, so you can see the layout with real numbers. Its banner says the calculation was a first pass and not reviewed; treat it as a layout sample, not analysis.

You author a JSON **model** (the content), keep a JSON **theme** (brand, fonts, colours), and the generator turns the two into one self-contained `report.html`. Fix the model and re-render; never edit the HTML.

`themes/logo-example.json` shows the new keys with a placeholder logo. Run `npm install` once to fetch the one dependency, `marked`.

## Running it

```
node rca-report-generator.js <model.json> [output.html] [--theme <theme.json>] [--open]
```

- `output.html` defaults to `report.html` beside the model.
- `--theme` defaults to `theme.json` beside the script; if that file is absent the built-in
  default theme is used.
- `--open` launches the result in the OS default browser.

Try it: `node rca-report-generator.js sample-model.json sample-report.html --open`
(or `npm run sample`).

Programmatic use:

```js
const {render, generateHTML, loadTheme} = require('./rca-report-generator');

render({modelPath: 'model.json', outPath: 'report.html', themePath: 'theme.json'});
// or
const html = generateHTML(modelObject, loadTheme('theme.json'));
```

Exit codes: 0 ok · 1 bad arguments or missing `workspace.toolName` · 2 file not found ·
3 JSON did not parse · 4 generation failed · 5 active content survived neutralisation (nothing written).

## Theme (`theme.json`)

Every value is substituted into the stylesheet at render time, so the output carries plain hex
literals (no CSS custom properties). Any key you omit falls back to the built-in default.
Values must be strings and may not contain `{ } < > ;`.

### Brand and fonts — change these to re-skin

| Key | Used for |
|---|---|
| `brand.name` | Prefix of the nav logo and the footer line (`<name> <toolName> — <reportLabel>`). May be empty. |
| `brand.reportLabel` | Suffix of the nav logo, the `<title>`, and the footer line. |
| `brand.logoSvg` | Optional inline SVG (must start with `<svg`) shown in the nav bar in place of `brand.name`. It is markup, so it is exempt from the character rule above; instead it goes through an SVG allowlist (shapes, paths, text, gradients and their presentation attributes). Scripts, event handlers, links, images, `foreignObject`, animation and `url()` references outside the SVG are dropped. |
| `brand.logoHeight` | Height of that logo, as a CSS length. Default `20px`. |
| `fonts.body`, `fonts.mono` | Page text; `<pre>` and inline `<code>`. |
| `fonts.heading` | h1 to h3. Falls back to `fonts.body`. |

| Colour | Used for |
|---|---|
| `colors.primary` | Nav bar, h1/h2, table headers, box borders, labels, inline code text |
| `colors.primaryDark` | h3 |
| `colors.accent` | h2 underline, flow arrows, flow-box layer label, `<details>` chevron |
| `colors.navLink`, `colors.navText` | Nav links; nav logo text |
| `colors.pageBg`, `colors.surface`, `colors.surfaceTint` | Page background; section cards; hover rows, meta cards, flow boxes, action cards, `<details>` summaries |
| `colors.border`, `colors.rowBorder` | Card/`<details>` borders and the dashed separator; table row lines |
| `colors.text`, `colors.muted`, `colors.detail` | Body text; meta line, file refs, footer; flow-box detail text |
| `colors.inlineCodeBg`, `colors.highlight`, `colors.neutralTint`, `colors.shadow` | Inline `<code>` background; `.hl-row` rows; the `❌` coverage tint; section drop shadow |

### Severity tones — the colour conventions

`tones` carries the four semantic colours. Each has `fg` (solid: badges, left borders),
`bg` (strong tint: verdict boxes, notices, bug/fix rows, coverage cells) and `soft` (faint
tint: action cards, flow boxes). `amber.label` is the darker amber used for text on a soft
amber background.

| Tone | Default fg / bg / soft | Means |
|---|---|---|
| `green` | `#28a745` / `#d4edda` / `#f0fff4` | verified, fixed, no issue |
| `amber` | `#e6a817` / `#fff3cd` / `#fffbf0` | partial, caution, P2, default for an untoned notice or verdict |
| `red` | `#dc3545` / `#f8d7da` / `#fff5f5` | defect, blocked, P1 |
| `blue` | `#0d6efd` / `#cce5ff` / `#f0f4ff` | informational, open question, P3, application layer |

Where each rule is applied:

| Element | Driven by | Colour |
|---|---|---|
| Verdict box | `verdict.tone` (default amber) | `tones.<tone>.bg`, `fg` left border |
| Notice block | `notice.tone` (default amber) | `tones.<tone>.bg`, `fg` border |
| Badge | `badge.tone`, or `priority` p1/p2/p3 → red/amber/blue | `tones.<tone>.fg` |
| Coverage **Status** cell | leading glyph, via `coverageGlyphs` | `tones.<tone>.bg`; `neutral` → `colors.neutralTint`; blue is also bold |
| Table row `bug: true` / `fix: true` / `highlight: true` | row flag | `tones.red.bg` / `tones.green.bg` / `colors.highlight` |
| Action card `.p1/.p2/.p3` | `priority` | `tones.<red|amber|blue>.soft`, `fg` border |
| Flow box `kind` bug / ext / db / app | `kind` | red / amber / green / blue `soft`, `fg` border |
| Access-required rows | always | `tones.red.bg` |

`coverageGlyphs` maps a glyph found anywhere in the Status cell to a tone name
(`green`, `amber`, `red`, `blue`, or `neutral`). Default:
`✅` green · `⚠` amber · `❌` neutral · `🔴` red · `⛔` red · `❓` blue.
`🔴` and `⛔` share red on purpose; they stay distinct in the label text.

The severity tones live in the same file as the brand colours so a theme is one file, but
they are a convention readers rely on — change `tones` only if the whole convention is
changing, not as part of a re-skin.

### Code block palette

`code` colours the dark `<pre>` blocks: `bg`, `fg`, `hl` / `hl2` (highlighted-line
backgrounds), and the syntax span colours `kw fn str cm num var dec`. The spans themselves are
written in the model (see Code Analysis below).

## Model (`model.json`)

One JSON object. **Only `workspace.toolName` is required.** Every content section renders when
its key is present and non-empty and is skipped otherwise; the nav is built from the sections
that rendered. Sections appear in the fixed order below; `sections[]` follow them.

Conventions used throughout:

- A field ending in `Md` is markdown (rendered with `marked`); `body` is accepted wherever
  `bodyMd` is listed, `intro` for `introMd`, `note` for `noteMd`.
- A **table spec** is `{columns: [...], rows: [...]}`. A row is an array of cells; or
  `{cells: [...], rowClass}` with the shorthands `bug: true`, `fix: true`, `highlight: true`;
  or a plain object keyed by column name. Cells are inline markdown.
- A **notice** is a string, or `{tone, title, text}`.
- A **badge** is a string, or `{text, tone}` / `{text, priority}`.
- Plain text fields are HTML-escaped for you; do not pre-escape.

| Key | Section | Shape |
|---|---|---|
| `workspace` | header, footer, nav | `{toolName, databases?: [{engine, name}], environment?, dbUser?}`. `{dbEngine, dbName}` is accepted as one-database shorthand. The footer DB line appears only when `databases` is non-empty. |
| `meta` | header | `{title, generated, analyst?, dbValidated?, banner?: notice, cards: [{label, value}] or [{label, badge}], sourceRevision?}`. `dbValidated: true` prints a green "DB Validated" badge, `false` an amber "DB Validation Incomplete"; absent prints none. `sourceRevision` is `{<label>: {head: 40-hex or null, dirty: integer or null}, …}` and prints "cited against <label> <sha7>, …; dirty files: n". |
| `verdict` | Executive Summary | `{tone, title, bodyMd, findings: [string], dbValidationStatus?}`. Findings render as a numbered list. |
| `coverage` | Verification Coverage | `{columns?, rows, notice?}` or a bare rows array. A row is `{layer, status, evidence}` or an array. Default columns `Layer | Status | Evidence`; the column whose name contains "status" is tinted by glyph. |
| `architecture` | System Architecture | `{introMd, cards: [{label, bodyMd}], keyInsight?: notice, ddl: [{label, fileRef, code, escape?}]}`. Cards render in two columns. DDL code is escaped by default. |
| `flow` | End-to-End Data Flow | `{boxes: [{layer, name, detail, kind}], notice?}` or a bare boxes array. `kind` is `app`, `ext`, `db`, `bug`, or omitted. Boxes render left to right joined by arrows. |
| `lineage` | Lineage | `[{table, writers: [string or {name}], evidence}]`. Table `Table | Writers | Evidence`; `evidence` is free text saying how the writer was established (e.g. "lineage metadata", "DDL file", "job name only"). Every cell is plain text. |
| `rootCause` | Root Cause Detail | `{bodyMd, table?, subsections: [{heading, bodyMd, table?, notice?}], notices: [notice]}`. |
| `blastRadius` | Blast Radius | `{introMd, keyColumn, totalAffected, rows: [{key, detail}], consumers: [{surface, kind, path, lines}], recheck?: {rows: {verdict, reason}, consumers: {verdict, reason}}}`. Rendered only when `rows` or `consumers` is non-empty. |
| `codeAnalysis` | Code Analysis | `[{label, fileRef, code, noteMd, escape?}]` or `{blocks: [...]}`. **`code` is raw by default** so you can write `<span class="kw">`, `fn`, `str`, `cm`, `num`, `var`, `dec` spans and wrap a line in `<span class="hl">` / `hl2` to highlight it. Pass `escape: true` for captured text that must stay literal. |
| `dbEvidence` | DB Evidence | `[{title, badge?, introMd, query, result: tableSpec, rowCount?, notice?, open?}]` or `{items: [...]}`. Each item is a collapsible `<details>`, open unless `open: false`. `query` is always escaped. |
| `sttMapping` | Source-to-Target Mapping | `{introMd, columns?, rows, notice?}` or a bare rows array. Default columns `Layer | Source | Target | Transformation | Bug`. |
| `actions` | Recommended Actions | `{cards: [{title, priority, bodyMd, before?, after?, escape?}], summary?: tableSpec}` or a bare cards array. `priority` is `p1`, `p2` or `p3`; `before`/`after` render as a side-by-side diff; `summary` renders under "Fix Priority Summary". |
| `openQuestions` | Open Questions & Access | `[string or {question}]` — bulleted list. |
| `accessRequired` | Open Questions & Access | `[{object, status?, grantNeeded?}]` — red-row table `Object | Status | GRANT needed`; `status` defaults to "🔴 BLOCKED". Shares the section with `openQuestions`. |
| `sections` | appended, one each | `[{id, heading, bodyMd, table?, code?: [{label, fileRef, code, escape?}], notices?: [notice]}]`. For anything the built-in set lacks. `id` becomes the anchor and nav href, `heading` the h2 and nav label. |
| `footerNote` | footer | Plain text. Defaults to "All DB queries were SELECT-only. No data modified."; pass `null` to omit the line. |
| `footerExtraMd` | footer | Markdown appended after the footer line. |

`sample-model.json` uses the header cards, verdict, findings and appended `sections` with tables, which is what a financial brief mostly needs. `../root-cause/sample-model.json` exercises every key above with placeholder content.

## Safety: model text goes through an allowlist

Markdown and raw code blocks may contain HTML (that is what lets the syntax spans and simple
formatting work), so the generator rebuilds model-derived markup from an allowlist in
`safe-html.js` instead of copying it through:

- Markdown keeps common text, list, table and link elements (`p`, `em`, `code`, `table`, `a`,
  `img`, `details`, ...) with a few attributes each (`class`, `title`, `href`, `src`, `align`, ...).
  Raw code blocks keep only `span` (the `kw`/`fn`/`str`/... classes) and simple emphasis.
- Every kept attribute is decoded and written back quoted and escaped; `on*` handlers and
  `style` are never kept. `href`/`src` are kept only when relative or `http(s)`, `mailto` or `tel`.
- Any other tag (`<script>`, `<iframe>`, `<svg>`, ...) is shown as text; comments are dropped.

After rendering, the finished page is parsed again on its own, the way a browser splits tags
and attributes, and nothing is written (exit 5) if it holds an event-handler attribute, a
`javascript:`/`data:` URL, a script-capable or raw-text element outside `<head>`, a comment,
or markup a browser could read two ways (such as an attribute straight after a closing quote).
This check does not reuse the allowlist, so a gap in one is not a gap in the other.

The check also covers `brand.logoSvg`. `safe-html.js` is a copy of `../root-cause/safe-html.js`;
`npm test` fails if the two differ.

## What this generator does not do

It is a renderer, not a reviewer. It does not check that the content is true, that a section
is present, that a file is large enough, or that any domain-specific rule holds. Those checks
belong to whatever pipeline produces the model.
