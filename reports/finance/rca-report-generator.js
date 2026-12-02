#!/usr/bin/env node
/**
 * rca-report-generator.js - themeable, model-driven HTML report renderer.
 *
 *   node rca-report-generator.js <model.json> [output.html] [--theme <theme.json>] [--open]
 *
 * THEME (theme.json beside this file by default; --theme overrides). Brand name, fonts and every
 * colour. Values are substituted into the stylesheet at render time, so the output carries plain
 * hex literals and no CSS custom properties. Any key omitted falls back to DEFAULT_THEME.
 *
 * MODEL (one JSON object). Every key optional except workspace.toolName; a section renders when its
 * key is present and is skipped otherwise. Fields ending in Md are markdown; `body` is accepted
 * wherever `bodyMd` is listed. A "table spec" is {columns, rows}; a row is an array of cells, or
 * {cells, rowClass|bug|fix|highlight}, or an object keyed by column name.
 *
 *   workspace      {toolName, databases?: [{engine, name}], environment?, dbUser?}
 *   meta           {title, generated, analyst?, dbValidated?, banner?, cards: [{label, value|badge}],
 *                   sourceRevision?: {<repoLabel>: {head: 40-hex|null, dirty: int|null}}}
 *   verdict        {tone, title, bodyMd, findings: [], dbValidationStatus?}
 *   coverage       {columns?, rows: [{layer, status, evidence}], notice?}   (status cell tinted by leading glyph)
 *   architecture   {introMd, cards: [{label, bodyMd}], keyInsight?, ddl: [{label, fileRef, code, escape?}]}
 *   flow           {boxes: [{layer, name, detail, kind: app|ext|db|bug}], notice?}
 *   lineage        [{table, writers: [string | {name}], evidence}]   (evidence: how the writer was established)
 *   rootCause      {bodyMd, table?, subsections: [{heading, bodyMd, table?, notice?}], notices: []}
 *   blastRadius    {introMd, keyColumn, totalAffected, rows: [{key, detail}], consumers: [{surface, kind, path, lines}], recheck?}
 *   codeAnalysis   [{label, fileRef, code, noteMd, escape?}]   (code is raw so .kw/.fn/.str/.cm/.num/.var/.dec/.hl spans survive)
 *   dbEvidence     [{title, badge?, introMd, query, result: tableSpec, rowCount?, notice?, open?}]
 *   sttMapping     {introMd, columns?, rows, notice?}
 *   actions        {cards: [{title, priority: p1|p2|p3, bodyMd, before?, after?}], summary?: tableSpec}
 *   openQuestions  [string | {question}]
 *   accessRequired [{object, status?, grantNeeded?}]
 *   sections       [{id, heading, bodyMd, table?, code?: [{label, fileRef, code}], notices: []}]   (extra sections, appended)
 *   footerNote, footerExtraMd
 *
 * Model text is neutralised, never trusted: <script>/<iframe>/<object>/<embed>/<form> tags, on*= handlers
 * and javascript:/data: URLs are made inert before they reach the page, and the finished page is checked again.
 *
 * Programmatic use:  const {render, generateHTML, loadTheme} = require('./rca-report-generator');
 */

const fs = require('fs');
const path = require('path');
const {spawn} = require('child_process');
const marked = require('marked');

const EXIT = {ok: 0, args: 1, notFound: 2, parse: 3, generate: 4, unsafe: 5};

// ---------------------------------------------------------------------------
// Theme
// ---------------------------------------------------------------------------

const DEFAULT_THEME = {
  brand: {name: '', reportLabel: 'RCA Report'},
  fonts: {body: "'Segoe UI',Arial,sans-serif", mono: "'Cascadia Code','Consolas','Courier New',monospace"},
  colors: {
    primary: '#1F4E79', primaryDark: '#163A5C', accent: '#0F8B8D', navLink: '#CFE3FF', navText: '#ffffff',
    pageBg: '#F3F5F8', surface: '#ffffff', surfaceTint: '#F7F9FC', border: '#DDE3EC', rowBorder: '#E6EAF0',
    text: '#1A1A1A', muted: '#888888', detail: '#555555', inlineCodeBg: '#EEF2F7', highlight: '#fff9c4',
    neutralTint: '#f8f9fa', shadow: 'rgba(31,78,121,0.10)'
  },
  tones: {
    green: {fg: '#28a745', bg: '#d4edda', soft: '#f0fff4'},
    amber: {fg: '#e6a817', bg: '#fff3cd', soft: '#fffbf0', label: '#b07800'},
    red:   {fg: '#dc3545', bg: '#f8d7da', soft: '#fff5f5'},
    blue:  {fg: '#0d6efd', bg: '#cce5ff', soft: '#f0f4ff'}
  },
  code: {
    bg: '#1e1e2e', fg: '#cdd6f4', hl: '#3d1a00', hl2: '#0d3320',
    kw: '#cba6f7', fn: '#89b4fa', str: '#a6e3a1', cm: '#6c7086', num: '#fab387', var: '#f38ba8', dec: '#f9e2af'
  },
  coverageGlyphs: {'✅': 'green', '⚠': 'amber', '❌': 'neutral', '🔴': 'red', '⛔': 'red', '❓': 'blue'}
};

const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const arr = (v) => Array.isArray(v) ? v : [];
const has = (v) => Array.isArray(v) ? v.length > 0 : (isObj(v) ? Object.keys(v).length > 0 : !!v);

const deepMerge = (base, over) => {
  if (!isObj(over)) return base;
  const out = {...base};
  for (const [k, v] of Object.entries(over)) out[k] = isObj(v) && isObj(base[k]) ? deepMerge(base[k], v) : v;
  return out;
};

