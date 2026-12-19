'use strict';
// Run: node --test node/log_kit.test.js   (from the module folder). Offline.
const test = require('node:test');
const assert = require('node:assert');
const http = require('node:http');
const path = require('node:path');
const fs = require('node:fs');
const lk = require('./log_kit.js');

const cases = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'tests', 'redaction_cases.json'), 'utf8'));
const capture = () => { const lines = []; return { lines, write: (s) => lines.push(JSON.parse(s)) }; };

test('shared redaction cases', () => {
  const r = lk.Redactor.fromConfig(JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'log-kit.example.json'), 'utf8')));
  for (const c of cases.text) {
    const out = r.text(c.in);
    if (c.equals !== undefined) assert.strictEqual(out, c.equals, c.in);
    if (c.contains) assert.ok(out.includes(c.contains), `${c.in} -> ${out}`);
    if (c.not_contains) assert.ok(!out.includes(c.not_contains), `${c.in} -> ${out}`);
  }
  for (const k of cases.keys.denied) assert.ok(r.keyDenied(k), k);
  for (const k of cases.keys.allowed) assert.ok(!r.keyDenied(k), k);
});

test('schema fields, redaction of fields, err.*', () => {
  const cap = capture();
  const log = lk.createLogger({ service: 'svc', version: '1.0.0', env: 'test', write: cap.write, level: 'debug' });
  log.info('hello', { event: 'greet', password: 'x', nested: { api_key: 'y', ok: 1 }, level: 'spoof' });
  log.error('boom', { err: new Error('failed with token=abc123') });
  const [a, b] = cap.lines;
  assert.match(a.ts, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);
  assert.deepStrictEqual([a.level, a.msg, a.service, a.version, a.env, a.event], ['info', 'hello', 'svc', '1.0.0', 'test', 'greet']);
  assert.strictEqual(a.password, '[REDACTED]');
  assert.deepStrictEqual(a.nested, { api_key: '[REDACTED]', ok: 1 });
  assert.strictEqual(b['err.type'], 'Error');
  assert.ok(!b['err.msg'].includes('abc123'));
  assert.ok(b['err.stack'].length > 0);
});

test('AsyncLocalStorage carries correlation across awaits and timers', async () => {
  const cap = capture();
  const log = lk.createLogger({ service: 'svc', write: cap.write });
  await lk.withCorrelation('cid-1', async () => {
    await new Promise((r) => setTimeout(r, 5));
    log.info('after await');
    await Promise.all([1, 2].map(async (i) => { await null; log.info(`branch ${i}`); }));
  });
  log.info('outside');
  assert.deepStrictEqual(cap.lines.map((l) => l.correlation_id), ['cid-1', 'cid-1', 'cid-1', undefined]);
});

test('traceparent accepted, headers propagated', () => {
  const tp = '00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01';
  lk.withCorrelation({ traceparent: tp }, () => {
    const c = lk.current();
    assert.strictEqual(c.correlationId, '4bf92f3577b34da6a3ce929d0e0e4736');
    assert.strictEqual(c.parentSpanId, '00f067aa0ba902b7');
    const h = lk.outgoingHeaders();
    assert.strictEqual(h['X-Correlation-ID'], c.correlationId);
    assert.match(h.traceparent, new RegExp(`^00-${c.correlationId}-${c.spanId}-01$`));
  });
  lk.withCorrelation('not-hex-id', () => {
    assert.match(lk.outgoingHeaders().traceparent, /^00-[0-9a-f]{32}-[0-9a-f]{16}-01$/);
  });
  assert.strictEqual(lk.fromHeaders({ 'X-Correlation-ID': 'bad id<>' }).source, 'minted');
});

test('httpMiddleware echoes id; fetchWithContext propagates it downstream', async () => {
  const cap = capture();
  const log = lk.createLogger({ service: 'svc', write: cap.write });
  let seen = null;
  const downstream = http.createServer((req, res) => { seen = req.headers['x-correlation-id']; res.end('{}'); });
  await new Promise((r) => downstream.listen(0, '127.0.0.1', r));
  const dsUrl = `http://127.0.0.1:${downstream.address().port}/`;
  const front = http.createServer(lk.httpMiddleware(log, async (req, res) => {
    await lk.fetchWithContext(dsUrl).then((r) => r.text());
    log.info('handled', { event: 'work' });
    res.end('{"ok":true}');
  }));
  await new Promise((r) => front.listen(0, '127.0.0.1', r));
  try {
    const res = await fetch(`http://127.0.0.1:${front.address().port}/x`, { headers: { 'X-Correlation-ID': 'abc-123' } });
    await res.text();
    assert.strictEqual(res.headers.get('x-correlation-id'), 'abc-123');
    assert.strictEqual(seen, 'abc-123');
    await new Promise((r) => setTimeout(r, 20));
    assert.ok(cap.lines.some((l) => l.event === 'http.request' && l.correlation_id === 'abc-123' && l.status === 200));
    assert.ok(cap.lines.some((l) => l.event === 'work' && l.correlation_id === 'abc-123'));
  } finally {
    front.close(); downstream.close();
  }
});

test('timed logs duration and rethrows', async () => {
  const cap = capture();
  const log = lk.createLogger({ service: 'svc', write: cap.write });
  assert.strictEqual(await lk.timed(log, 'op', async () => 7), 7);
  await assert.rejects(lk.timed(log, 'op2', async () => { throw new TypeError('nope'); }));
  assert.strictEqual(typeof cap.lines[0].duration_ms, 'number');
  assert.deepStrictEqual([cap.lines[1].level, cap.lines[1]['err.type']], ['error', 'TypeError']);
});
