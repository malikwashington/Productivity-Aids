// Hostile model text must not reach the page live, and the page check must catch what a browser would run.
// The same file is in ../../finance/test and ../../root-cause/test: it tests the generator beside it.
const {stub} = require('./marked-stub');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const DIR = path.resolve(__dirname, '..');
const {generateHTML, assertInert, loadTheme} = require(path.join(DIR, 'rca-report-generator.js'));

if (stub) test('note: marked is not installed; using a pass-through stand-in', () => {});

const VECTORS = [
  '<img src="x"onerror="alert(1)">',
  '<details open=""ontoggle="alert(1)">x</details>',
  '<IMG SRC=x ONERROR=alert(1)>',
  '<img/src=x/onerror=alert(1)>',
  '<svg onload=alert(1)>',
  '<svg><image href="x"onerror="alert(1)"/></svg>',
  '<a href="javascript:alert(1)">x</a>',
  '<a href="  jav&#x09;ascript&colon;alert(1)">x</a>',
  '<a href="&#106;&#97;vascript:alert(1)">x</a>',
  '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
  '<object data="data:text/html,<script>alert(1)</script>"></object>',
  '<scr<script>ipt>alert(1)</script>',
  '<!--><img src=x onerror=alert(1)>-->',
  '<style>*{}</style><img src=x onerror=alert(1)>',
  '<form><button formaction="javascript:alert(1)">go</button></form>',
  '<math><mtext><table><mglyph><style><img src=x onerror=alert(1)>',
  '<input autofocus onfocus=alert(1)>',
  '<img src=x onerror=alert(1)//',
  '<a href="x"title="y"onmouseover="alert(1)">x</a>',
];

// Every place model text can reach the page: markdown blocks, inline markdown, table cells and raw code.
const modelWith = (v) => ({
  workspace: {toolName: 'T'},
  meta: {title: 'safety', generated: '2026-01-01', banner: v, cards: [{label: 'c', value: v}]},
  verdict: {tone: 'red', title: 't', bodyMd: v, findings: [v]},
  rootCause: {bodyMd: v, table: {columns: ['a'], rows: [[v]]}},
  codeAnalysis: [{label: 'raw', code: v, noteMd: v}],
  actions: {cards: [{title: 'a', priority: 'p1', bodyMd: v, before: v, after: v}]},
  lineage: [{table: v, writers: [v], evidence: v}],
  openQuestions: [v],
  sections: [{id: 's', heading: 'h', bodyMd: v, code: [{code: v}], notices: [v]}],
  footerExtraMd: v,
});

// Independent of the generator's own check. Every tag this generator writes has the form
// <name attr="value" ...>, so anything a browser would start a tag with ('<' and a letter) must match that
// form exactly; then its attribute names and URLs are plain to read.
const CANONICAL_TAG = /<[a-zA-Z][a-zA-Z0-9]*(?: [a-zA-Z][a-zA-Z0-9:-]*(?:="[^"]*")?)*\/?>/y;
function liveMarkup(html) {
  for (const m of html.matchAll(/<[a-zA-Z]/g)) {
    CANONICAL_TAG.lastIndex = m.index;
    const tag = CANONICAL_TAG.exec(html);
    if (!tag) return `not a plain tag: ${html.slice(m.index, m.index + 80)}`;
    if (/ on[a-z]/i.test(tag[0].replace(/="[^"]*"/g, ''))) return `event handler: ${tag[0]}`;
    if (/ (?:href|src|data|action|formaction)="[\s\u0000-\u001f]*(?:javascript|data|vbscript)\s*:/i.test(tag[0])) return `URL: ${tag[0]}`;
    if (/^<(script|iframe|object|embed|form|button|math|style|svg)\b/i.test(tag[0]) && m.index > html.indexOf('<body>')) return `element: ${tag[0]}`;
  }
  return null;
}

for (const v of VECTORS) {
  test(`model text is inert: ${v}`, () => {
    const html = generateHTML(modelWith(v));
    assert.equal(liveMarkup(html), null);
    assert.deepEqual(assertInert(html), []);
  });
}

const page = (body) => `<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="UTF-8">\n<title>t</title>\n<style>\nb{}\n</style>\n</head>\n<body>\n${body}\n</body>\n</html>`;

test('the page check passes a plain page', () => {
  assert.deepEqual(assertInert(page('<p class="x">a &lt; b</p><a href="#top">top</a>')), []);
});

// '<scr<script>ipt>' is one element named "scr<script" to a browser, so it is not live even raw.
for (const v of VECTORS.filter((x) => !x.startsWith('<scr<'))) {
  test(`the page check catches it unsanitised: ${v}`, () => {
    assert.notDeepEqual(assertInert(page(v)), []);
  });
}

test('syntax-highlight spans and sample content survive', () => {
  const model = JSON.parse(fs.readFileSync(path.join(DIR, 'sample-model.json'), 'utf8'));
  const html = generateHTML(model, loadTheme(path.join(DIR, 'theme.json')));
  assert.deepEqual(assertInert(html), []);
  if (JSON.stringify(model).includes('class=\\"kw\\"')) assert.match(html, /<span class="kw">/);
});

test('text that only mentions a scheme stays readable', () => {
  const html = generateHTML({workspace: {toolName: 'T'}, verdict: {bodyMd: 'the link used javascript: and data: URLs'}});
  assert.match(html, /javascript: and data: URLs/);
  assert.deepEqual(assertInert(html), []);
});
