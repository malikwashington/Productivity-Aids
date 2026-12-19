'use strict';
// Run: node --test node/service.test.js    (from the module folder). Offline: binds 127.0.0.1 on an ephemeral port.
const test = require('node:test');
const assert = require('node:assert');
const { createService, validateConfig, correlationFrom } = require('./service.js');

function start(checks = { config_loaded: () => [true, ''] }, overrides = {}) {
  const { cfg, errors } = validateConfig({ port: 0, version: '1.2.3', commit: 'abc1234', build_time: '2026-01-01T00:00:00Z', ...overrides });
  assert.deepStrictEqual(errors, []);
  const lines = [];
  const server = createService(cfg, { checks, write: (s) => lines.push(JSON.parse(s)) });
  return new Promise((r) => server.listen(0, '127.0.0.1', () => r({ server, lines, base: `http://127.0.0.1:${server.address().port}` })));
}

async function call(base, path, opts = {}) {
  const res = await fetch(base + path, opts);
  const text = await res.text();
  return { status: res.status, headers: res.headers, body: text ? JSON.parse(text) : null };
}

test('config: every error is listed', () => {
  const { errors } = validateConfig({ port: 'x', name: 'Bad Name', log_level: 'loud', max_body_bytes: 0, extra: 1 });
  assert.ok(errors.length >= 5, errors.join('\n'));
  assert.ok(errors.some((e) => e.startsWith('unknown key: extra')));
});

test('correlation: header, traceparent, minted', () => {
  assert.strictEqual(correlationFrom({ 'x-correlation-id': 'abc-1' }).cid, 'abc-1');
  const tp = correlationFrom({ traceparent: '00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01' });
  assert.strictEqual(tp.cid, '4bf92f3577b34da6a3ce929d0e0e4736');
  assert.strictEqual(tp.parent, '00f067aa0ba902b7');
  const bad = correlationFrom({ 'x-correlation-id': 'has spaces<script>' });
  assert.strictEqual(bad.source, 'minted');
  assert.match(bad.cid, /^[0-9a-f]{32}$/);
});

test('contract endpoints, items, errors, shutdown', async () => {
  let depOk = true;
  const { server, lines, base } = await start({ db: () => [depOk, depOk ? '' : 'down'] }, { log_level: 'debug' });
  try {
    let r = await call(base, '/healthz', { headers: { 'X-Correlation-ID': 'cid-123' } });
    assert.strictEqual(r.status, 200);
    assert.deepStrictEqual(r.body, { status: 'ok' });
    assert.strictEqual(r.headers.get('x-correlation-id'), 'cid-123');

    r = await call(base, '/readyz');
    assert.strictEqual(r.status, 200);
    assert.strictEqual(r.body.status, 'ready');
    assert.deepStrictEqual(Object.keys(r.body.checks[0]).sort(), ['detail', 'ms', 'name', 'ok']);
    depOk = false;
    r = await call(base, '/readyz');
    assert.strictEqual(r.status, 503);
    assert.strictEqual(r.body.status, 'not_ready');
    depOk = true;

    r = await call(base, '/version');
    assert.deepStrictEqual(r.body, { name: 'example-service', version: '1.2.3', commit: 'abc1234', build_time: '2026-01-01T00:00:00Z' });

    const post = (b, ct = 'application/json') => call(base, '/api/v1/items', { method: 'POST', headers: { 'Content-Type': ct }, body: b });
    r = await post(JSON.stringify({ name: 'widget', quantity: 3, tags: ['a'] }));
    assert.strictEqual(r.status, 201);
    assert.strictEqual(r.body.id, 1);
    r = await post(JSON.stringify({ quantity: -1, colour: 'x' }));
    assert.strictEqual(r.status, 400);
    assert.strictEqual(r.body.errors.length, 3);
    r = await post('{not json');
    assert.strictEqual(r.status, 400);
    r = await post('{}', 'text/plain');
    assert.strictEqual(r.status, 415);
    r = await post(JSON.stringify({ name: 'x'.repeat(70000) }));
    assert.strictEqual(r.status, 413);

    r = await call(base, '/api/v1/items');
    assert.strictEqual(r.body.items.length, 1);
    r = await call(base, '/api/v1/items/1');
    assert.strictEqual(r.body.name, 'widget');
    r = await call(base, '/api/v1/items/99');
    assert.strictEqual(r.status, 404);
    r = await call(base, '/healthz', { method: 'DELETE' });
    assert.strictEqual(r.status, 405);
    assert.strictEqual(r.headers.get('allow'), 'GET');

    const logged = lines.find((l) => l.correlation_id === 'cid-123');
    assert.ok(logged && logged.event === 'http.request' && typeof logged.duration_ms === 'number');
  } finally {
    assert.strictEqual(await server.gracefulStop(), true);
  }
  assert.ok(lines.some((l) => l.event === 'shutdown.end' && l.drained === true));
});
