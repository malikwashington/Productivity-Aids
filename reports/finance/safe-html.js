'use strict';
/**
 * safe-html.js - model markup through an allowlist, and an independent check of the finished page.
 *
 * sanitiseHtml / sanitiseCode / sanitiseSvg rebuild their input from scratch: an element on the allowlist is
 * written back with only its allowed attributes, each value decoded and then escaped, and a URL kept only when
 * it is relative or http(s)/mailto/tel. Any other tag is shown as text (SVG: dropped); comments are dropped.
 * Because nothing is copied through raw, the browser reads the output the same way this file does.
 *
 * checkPage parses the finished page on its own and lists what a browser could run: on* attributes, unsafe
 * URLs, script-capable or raw-text elements outside <head>, comments, and markup a browser would split
 * differently (an attribute straight after a closing quote, a tag cut off at the end). It shares the
 * tokenizer with the sanitiser, not its rules: it does not know what the allowlist allows.
 *
 * The tokenizer follows the tag and attribute states of the WHATWG HTML tokenizer.
 */

const WS = new Set(['\t', '\n', '\f', '\r', ' ']);
const isAlpha = (c) => c !== undefined && /^[A-Za-z]$/.test(c);

const escapeText = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

// Named references that decode to ASCII (the only ones that can spell a URL scheme), plus nbsp.
const NAMED = {
  tab: '\t', newline: '\n', excl: '!', quot: '"', num: '#', dollar: '$', percnt: '%', amp: '&', apos: "'",
  lpar: '(', rpar: ')', ast: '*', midast: '*', plus: '+', comma: ',', period: '.', sol: '/', colon: ':',
  semi: ';', lt: '<', equals: '=', gt: '>', quest: '?', commat: '@', lsqb: '[', lbrack: '[', bsol: '\\',
  rsqb: ']', rbrack: ']', hat: '^', lowbar: '_', underbar: '_', grave: '`', diacriticalgrave: '`',
  lcub: '{', lbrace: '{', verbar: '|', vert: '|', verticalline: '|', rcub: '}', rbrace: '}', nbsp: ' '
};
const fromCode = (n) => (Number.isFinite(n) && n > 0 && n <= 0x10ffff && !(n >= 0xd800 && n <= 0xdfff))
  ? String.fromCodePoint(n) : '�';
const decodeRefs = (s) => s.replace(/&(?:#[xX]([0-9a-fA-F]+);?|#(\d+);?|([A-Za-z][A-Za-z0-9]*);)/g, (m, hex, dec, name) => {
  if (hex !== undefined) return fromCode(parseInt(hex, 16));
  if (dec !== undefined) return fromCode(parseInt(dec, 10));
  const c = NAMED[name.toLowerCase()];
  return c === undefined ? m : c;
});

// ---------------------------------------------------------------------------------------------- tokenizer

function readTag(src, lt, isEnd) {
  const n = src.length;
  let p = lt + (isEnd ? 2 : 1);
  const tag = {type: isEnd ? 'end' : 'start', name: '', attrs: [], selfClosing: false, quirks: [], start: lt, end: n, eof: false};
  while (p < n && !WS.has(src[p]) && src[p] !== '/' && src[p] !== '>') tag.name += src[p++].toLowerCase();
  let attr = null, state = 'before';
  const finish = () => {
    if (!attr) return;
    attr.value = decodeRefs(attr.value);
    if (tag.attrs.some((a) => a.name === attr.name)) tag.quirks.push(`duplicate attribute ${attr.name}`);
    else tag.attrs.push(attr);
    attr = null;
  };
  while (p < n) {
    const c = src[p];
    switch (state) {
      case 'before':
        if (WS.has(c)) { p++; break; }
        if (c === '/') { p++; state = 'selfClosing'; break; }
        if (c === '>') { tag.end = p + 1; return tag; }
        attr = {name: c === '=' ? '=' : '', value: '', hasValue: false};
        if (c === '=') { tag.quirks.push('attribute name starts with ='); p++; }
        state = 'name';
        break;
      case 'name':
        if (WS.has(c) || c === '/' || c === '>') { state = 'afterName'; break; }
        if (c === '=') { p++; state = 'beforeValue'; break; }
        if (c === '"' || c === "'" || c === '<') tag.quirks.push(`${JSON.stringify(c)} in attribute name`);
        attr.name += c.toLowerCase(); p++;
        break;
      case 'afterName':
        if (WS.has(c)) { p++; break; }
        if (c === '/') { finish(); p++; state = 'selfClosing'; break; }
        if (c === '=') { p++; state = 'beforeValue'; break; }
        if (c === '>') { finish(); tag.end = p + 1; return tag; }
        finish(); state = 'before';
        break;
      case 'beforeValue':
        if (WS.has(c)) { p++; break; }
        attr.hasValue = true;
        if (c === '"' || c === "'") {
          const close = src.indexOf(c, p + 1);
          if (close < 0) { p = n; break; }
          attr.value = src.slice(p + 1, close); p = close + 1; finish(); state = 'afterQuoted';
          break;
        }
        if (c === '>') { finish(); tag.end = p + 1; return tag; }
        state = 'unquoted';
        break;
      case 'unquoted':
        if (WS.has(c)) { finish(); p++; state = 'before'; break; }
        if (c === '>') { finish(); tag.end = p + 1; return tag; }
        if ('"\'<=`'.includes(c)) tag.quirks.push(`${JSON.stringify(c)} in unquoted attribute value`);
        attr.value += c; p++;
        break;
      case 'afterQuoted':
        if (WS.has(c)) { p++; state = 'before'; break; }
        if (c === '/') { p++; state = 'selfClosing'; break; }
        if (c === '>') { tag.end = p + 1; return tag; }
        // The browser starts a new attribute right here: <img src="x"onerror=...> has an onerror.
        tag.quirks.push('no space between attributes');
        state = 'before';
        break;
      case 'selfClosing':
        if (c === '>') { tag.selfClosing = true; tag.end = p + 1; return tag; }
        tag.quirks.push('stray / in tag');
        state = 'before';
        break;
    }
  }
  tag.eof = true;   // a browser drops a tag that is still open at the end of the input
  tag.quirks.push('tag not closed before the end');
  return tag;
}