function loadTheme(themePath) {
  if (!themePath) return DEFAULT_THEME;
  const parsed = JSON.parse(fs.readFileSync(themePath, 'utf8'));
  if (!isObj(parsed)) throw new Error(`${themePath} must contain a JSON object`);
  return deepMerge(DEFAULT_THEME, parsed);
}

// Every value lands inside a CSS declaration; anything that could close the block or start markup is refused.
const assertThemeValues = (theme) => {
  const bad = [];
  const walk = (node, trail) => {
    for (const [k, v] of Object.entries(node)) {
      if (isObj(v)) walk(v, `${trail}${k}.`);
      else if (typeof v !== 'string' || /[{}<>;]/.test(v)) bad.push(`${trail}${k}=${JSON.stringify(v)}`);
    }
  };
  // brand.logoHeight lands in the stylesheet too; brand.logoSvg is markup and is checked by assertInert instead.
  const logoHeight = theme.brand && theme.brand.logoHeight !== undefined ? {logoHeight: theme.brand.logoHeight} : {};
  walk({fonts: theme.fonts, colors: theme.colors, tones: theme.tones, code: theme.code, brand: logoHeight}, '');
  if (bad.length) throw new Error(`theme values must be strings without { } < > ; : ${bad.join(', ')}`);
};

