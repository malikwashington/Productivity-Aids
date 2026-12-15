// brand.logoSvg goes through the SVG allowlist; safe-html.js must stay the same as root-cause's copy.
require('./marked-stub');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const DIR = path.resolve(__dirname, '..');
const {generateHTML, assertInert, loadTheme} = require(path.join(DIR, 'rca-report-generator.js'));
const MODEL = {workspace: {toolName: 'T'}, meta: {title: 'logo', generated: '2026-01-01'}};
const withLogo = (svg) => generateHTML(MODEL, {brand: {name: 'Co', logoSvg: svg}});
const nav = (html) => html.slice(html.indexOf('<nav>'), html.indexOf('</nav>'));

const HOSTILE = [
  '<svg onload="alert(1)"><rect width="4" height="4"/></svg>',
  '<svg><image href="x"onerror="alert(1)"/></svg>',
  '<svg><rect width="4"onclick="alert(1)"/></svg>',
  '<svg><script>alert(1)</script></svg>',
  '<svg><a href="javascript:alert(1)"><rect/></a></svg>',
  '<svg><foreignObject><img src=x onerror=alert(1)></foreignObject></svg>',
  '<svg><animate attributeName="href" to="javascript:alert(1)"/></svg>',
  '<svg><style>@import url(http://example.invalid/x.css)</style></svg>',
];

for (const svg of HOSTILE) {
  test(`hostile logo is made safe: ${svg}`, () => {
    const html = withLogo(svg);
    assert.deepEqual(assertInert(html), []);
    assert.doesNotMatch(nav(html), /\son[a-z]+=|javascript:|<script|<image|<foreignObject|<animate|<style|<a /i);
  });
}

test('the example logo renders unchanged in shape', () => {
  const theme = loadTheme(path.join(DIR, 'themes', 'logo-example.json'));
  const html = generateHTML(MODEL, theme);
  assert.deepEqual(assertInert(html), []);
  assert.match(nav(html), /<svg width="24" height="24" viewBox="0 0 24 24" fill="none" xmlns="http:\/\/www.w3.org\/2000\/svg"><rect x="3" y="12" width="4" height="9" fill="white"\/>/);
  assert.equal((nav(html).match(/<rect /g) || []).length, 3);
});

test('safe-html.js is the same file as in root-cause', () => {
  const mine = fs.readFileSync(path.join(DIR, 'safe-html.js'), 'utf8');
  const theirs = fs.readFileSync(path.join(DIR, '..', 'root-cause', 'safe-html.js'), 'utf8');
  assert.equal(mine, theirs);
});