function readComment(src, lt) {
  const n = src.length;
  if (src.startsWith('<!--', lt)) {
    const body = lt + 4;
    if (src[body] === '>') return body + 1;
    if (src.startsWith('->', body)) return body + 2;
    const ends = [src.indexOf('-->', body), src.indexOf('--!>', body)].filter((x) => x >= 0);
    if (!ends.length) return n;
    const at = Math.min(...ends);
    return at + (src.startsWith('-->', at) ? 3 : 4);
  }
  const gt = src.indexOf('>', lt);   // <!x>, <?x>, </ x>: bogus comments, closed by the next >
  return gt < 0 ? n : gt + 1;
}

// Elements whose content a browser reads as text up to the matching end tag (in HTML content).
const RAW_TEXT = new Set(['script', 'style', 'xmp', 'iframe', 'noembed', 'noframes', 'noscript', 'textarea', 'title']);

/**
 * Tokens: {type: 'text'|'start'|'end'|'comment'|'doctype', raw, ...}. With rawText, the content of
 * RAW_TEXT elements is one text token (and <plaintext> takes the rest), as a browser reads a page.
 */
function tokenize(src, {rawText = false} = {}) {
  const out = [];
  const n = src.length;
  let i = 0, textStart = 0;
  const text = (end) => { if (end > textStart) out.push({type: 'text', raw: src.slice(textStart, end)}); };
  const push = (tok) => { text(tok.start); tok.raw = src.slice(tok.start, tok.end); out.push(tok); i = textStart = tok.end; };
  while (i < n) {
    if (src[i] !== '<') { i++; continue; }
    const c = src[i + 1];
    if (isAlpha(c) || (c === '/' && isAlpha(src[i + 2]))) {
      const tag = readTag(src, i, c === '/');
      push(tag);
      if (rawText && tag.type === 'start' && !tag.eof) {
        if (tag.name === 'plaintext') { i = n; break; }
        if (RAW_TEXT.has(tag.name)) {
          const re = new RegExp(`</${tag.name}(?=[\\t\\n\\f\\r />])`, 'ig');
          re.lastIndex = i;
          const m = re.exec(src);
          i = m ? m.index : n;
        }
      }
      continue;
    }
    if (c === '!' || c === '?' || c === '/') {
      if (c === '/' && src[i + 2] === undefined) { i++; continue; }   // '</' at the end is text
      const doctype = /^<!doctype/i.test(src.slice(i, i + 9));
      push({type: doctype ? 'doctype' : 'comment', start: i, end: readComment(src, i)});
      continue;
    }
    i++;
  }
  text(n);
  return out;
}

// ---------------------------------------------------------------------------------------------- URLs

