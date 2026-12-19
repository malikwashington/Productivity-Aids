'use strict';
// Service contract tests for {{name}}: offline, ephemeral port, no dependencies.
// Run: node --test tests/service.test.js   (or: python ci.py --stage test)
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const { createService, loadConfig, validateConfig } = require('../src/service.js');
const lk = require('../src/log_kit.js');

function start() {
  const { cfg, errors } = loadConfig(path.join(__dirname, '..', 'service.json'));
  assert.deepStrictEqual(errors, []);
  const server = createService(cfg, { checks: { config_loaded: () => [true, ''] }, write: () => {} });
  return new Promise((r) => server.listen(0, '127.0.0.1', () => r({ server, base: `http://127.0.0.1:${server.address().port}` })));
}

async function call(base, p, opts = {}) {
  const res = await fetch(base + p, opts);
  const text = await res.text();
  return { status: res.status, headers: res.headers, body: text ? JSON.parse(text) : null };
}

test('health, readiness and version contract', async () => {
  const { server, base } = await start();
  try {
    assert.strictEqual((await call(base, '/healthz')).body.status, 'ok');
    assert.strictEqual((await call(base, '/readyz')).body.status, 'ready');
    const v = await call(base, '/version');
    assert.strictEqual(v.status, 200);
    assert.strictEqual(v.body.name, '{{name}}');
    const c = await call(base, '/healthz', { headers: { 'X-Correlation-ID': 'test-123' } });
    assert.strictEqual(c.headers.get('x-correlation-id'), 'test-123');
    const bad = await call(base, '/api/v1/items', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    assert.strictEqual(bad.status, 400);
  } finally {
    await new Promise((r) => server.close(r));
  }
});

test('unknown config key fails fast', () => {
  const { errors } = validateConfig({ name: '{{name}}', surprise: 1 });
  assert.ok(errors.some((e) => e.startsWith('unknown key')));
});

test('log lines are JSON with secrets redacted', () => {
  const lines = [];
  const value = ['redact', 'me'].join('-');
  const log = lk.createLogger({ service: '{{name}}', version: '{{version}}', env: 'test', write: (s) => lines.push(s) });
  log.info('hello', { event: 'test.hello', password: value });
  const all = lines.join('');
  assert.ok(all.includes('test.hello'), all);
  assert.ok(!all.includes(value), all);
});