function cssFor(t) {
  const c = t.colors, k = t.code, f = t.fonts;
  const hf = f.heading || f.body;
  const tone = (name) => t.tones[name];
  return `*{box-sizing:border-box;margin:0;padding:0}
body{font-family:${f.body};background:${c.pageBg};color:${c.text};font-size:14px}
nav{background:${c.primary};color:${c.navText};padding:10px 24px;position:sticky;top:0;z-index:200;display:flex;align-items:center;flex-wrap:wrap}
nav .logo{font-weight:700;font-size:15px;color:${c.navText};margin-right:24px;white-space:nowrap;display:inline-flex;align-items:center}
nav .logo svg{height:${t.brand.logoHeight || '20px'};width:auto;margin-right:18px}
nav a{color:${c.navLink};text-decoration:none;margin-right:18px;font-size:12px;white-space:nowrap;padding:4px 0}
nav a:hover{text-decoration:underline}
.container{max-width:1200px;margin:24px auto;padding:0 16px}
.section{background:${c.surface};margin-bottom:24px;padding:28px 32px;border-radius:8px;box-shadow:0 2px 10px ${c.shadow}}
h1,h2,h3{font-family:${hf}}
h1{color:${c.primary};font-size:22px;margin-bottom:6px}
h2{color:${c.primary};font-size:17px;border-bottom:2px solid ${c.accent};padding-bottom:8px;margin-bottom:18px}
h3{color:${c.primaryDark};font-size:14px;margin:18px 0 8px}
p{margin-bottom:10px;line-height:1.6}
.muted{color:${c.muted};font-size:12px}
.badge{display:inline-block;padding:2px 10px;border-radius:12px;font-size:11px;font-weight:600;white-space:nowrap}
${['green', 'amber', 'red', 'blue'].map(n => `.badge-${n}{background:${tone(n).fg};color:#fff}`).join('')}
.badge-p1{background:${tone('red').fg};color:#fff}.badge-p2{background:${tone('amber').fg};color:#fff}.badge-p3{background:${tone('blue').fg};color:#fff}
${['green', 'amber', 'red', 'blue'].map(n => `.verdict-${n}{background:${tone(n).bg};border-left:5px solid ${tone(n).fg};padding:16px 20px;border-radius:6px;margin:16px 0}`).join('\n')}
.verdict-title{font-weight:700;font-size:15px;margin-bottom:8px}
table{width:100%;border-collapse:collapse;margin:10px 0;font-size:13px}
th{background:${c.primary};color:#fff;padding:9px 12px;text-align:left;font-weight:600}
td{padding:8px 12px;border-bottom:1px solid ${c.rowBorder};vertical-align:top}
tr:hover td{background:${c.surfaceTint}}
.hl-row td{background:${c.highlight}!important;font-weight:600}
.bug-row td{background:${tone('red').bg}!important;font-weight:600}
.fix-row td{background:${tone('green').bg}!important}
pre{background:${k.bg};color:${k.fg};padding:18px 20px;border-radius:8px;overflow-x:auto;font-size:12px;line-height:1.7;margin:10px 0;font-family:${f.mono}}
.hl{background:${k.hl};display:block;margin:0 -20px;padding:0 20px}
.hl2{background:${k.hl2};display:block;margin:0 -20px;padding:0 20px}
.kw{color:${k.kw}}.fn{color:${k.fn}}.str{color:${k.str}}.cm{color:${k.cm};font-style:italic}.num{color:${k.num}}.var{color:${k.var}}.dec{color:${k.dec}}
.code-label{font-size:11px;font-weight:700;color:${c.primary};text-transform:uppercase;letter-spacing:.5px;margin-bottom:4px}
.file-ref{font-size:11px;color:${c.muted};font-style:italic;margin-bottom:8px}
.flow{display:flex;align-items:stretch;flex-wrap:nowrap;overflow-x:auto;padding:16px 0;gap:0}
.fb{border:2px solid ${c.primary};border-radius:8px;padding:12px 14px;background:${c.surfaceTint};text-align:center;min-width:140px;max-width:165px;flex-shrink:0}
.fb .lyr{font-size:10px;color:${c.accent};font-weight:700;text-transform:uppercase;letter-spacing:.5px;margin-bottom:4px}
.fb .nm{font-size:12px;font-weight:700;color:${c.text};margin-bottom:4px}
.fb .dt{font-size:10px;color:${c.detail};line-height:1.4}
.fb.ext{border-color:${tone('amber').fg};background:${tone('amber').soft}}.fb.ext .lyr{color:${tone('amber').label || tone('amber').fg}}
.fb.db{border-color:${tone('green').fg};background:${tone('green').soft}}.fb.db .lyr{color:${tone('green').fg}}
.fb.bug{border-color:${tone('red').fg};background:${tone('red').soft}}.fb.bug .lyr{color:${tone('red').fg}}
.fb.app{border-color:${tone('blue').fg};background:${tone('blue').soft}}.fb.app .lyr{color:${tone('blue').fg}}
.fa{display:flex;align-items:center;justify-content:center;padding:0 5px;color:${c.accent};font-size:20px;flex-shrink:0;min-width:24px}
details{border:1px solid ${c.border};border-radius:6px;margin-bottom:12px}
details summary{cursor:pointer;font-weight:600;color:${c.primary};padding:12px 16px;background:${c.surfaceTint};border-radius:6px;list-style:none;display:flex;justify-content:space-between;align-items:center}
details summary::-webkit-details-marker{display:none}
details summary::after{content:'\\25BC';font-size:11px;color:${c.accent}}
details[open] summary::after{content:'\\25B2'}
details[open]{border-color:${c.primary}}
.db-body{padding:16px}
.ac{border-left:4px solid ${c.primary};background:${c.surfaceTint};padding:14px 18px;border-radius:0 6px 6px 0;margin-bottom:12px}
.ac.p1{border-color:${tone('red').fg};background:${tone('red').soft}}.ac.p2{border-color:${tone('amber').fg};background:${tone('amber').soft}}.ac.p3{border-color:${tone('blue').fg};background:${tone('blue').soft}}
.ac-title{font-weight:700;margin-bottom:6px}
.meta-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.mi{background:${c.surfaceTint};border:1px solid ${c.border};border-radius:6px;padding:12px 16px}
.mi dt{font-size:11px;color:${c.primary};font-weight:700;text-transform:uppercase;margin-bottom:4px}
.mi dd{font-size:13px;color:${c.text}}
.notice{background:${tone('amber').bg};border:1px solid ${tone('amber').fg};border-radius:6px;padding:10px 14px;font-size:12px;margin:10px 0}
${['red', 'green', 'blue'].map(n => `.notice.${n}{background:${tone(n).bg};border-color:${tone(n).fg}}`).join('')}
code{background:${c.inlineCodeBg};padding:1px 5px;border-radius:3px;font-family:${f.mono};font-size:12px;color:${c.primary}}
.two-col{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.arch-box{border:2px solid ${c.primary};border-radius:8px;padding:16px;margin:16px 0}
.arch-label{font-size:11px;font-weight:700;color:${c.primary};text-transform:uppercase;margin-bottom:8px}
.sep{border:none;border-top:2px dashed ${c.border};margin:20px 0}
.footer-line{font-size:11px;color:${c.muted};border-top:1px solid ${c.border};padding-top:12px;margin-top:20px}
@media(max-width:700px){.two-col,.meta-grid{grid-template-columns:1fr}}`;
}

const FLOW_BOX_KINDS = {app: 'app', ext: 'ext', db: 'db', bug: 'bug', '': ''};
const TONES = new Set(['red', 'green', 'amber', 'blue']);

// ---------------------------------------------------------------------------
// Escaping and neutralisation
// ---------------------------------------------------------------------------

const esc = (v) => String(v === null || v === undefined ? '' : v)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');

const COLON = '(?::|&#0*58;?|&#x0*3a;?|&colon;)';
const JS_URL = new RegExp(`javascript\\s*${COLON}`, 'i');
const DATA_URL = new RegExp(`(src|href)\\s*=\\s*["']?\\s*data\\s*${COLON}`, 'i');
const ACTIVE_CONTENT_PATTERNS = [
  ['<script>', /<\s*script\b/i],
  ['<iframe>/<object>/<embed>', /<\s*(iframe|object|embed)\b/i],
  ['event-handler attribute', /[\s/]on[a-z]{3,}\s*=/i],
  ['javascript: URL', JS_URL],
  ['data: URL in a src/href', DATA_URL],
  ['<form>', /<\s*form\b/i]
];

const NAMED_REFS = {colon: ':', tab: '\t', newline: '\n', lt: '<', gt: '>', amp: '&', quot: '"', apos: "'", nbsp: ' '};
const codePoint = (n) => (Number.isFinite(n) && n >= 0 && n <= 0x10ffff) ? String.fromCodePoint(n) : '';
const SYNTAX_CHARS = new Set(['<', '>', '=', '"', "'", '&']);
const decodedView = (s) => s
  .replace(/&#x([0-9a-f]+);?|&#(\d+);?|&([a-z]+);/gi, (m, h, d, n) => {
    const c = h !== undefined ? codePoint(parseInt(h, 16)) : d !== undefined ? codePoint(Number(d)) : (NAMED_REFS[n.toLowerCase()] ?? '');
    return (!c || SYNTAX_CHARS.has(c)) ? m : c;
  })
  .replace(/[\t\n\r]/g, '');

const TAG = /<[a-z][a-z0-9]*\b(?:[^>"']|"[^"]*"|'[^']*')*>/gi;
const GREEDY_TAG = /<[a-z][a-z0-9]*\b[^>]*>/gi;
const liveUrlTag = (tag) => {
  const decoded = decodedView(tag);
  return JS_URL.test(tag) || DATA_URL.test(tag)
    || /javascript\s*:/i.test(decoded) || /(src|href)\s*=\s*["']?\s*data\s*:/i.test(decoded);
};
const escapeLiveUrlTags = (s, re) => s.replace(re, (tag) => liveUrlTag(tag) ? `&lt;${tag.slice(1)}` : tag);
const SCHEME_IN_TEXT = [/javascript\s*:/gi, /(?:src|href)\s*=\s*["']?\s*data\s*:/gi];
const REF_OR_CHAR = /&#x([0-9a-f]+);?|&#(\d+);?|&([a-z]+);|[\s\S]/gi;
const breakSchemeWords = (text) => {
  const rawIndexOf = [];
  let decoded = '';
  for (const m of text.matchAll(REF_OR_CHAR)) {
    let out = m[0];
    if (m[1] !== undefined || m[2] !== undefined || m[3] !== undefined) {
      const c = m[1] !== undefined ? codePoint(parseInt(m[1], 16)) : m[2] !== undefined ? codePoint(Number(m[2])) : (NAMED_REFS[m[3].toLowerCase()] ?? '');
      out = (!c || SYNTAX_CHARS.has(c)) ? m[0] : c;
    }
    if (out === '\t' || out === '\n' || out === '\r') continue;
    for (let i = 0; i < out.length; i++) rawIndexOf.push(m.index);
    decoded += out;
  }
  const cuts = new Set();
  for (const re of SCHEME_IN_TEXT) for (const m of decoded.matchAll(re)) cuts.add(rawIndexOf[m.index + m[0].length - 1]);
  let s = text;
  for (const at of [...cuts].sort((a, b) => b - a)) s = `${s.slice(0, at)}<wbr>${s.slice(at)}`;
  return s
    .replace(new RegExp(`(javascript)(\\s*)(${COLON})`, 'gi'), '$1$2<wbr>$3')
    .replace(new RegExp(`((?:src|href)\\s*=\\s*["']?\\s*data)(\\s*)(${COLON})`, 'gi'), '$1$2<wbr>$3');
};
const outsideTags = (s, fn) => s.split(/(<[a-z][a-z0-9]*\b[^>]*>)/gi).map((piece, i) => (i % 2 ? piece : fn(piece))).join('');

const neutralise = (v) => {
  let s = escapeLiveUrlTags(String(v === null || v === undefined ? '' : v), TAG);
  s = escapeLiveUrlTags(s, GREEDY_TAG)
    .replace(/<(?=\s*\/?\s*(?:script|iframe|object|embed|form)\b)/gi, '&lt;')
    .replace(/([\s/]on[a-z]{3,}\s*)=/gi, '$1&#61;');
  return outsideTags(s, breakSchemeWords);
};

const md = (v) => (v === null || v === undefined || v === '') ? '' : neutralise(marked.parse(String(v)));
const mdInline = (v) => (v === null || v === undefined || v === '') ? '' : neutralise(marked.parseInline(String(v)));
const pre = (code, escape) => `<pre>${escape ? esc(code) : neutralise(code)}</pre>`;

// ---------------------------------------------------------------------------
// Shared widgets
// ---------------------------------------------------------------------------

const noticeBlock = (n) => {
  if (!has(n)) return '';
  const o = typeof n === 'string' ? {text: n} : n;
  const tone = TONES.has(o.tone) ? ` ${o.tone}` : '';
  const title = o.title ? `<strong>${esc(o.title)}</strong> ` : '';
  return `<div class="notice${tone}">${title}${mdInline(o.text)}</div>`;
};

const badgeSpan = (b) => {
  if (!has(b)) return '';
  const o = typeof b === 'string' ? {text: b} : b;
  const cls = TONES.has(o.tone) ? `badge-${o.tone}`
    : /^p[123]$/i.test(o.priority || '') ? `badge-${String(o.priority).toLowerCase()}`
    : 'badge-blue';
  return `<span class="badge ${cls}">${esc(o.text)}</span>`;
};

function tableBlock(spec) {
  if (!has(spec)) return '';
  const columns = arr(spec.columns);
  const rows = arr(spec.rows);
  if (!rows.length) return '';
  const head = columns.length ? `<thead><tr>${columns.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead>` : '';
  const body = rows.map(r => {
    let cells, rowClass = '', cellStyles = {};
    if (Array.isArray(r)) cells = r;
    else if (isObj(r)) {
      rowClass = r.rowClass || (r.bug ? 'bug-row' : r.fix ? 'fix-row' : r.highlight ? 'hl-row' : '');
      cellStyles = isObj(r.cellStyles) ? r.cellStyles : {};
      cells = Array.isArray(r.cells) ? r.cells : columns.length ? columns.map(c => r[c]) : Object.values(r);
    } else cells = [r];
    const tds = cells.map((c, i) => {
      const style = cellStyles[i] || cellStyles[columns[i]];
      return `<td${style ? ` style="${esc(style)}"` : ''}>${mdInline(c)}</td>`;
    }).join('');
    return `<tr${rowClass ? ` class="${esc(rowClass)}"` : ''}>${tds}</tr>`;
  }).join('\n');
  return `<table>${head}<tbody>\n${body}\n</tbody></table>`;
}

const codeBlocks = (list, escapeDefault) => arr(list).map(b => {
  const k = isObj(b) ? b : {code: b};
  const escape = k.escape === undefined ? escapeDefault : k.escape === true;
  return [
    k.label ? `<div class="code-label">${esc(k.label)}</div>` : '',
    k.fileRef ? `<div class="file-ref">${esc(k.fileRef)}</div>` : '',
    pre(k.code, escape),
    md(k.noteMd || k.note)
  ].filter(Boolean).join('\n');
});

const section = (id, heading, body) =>
  `<div class="section"${id ? ` id="${esc(id)}"` : ''}>\n${heading ? `<h2>${esc(heading)}</h2>\n` : ''}${body}\n</div>`;

// ---------------------------------------------------------------------------
// Workspace
// ---------------------------------------------------------------------------

function resolveWorkspace(ws) {
  const w = isObj(ws) ? ws : {};
  const toolName = String(w.toolName || '').trim();
  if (!toolName) throw Object.assign(new Error('workspace.toolName is required: it is the nav logo and the document title'), {exitCode: EXIT.args});
  let databases = arr(w.databases).slice();
  if (!databases.length && (w.dbEngine || w.dbName)) databases = [{engine: w.dbEngine, name: w.dbName}];
  databases = databases.map(d => ({engine: String((isObj(d) && d.engine) || '').trim(), name: String((isObj(d) && d.name) || '').trim()}))
    .filter(d => d.engine || d.name);
  return {
    toolName, databases,
    environment: String(w.environment || '').trim(),
    dbUser: String(w.dbUser || '').trim()
  };
}

// ---------------------------------------------------------------------------
// Section builders
// ---------------------------------------------------------------------------

// meta.sourceRevision is {<repoLabel>: {head: 40-hex|null, dirty: integer|null}, ...}; labels are the caller's.
function sourceRevisionLine(sr) {
  if (!isObj(sr)) return null;
  const wellFormed = (r) => isObj(r)
    && (r.head === null || (typeof r.head === 'string' && /^[0-9a-f]{40}$/.test(r.head)))
    && (r.dirty === null || Number.isInteger(r.dirty));
  const repos = Object.keys(sr);
  if (!repos.length || !repos.every((k) => wellFormed(sr[k]))) return null;
  const sha7 = (k) => sr[k].head === null ? 'unmeasured' : sr[k].head.slice(0, 7);
  const dirty = repos.every((k) => sr[k].dirty !== null)
    ? String(repos.reduce((n, k) => n + sr[k].dirty, 0)) : 'not measured';
  return `cited against ${repos.map((k) => `${k} ${sha7(k)}`).join(', ')}; dirty files: ${dirty}`;
}

function buildHeader(model, ws) {
  const meta = isObj(model.meta) ? model.meta : {};
  const title = String(meta.title || 'RCA Report');
  const generated = String(meta.generated || new Date().toISOString().split('T')[0]);
  const analyst = has(meta.analyst) ? String(meta.analyst) : '';
  const badge = meta.dbValidated === undefined ? ''
    : meta.dbValidated === true ? '<span class="badge badge-green">DB Validated</span>'
    : '<span class="badge badge-amber">DB Validation Incomplete</span>';
  const metaLine = [
    `Generated: ${esc(generated)}`,
    analyst ? `Analyst: ${esc(analyst)}` : '',
    ws.environment ? `Environment: ${esc(ws.environment)}` : ''
  ].filter(Boolean).join(' | ');
  const cards = arr(meta.cards).map(c => {
    const o = isObj(c) ? c : {};
    const value = has(o.badge) ? badgeSpan(o.badge) : mdInline(o.value);
    return `<div class="mi"><dt>${esc(o.label)}</dt><dd>${value}</dd></div>`;
  }).join('\n');
  const provenance = sourceRevisionLine(meta.sourceRevision);
  return section('', '', [
    `<h1>${esc(title)}</h1>`,
    `<p class="muted" style="margin-bottom:16px">${metaLine}${badge ? ` | ${badge}` : ''}</p>`,
    provenance ? `<p class="muted provenance" style="margin:-8px 0 16px">${esc(provenance)}</p>` : '',
    noticeBlock(meta.banner),
    cards ? `<div class="meta-grid">\n${cards}\n</div>` : ''
  ].filter(Boolean).join('\n'));
}

function buildVerdict(v) {
  if (!has(v)) return '';
  const o = isObj(v) ? v : {body: v};
  const tone = TONES.has(o.tone) ? o.tone : 'amber';
  const findings = arr(o.findings);
  const body = [
    o.title ? `<div class="verdict-title">${esc(o.title)}</div>` : '',
    md(o.bodyMd || o.body),
    findings.length ? `<ol>${findings.map(f => `<li>${mdInline(f)}</li>`).join('')}</ol>` : ''
  ].filter(Boolean).join('\n');
  const extra = o.dbValidationStatus ? `\n<p><strong>DB validation:</strong> ${mdInline(o.dbValidationStatus)}</p>` : '';
  return section('summary', 'Executive Summary', `<div class="verdict-${tone}">\n${body}\n</div>${extra}`);
}

function buildCoverage(c, theme) {
  if (!has(c)) return '';
  const spec = isObj(c) ? c : {rows: arr(c)};
  const columns = arr(spec.columns).length ? arr(spec.columns) : ['Layer', 'Status', 'Evidence'];
  const statusIdx = columns.findIndex(x => /status/i.test(x));
  const tintFor = (status) => {
    const hit = Object.entries(theme.coverageGlyphs).find(([glyph]) => status.includes(glyph));
    if (!hit) return '';
    const tone = hit[1];
    const bg = tone === 'neutral' ? theme.colors.neutralTint : theme.tones[tone]?.bg;
    return bg ? `background:${bg}${tone === 'blue' ? ';font-weight:600' : ''}` : '';
  };
  const rows = arr(spec.rows).map(r => {
    if (Array.isArray(r)) r = {cells: r};
    const o = isObj(r) ? r : {};
    const cells = Array.isArray(o.cells) ? o.cells : [o.layer, o.status, o.evidence !== undefined ? o.evidence : o.detail];
    const cellStyles = {};
    if (statusIdx >= 0) {
      const style = tintFor(String(cells[statusIdx] || ''));
      if (style) cellStyles[statusIdx] = style;
    }
    return {cells, cellStyles, rowClass: o.rowClass || ''};
  });
  return section('coverage', 'Verification Coverage', [tableBlock({columns, rows}), noticeBlock(spec.notice)].filter(Boolean).join('\n'));
}

function buildArchitecture(a) {
  if (!has(a)) return '';
  const o = isObj(a) ? a : {};
  const cards = arr(o.cards).map(c => {
    const k = isObj(c) ? c : {body: c};
    return `<div class="arch-box"><div class="arch-label">${esc(k.label)}</div>\n${md(k.bodyMd || k.body)}</div>`;
  });
  return section('architecture', 'System Architecture', [
    md(o.introMd || o.intro),
    cards.length ? `<div class="two-col">\n${cards.join('\n')}\n</div>` : '',
    noticeBlock(o.keyInsight),
    codeBlocks(o.ddl, true).join('\n')
  ].filter(Boolean).join('\n'));
}

function buildFlow(f) {
  if (!has(f)) return '';
  const o = isObj(f) ? f : {boxes: arr(f)};
  const boxes = arr(o.boxes);
  if (!boxes.length) return '';
  const rendered = boxes.map(b => {
    const k = isObj(b) ? b : {name: b};
    const cls = FLOW_BOX_KINDS[String(k.kind || '').toLowerCase()] || '';
    return `<div class="fb${cls ? ' ' + cls : ''}">` +
      `<div class="lyr">${esc(k.layer)}</div><div class="nm">${esc(k.name)}</div>` +
      (k.detail ? `<div class="dt">${esc(k.detail)}</div>` : '') + `</div>`;
  }).join('\n<div class="fa">&#8594;</div>\n');
  return section('flow', 'End-to-End Data Flow', [`<div class="flow">\n${rendered}\n</div>`, noticeBlock(o.notice)].filter(Boolean).join('\n'));
}

function buildLineage(l) {
  const list = arr(l);
  if (!list.length) return '';
  const cell = (v) => neutralise(esc(v));
  const rows = list.map(e => {
    const k = isObj(e) ? e : {};
    const writers = arr(k.writers).map(w => isObj(w) ? (w.name || w.job || w.path || '') : w).filter(Boolean);
    return `<tr><td>${cell(k.table)}</td><td>${writers.length ? cell(writers.join(', ')) : '(none recorded)'}</td><td>${cell(k.evidence || '')}</td></tr>`;
  }).join('\n');
  return section('lineage', 'Lineage', `<table><thead><tr><th>Table</th><th>Writers</th><th>Evidence</th></tr></thead><tbody>\n${rows}\n</tbody></table>`);
}

function buildRootCause(rc) {
  if (!has(rc)) return '';
  const o = isObj(rc) ? rc : {bodyMd: rc};
  const subs = arr(o.subsections).map(s => {
    const k = isObj(s) ? s : {body: s};
    return [k.heading ? `<h3>${esc(k.heading)}</h3>` : '', md(k.bodyMd || k.body), tableBlock(k.table), noticeBlock(k.notice)].filter(Boolean).join('\n');
  }).join('\n');
  return section('root-cause', 'Root Cause Detail', [md(o.bodyMd || o.body), tableBlock(o.table), subs, ...arr(o.notices).map(noticeBlock)].filter(Boolean).join('\n'));
}

function buildBlastRadius(b) {
  if (!isObj(b)) return '';
  const rows = arr(b.rows), consumers = arr(b.consumers);
  if (!rows.length && !consumers.length) return '';
  const rc = isObj(b.recheck) ? b.recheck : {};
  const verdictNote = (v, what) => isObj(v) && v.verdict
    ? `<p><strong>Re-check (${esc(what)}):</strong> ${esc(v.verdict)}${v.reason ? ` — ${esc(v.reason)}` : ''}</p>` : '';
  const total = b.totalAffected !== undefined && b.totalAffected !== null ? ` (${esc(b.totalAffected)} in total)` : '';
  const rowsHtml = rows.length
    ? `<h3>Other rows dropped by the same expression${total}</h3>` + tableBlock({
        columns: [b.keyColumn ? String(b.keyColumn) : 'Key', 'Detail'],
        rows: rows.map(r => { const k = isObj(r) ? r : {key: r}; return [k.key, k.detail ?? '']; })
      }) + verdictNote(rc.rows, 'rows re-run')
    : '';
  const consHtml = consumers.length
    ? `<h3>Consumers that read the same relation or columns</h3>` + tableBlock({
        columns: ['Surface', 'Kind', 'Location'],
        rows: consumers.map(c => {
          const k = isObj(c) ? c : {surface: c};
          return [k.surface, k.kind || '', `${k.path || ''}${k.lines && k.lines !== '-' ? `:${k.lines}` : ''}`];
        })
      }) + verdictNote(rc.consumers, 'consumer set re-derived')
    : '';
  return section('blast-radius', 'Blast Radius', [md(b.introMd || b.intro), rowsHtml, consHtml].filter(Boolean).join('\n'));
}

function buildCodeAnalysis(blocks) {
  const list = arr(isObj(blocks) ? blocks.blocks : blocks);
  if (!list.length) return '';
  return section('code', 'Code Analysis', codeBlocks(list, false).join('\n<hr class="sep">\n'));
}

function buildDbEvidence(items) {
  const list = arr(isObj(items) ? items.items : items);
  if (!list.length) return '';
  const body = list.map(d => {
    const k = isObj(d) ? d : {};
    const inner = [
      md(k.introMd || k.intro),
      k.query ? pre(k.query, true) : '',
      tableBlock(k.result),
      k.rowCount !== undefined ? `<p><strong>Rows:</strong> ${esc(k.rowCount)}</p>` : '',
      noticeBlock(k.notice)
    ].filter(Boolean).join('\n');
    return `<details${k.open === false ? '' : ' open'}><summary>${esc(k.title)}${k.badge ? ' ' + badgeSpan(k.badge) : ''}</summary><div class="db-body">\n${inner}\n</div></details>`;
  }).join('\n');
  return section('db-evidence', 'DB Evidence', body);
}

function buildStt(s) {
  if (!has(s)) return '';
  const spec = isObj(s) ? s : {rows: arr(s)};
  if (!arr(spec.rows).length) return '';
  const columns = arr(spec.columns).length ? arr(spec.columns) : ['Layer', 'Source', 'Target', 'Transformation', 'Bug'];
  return section('stt', 'Source-to-Target Mapping', [md(spec.introMd || spec.intro), tableBlock({columns, rows: arr(spec.rows)}), noticeBlock(spec.notice)].filter(Boolean).join('\n'));
}

function buildActions(a) {
  if (!has(a)) return '';
  const spec = isObj(a) ? a : {cards: arr(a)};
  const cards = arr(spec.cards).map(c => {
    const k = isObj(c) ? c : {body: c};
    const p = /^p[123]$/i.test(String(k.priority || '')) ? String(k.priority).toLowerCase() : '';
    const diff = (k.before || k.after)
      ? `<div class="two-col"><div><div class="code-label">Before</div>${pre(k.before || '', k.escape === true)}</div>` +
        `<div><div class="code-label">After</div>${pre(k.after || '', k.escape === true)}</div></div>`
      : '';
    return `<div class="ac${p ? ' ' + p : ''}"><div class="ac-title">${esc(k.title)}${p ? ' ' + badgeSpan({text: p.toUpperCase(), priority: p}) : ''}</div>${md(k.bodyMd || k.body)}${diff}</div>`;
  }).join('\n');
  if (!cards && !has(spec.summary)) return '';
  return section('actions', 'Recommended Actions', [cards, has(spec.summary) ? '<h3>Fix Priority Summary</h3>' : '', tableBlock(spec.summary)].filter(Boolean).join('\n'));
}

function buildOpenQuestions(model) {
  const questions = arr(model.openQuestions), blocked = arr(model.accessRequired);
  if (!questions.length && !blocked.length) return '';
  const qs = questions.length
    ? `<h3>Open questions — required before this RCA can be completed</h3><ul>${questions.map(q => `<li>${mdInline(isObj(q) ? q.question : q)}</li>`).join('')}</ul>` : '';
  const ar = blocked.length
    ? `<h3>Access required to complete this RCA</h3>` + tableBlock({
        columns: ['Object', 'Status', 'GRANT needed'],
        rows: blocked.map(b => {
          const k = isObj(b) ? b : {object: b};
          return {cells: [k.object, k.status || '🔴 BLOCKED', k.grantNeeded ? `\`${k.grantNeeded}\`` : ''], bug: true};
        })
      }) : '';
  return section('open-questions', 'Open Questions & Access', [qs, ar].filter(Boolean).join('\n'));
}

// Caller-defined sections, appended after the built-ins; id and heading drive the nav.
function buildCustomSections(list) {
  return arr(list).map((s, i) => {
    const k = isObj(s) ? s : {bodyMd: s};
    const id = String(k.id || `section-${i + 1}`).replace(/[^a-z0-9_-]/gi, '-').toLowerCase();
    const heading = String(k.heading || `Section ${i + 1}`);
    const body = [
      md(k.bodyMd || k.body),
      tableBlock(k.table),
      codeBlocks(k.code, false).join('\n'),
      ...arr(k.notices).map(noticeBlock)
    ].filter(Boolean).join('\n');
    return body ? {id, heading, html: section(id, heading, body)} : null;
  }).filter(Boolean);
}

function buildFooter(model, ws, theme) {
  const parts = [];
  if (ws.databases.length) {
    const dbs = ws.databases.map(d => `${esc(d.name)} (${esc([d.engine, ws.environment].filter(Boolean).join(' '))})`).join(' + ');
    parts.push(`DB: ${dbs}${ws.dbUser ? ` | User: ${esc(ws.dbUser)} (read-only)` : ''}`);
  }
  if (model.footerNote !== null) parts.push(esc(String(model.footerNote || 'All DB queries were SELECT-only. No data modified.')));
  const extra = model.footerExtraMd ? md(model.footerExtraMd) : '';
  const generatedBy = `${esc(theme.brand.name)} ${esc(theme.brand.reportLabel)}`;
  return `<div class="section">\n<p class="footer-line">${parts.join('<br>\n')}${parts.length ? '<br>\n' : ''}${generatedBy}</p>${extra}\n</div>`;
}

const NAV_LABELS = [
  ['summary', 'Summary'], ['coverage', 'Coverage'], ['architecture', 'Architecture'], ['flow', 'Data Flow'],
  ['lineage', 'Lineage'], ['root-cause', 'Root Cause'], ['blast-radius', 'Blast Radius'], ['code', 'Code Analysis'],
  ['db-evidence', 'DB Evidence'], ['stt', 'STT Mapping'], ['actions', 'Actions'], ['open-questions', 'Open Questions']
];
function buildNav(theme, toolName, present, custom) {
  const links = [
    ...NAV_LABELS.filter(([id]) => present.has(id)),
    ...custom.map(s => [s.id, s.heading])
  ].map(([id, label]) => `<a href="#${esc(id)}">${esc(label)}</a>`);
  // brand.logoSvg is inline SVG from the theme file (trusted, like the rest of the theme); it replaces the name.
  const mark = typeof theme.brand.logoSvg === 'string' && theme.brand.logoSvg.trim().startsWith('<svg') ? theme.brand.logoSvg : '';
  const logo = [mark ? '' : theme.brand.name, toolName, '—', theme.brand.reportLabel].filter(Boolean).join(' ');
  return `<nav>\n  <span class="logo">${mark}${esc(logo)}</span>\n  ${links.join('\n  ')}\n</nav>`;
}

// ---------------------------------------------------------------------------
// Assembly and safety check
// ---------------------------------------------------------------------------

function assertInert(html) {
  const failures = [];
  const views = [['raw', html], ['decoded', decodedView(html)]];
  for (const [name, pattern] of ACTIVE_CONTENT_PATTERNS) {
    for (const [view, text] of views) {
      const m = text.match(pattern);
      if (m) { failures.push(`${name}: matched ${JSON.stringify(m[0])} in the ${view} view`); break; }
    }
  }
  return failures;
}

function generateHTML(model, theme = DEFAULT_THEME) {
  if (!isObj(model)) throw Object.assign(new Error('model must be a JSON object'), {exitCode: EXIT.parse});
  theme = deepMerge(DEFAULT_THEME, theme);
  assertThemeValues(theme);
  const ws = resolveWorkspace(model.workspace);
  const meta = isObj(model.meta) ? model.meta : {};
  const title = String(meta.title || 'RCA Report');

  const built = [
    ['', buildHeader(model, ws)],
    ['summary', buildVerdict(model.verdict)],
    ['coverage', buildCoverage(model.coverage, theme)],
    ['architecture', buildArchitecture(model.architecture)],
    ['flow', buildFlow(model.flow)],
    ['lineage', buildLineage(model.lineage)],
    ['root-cause', buildRootCause(model.rootCause)],
    ['blast-radius', buildBlastRadius(model.blastRadius)],
    ['code', buildCodeAnalysis(model.codeAnalysis)],
    ['db-evidence', buildDbEvidence(model.dbEvidence)],
    ['stt', buildStt(model.sttMapping)],
    ['actions', buildActions(model.actions)],
    ['open-questions', buildOpenQuestions(model)]
  ];
  const custom = buildCustomSections(model.sections);
  const present = new Set(built.filter(([id, html]) => id && html).map(([id]) => id));
  const body = [...built.map(([, html]) => html), ...custom.map(s => s.html)].filter(Boolean).join('\n');

  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>${esc(title)} - ${esc(theme.brand.reportLabel)}</title>
<style>
${cssFor(theme)}
</style>
</head>
<body>
${buildNav(theme, ws.toolName, present, custom)}
<div class="container">
${body}
${buildFooter(model, ws, theme)}
</div>
</body>
</html>`;
}

function render({modelPath, outPath, themePath}) {
  const model = JSON.parse(fs.readFileSync(modelPath, 'utf8'));
  const theme = loadTheme(themePath);
  const html = generateHTML(model, theme);
  const unsafe = assertInert(html);
  if (unsafe.length) throw Object.assign(new Error(`refusing to write: active content survived neutralisation - ${unsafe.join('; ')}`), {exitCode: EXIT.unsafe});
  const target = outPath || path.join(path.dirname(modelPath), 'report.html');
  fs.writeFileSync(target, html, 'utf8');
  return {outPath: target, bytes: Buffer.byteLength(html, 'utf8')};
}

function openInBrowser(file) {
  const resolved = path.resolve(file);
  const child = process.platform === 'win32' ? spawn('cmd', ['/c', 'start', '', resolved], {detached: true, stdio: 'ignore', windowsHide: true})
    : process.platform === 'darwin' ? spawn('open', [resolved], {detached: true, stdio: 'ignore'})
    : spawn('xdg-open', [resolved], {detached: true, stdio: 'ignore'});
  child.once('error', (e) => console.error(`could not open ${resolved}: ${e.message}`));
  child.unref();
}

// ---------------------------------------------------------------------------
// CLI
// ---------------------------------------------------------------------------

function main(argv) {
  const positional = [];
  let themePath = null, open = false;
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--theme') themePath = argv[++i];
    else if (argv[i] === '--open') open = true;
    else if (argv[i] === '-h' || argv[i] === '--help') positional.length = 9;
    else positional.push(argv[i]);
  }
  if (positional.length < 1 || positional.length > 2) {
    console.error('Usage: node rca-report-generator.js <model.json> [output.html] [--theme <theme.json>] [--open]');
    console.error('  output.html defaults to report.html beside the model; theme defaults to theme.json beside this script.');
    console.error('  The model contract is in the header comment of this file; sample-model.json exercises every section.');
    process.exit(EXIT.args);
  }
  const [modelPath, outPath] = positional;
  if (!fs.existsSync(modelPath)) { console.error(`ERROR: model not found: ${modelPath}`); process.exit(EXIT.notFound); }
  if (!themePath) {
    const beside = path.join(__dirname, 'theme.json');
    themePath = fs.existsSync(beside) ? beside : null;
  } else if (!fs.existsSync(themePath)) { console.error(`ERROR: theme not found: ${themePath}`); process.exit(EXIT.notFound); }

  let result;
  try {
    result = render({modelPath, outPath, themePath});
  } catch (err) {
    console.error(`ERROR: ${err.message}`);
    process.exit(err.exitCode || (err instanceof SyntaxError ? EXIT.parse : EXIT.generate));
  }
  console.log(`report written: ${result.outPath} (${result.bytes} bytes; theme: ${themePath || 'built-in default'})`);
  if (open) openInBrowser(result.outPath);
  process.exit(EXIT.ok);
}

if (require.main === module) main(process.argv.slice(2));

module.exports = {generateHTML, render, loadTheme, cssFor, assertInert, DEFAULT_THEME};