const SAFE_SCHEMES = new Set(['http', 'https', 'mailto', 'tel']);
// As a browser reads a URL: leading/trailing controls and spaces go, tabs and newlines anywhere go.
const urlScheme = (value) => {
  const v = value.replace(/^[\u0000- ]+|[\u0000- ]+$/g, '').replace(/[\t\n\r]/g, '');
  const m = /^([a-zA-Z][a-zA-Z0-9+.-]*):/.exec(v);
  return m ? m[1].toLowerCase() : '';
};
const safeUrl = (value) => { const s = urlScheme(value); return !s || SAFE_SCHEMES.has(s); };

// ---------------------------------------------------------------------------------------------- sanitiser

const GLOBAL_ATTRS = ['class', 'title'];
const URL_ATTRS = new Set(['href', 'src']);
const HTML_ALLOWED = {
  p: [], br: [], hr: [], h1: [], h2: [], h3: [], h4: [], h5: [], h6: [], div: [], span: [],
  ul: [], ol: ['start', 'type'], li: ['value'], dl: [], dt: [], dd: [], blockquote: [], pre: [], code: [],
  em: [], strong: [], b: [], i: [], u: [], s: [], del: [], ins: [], sub: [], sup: [], small: [], mark: [],
  kbd: [], samp: [], var: [], abbr: [], q: [], wbr: [], details: ['open'], summary: [],
  table: [], caption: [], thead: [], tbody: [], tfoot: [], tr: [], colgroup: ['span'], col: ['span'],
  th: ['align', 'colspan', 'rowspan', 'scope'], td: ['align', 'colspan', 'rowspan'],
  a: ['href'], img: ['src', 'alt', 'width', 'height'],
  input: ['type', 'checked', 'disabled']   // GitHub-style task lists from marked
};
// Raw code blocks: the syntax-highlight spans and simple emphasis.
const CODE_ALLOWED = {span: [], b: [], strong: [], i: [], em: [], u: [], mark: [], br: []};

function emitTag(tok, name, allowed, attrCase = {}) {
  if (tok.type === 'end') return `</${name}>`;
  const keep = new Set([...GLOBAL_ATTRS, ...allowed]);
  const attrs = tok.attrs.filter((a) => keep.has(a.name) && !(URL_ATTRS.has(a.name) && !safeUrl(a.value)));
  if (name === 'input') {
    if (!attrs.some((a) => a.name === 'type' && a.value.toLowerCase() === 'checkbox')) return null;
    if (!attrs.some((a) => a.name === 'disabled')) attrs.push({name: 'disabled', value: ''});
  }
  return `<${name}${attrs.map((a) => ` ${attrCase[a.name] || a.name}="${escapeText(a.value)}"`).join('')}>`;
}

function sanitise(src, allowed) {
  let out = '';
  for (const tok of tokenize(String(src === null || src === undefined ? '' : src))) {
    if (tok.type === 'text') out += tok.raw.replace(/</g, '&lt;').replace(/>/g, '&gt;');
    else if (tok.type === 'start' || tok.type === 'end') {
      const ok = !tok.eof && Object.prototype.hasOwnProperty.call(allowed, tok.name);
      const html = ok ? emitTag(tok, tok.name, allowed[tok.name]) : null;
      out += html === null ? escapeText(tok.raw) : html;
    }
    // comments and doctypes are dropped
  }
  return out;
}

const sanitiseHtml = (html) => sanitise(html, HTML_ALLOWED);
const sanitiseCode = (code) => sanitise(code, CODE_ALLOWED);

// SVG: names are case-sensitive, so the allowlist maps the tokenizer's lower case back.
const SVG_ELEMENTS = ['svg', 'g', 'defs', 'path', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon',
  'text', 'tspan', 'linearGradient', 'radialGradient', 'stop', 'clipPath', 'mask'];
const SVG_ATTRS = ['id', 'class', 'x', 'y', 'x1', 'y1', 'x2', 'y2', 'cx', 'cy', 'r', 'rx', 'ry', 'fx', 'fy',
  'width', 'height', 'd', 'points', 'viewBox', 'preserveAspectRatio', 'xmlns', 'version', 'transform',
  'fill', 'fill-opacity', 'fill-rule', 'clip-rule', 'clip-path', 'mask', 'opacity', 'stroke', 'stroke-width',
  'stroke-linecap', 'stroke-linejoin', 'stroke-miterlimit', 'stroke-dasharray', 'stroke-dashoffset',
  'stroke-opacity', 'gradientUnits', 'gradientTransform', 'spreadMethod', 'offset', 'stop-color',
  'stop-opacity', 'font-family', 'font-size', 'font-weight', 'font-style', 'text-anchor',
  'dominant-baseline', 'letter-spacing', 'role', 'aria-label', 'aria-hidden', 'focusable'];
const SVG_NAME = Object.fromEntries(SVG_ELEMENTS.map((e) => [e.toLowerCase(), e]));
const SVG_ATTR_NAME = Object.fromEntries(SVG_ATTRS.map((a) => [a.toLowerCase(), a]));
// url() only to an id inside the same SVG (gradients, clip paths); no external references.
const svgValueOk = (v) => !/url\s*\(/i.test(v.replace(/url\(\s*#[\w.-]+\s*\)/gi, ''));

/** An inline SVG logo through the SVG allowlist; other elements, text and comments are dropped. */
function sanitiseSvg(svg) {
  const open = [];
  let out = '';
  for (const tok of tokenize(String(svg === null || svg === undefined ? '' : svg))) {
    if ((tok.type !== 'start' && tok.type !== 'end') || tok.eof || !SVG_NAME[tok.name]) continue;
    const name = SVG_NAME[tok.name];
    if (tok.type === 'end') {
      const at = open.lastIndexOf(name);
      if (at < 0) continue;
      while (open.length > at) out += `</${open.pop()}>`;
      continue;
    }
    const attrs = tok.attrs.filter((a) => SVG_ATTR_NAME[a.name] && svgValueOk(a.value));
    out += `<${name}${attrs.map((a) => ` ${SVG_ATTR_NAME[a.name]}="${escapeText(a.value)}"`).join('')}${tok.selfClosing ? '/>' : '>'}`;
    if (!tok.selfClosing) open.push(name);
  }
  while (open.length) out += `</${open.pop()}>`;
  return out;
}

// ---------------------------------------------------------------------------------------------- page check

// Elements that run script, load a document or plugin, submit, or change how the rest is read.
const NEVER = new Set(['script', 'iframe', 'frame', 'frameset', 'object', 'embed', 'applet', 'form', 'button',
  'base', 'link', 'template', 'xmp', 'noembed', 'noframes', 'noscript', 'plaintext', 'textarea', 'select',
  'portal', 'math', 'foreignobject', 'animate', 'animatemotion', 'animatetransform', 'set', 'handler',
  'listener', 'isindex', 'keygen']);
const HEAD_ONLY = new Set(['style', 'title', 'meta']);
const isUrlAttr = (name) => /(?:^|:)(?:href|src|action|formaction|srcset|poster|background|data|codebase|cite|ping|longdesc|lowsrc|dynsrc|usemap|manifest|archive|classid|profile)$/.test(name)
  || /(?:href|src)$/.test(name);

/** What a browser could run in a finished page; [] when none. Independent of the sanitiser's allowlists. */
function checkPage(html) {
  const failures = [];
  const fail = (what, tok) => failures.push(`${what}: ${JSON.stringify(tok.raw.slice(0, 120))}`);
  let inBody = false;
  const toks = tokenize(String(html), {rawText: true});
  toks.forEach((tok, idx) => {
    if (tok.type === 'doctype') { if (idx !== 0) fail('doctype inside the page', tok); return; }
    if (tok.type === 'comment') { fail('comment or bogus markup', tok); return; }
    if (tok.type !== 'start' && tok.type !== 'end') return;
    if (tok.quirks.length) fail(`ambiguous markup (${tok.quirks.join(', ')})`, tok);
    if (tok.type === 'end') return;
    const name = tok.name;
    if (name === 'body') inBody = true;
    if (NEVER.has(name)) fail(`<${name}> element`, tok);
    if (HEAD_ONLY.has(name) && inBody) fail(`<${name}> outside <head>`, tok);
    if (name === 'meta' && tok.attrs.some((a) => a.name === 'http-equiv')) fail('<meta http-equiv>', tok);
    if (name === 'input' && !tok.attrs.some((a) => a.name === 'type' && a.value.toLowerCase() === 'checkbox')) fail('<input> other than a checkbox', tok);
    for (const a of tok.attrs) {
      if (/^on/.test(a.name)) fail(`event-handler attribute ${a.name}`, tok);
      else if (isUrlAttr(a.name)) {
        const urls = a.name === 'srcset' ? a.value.split(',').map((u) => u.trim().split(/\s+/)[0]) : [a.value];
        if (!urls.every(safeUrl)) fail(`${urlScheme(urls.find((u) => !safeUrl(u)))}: URL in ${a.name}`, tok);
      } else if (a.name === 'style' && /url\s*\(|expression\s*\(|@import/i.test(a.value)) fail('url() or expression() in a style attribute', tok);
    }
  });
  return failures;
}

module.exports = {sanitiseHtml, sanitiseCode, sanitiseSvg, checkPage, tokenize};
