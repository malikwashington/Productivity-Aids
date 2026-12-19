#!/usr/bin/env node
'use strict';
/**
 * service.js - the service-skeleton contract on node:http, no dependencies.
 *
 * Answers "what is the least Node service an operator, a load balancer and a smoke test accept?".
 * Same contract as ../python/service.py (see ../README.md):
 *   GET /healthz, GET /readyz (pluggable checks), GET /version, /api/v1/items (GET, GET :id, POST)
 *   JSON-lines logs with correlation id (X-Correlation-ID | traceparent | minted), echoed back
 *   config validated at start (all errors, exit 2), request timeout, body cap (408/413)
 *   SIGTERM/SIGINT: readyz -> not_ready, wait drainDelayS, stop accepting, drain in-flight
 *
 * Usage:   node service.js [--config service.json] [--port N] [--check-config]
 * Env:     SERVICE_NAME SERVICE_VERSION SERVICE_COMMIT SERVICE_BUILD_TIME SERVICE_ENV
 *          SERVICE_HOST SERVICE_PORT SERVICE_LOG_LEVEL   (env wins over the file)
 * Exit:    0 clean shutdown, 2 invalid config.
 */
const http = require('node:http');
const fs = require('node:fs');
const crypto = require('node:crypto');

const DEFAULTS = {
  name: 'example-service', version: '0.0.0', commit: 'unknown', build_time: 'unknown',
  env: 'local', host: '127.0.0.1', port: 8080, log_level: 'info', request_timeout_s: 10,
  max_body_bytes: 65536, drain_delay_s: 0, shutdown_grace_s: 10,
};
const ENV_MAP = {
  SERVICE_NAME: 'name', SERVICE_VERSION: 'version', SERVICE_COMMIT: 'commit',
  SERVICE_BUILD_TIME: 'build_time', SERVICE_ENV: 'env', SERVICE_HOST: 'host',
  SERVICE_PORT: 'port', SERVICE_LOG_LEVEL: 'log_level',
};
const LEVELS = { debug: 10, info: 20, warn: 30, error: 40 };
const CID_OK = /^[A-Za-z0-9._:-]{1,128}$/;
const TRACEPARENT = /^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$/;

function validateConfig(raw) {
  const errors = [];
  for (const k of Object.keys(raw).sort()) if (!(k in DEFAULTS) && k !== '$comment') errors.push(`unknown key: ${k}`);
  const cfg = { ...DEFAULTS };
  for (const k of Object.keys(DEFAULTS)) if (k in raw) cfg[k] = raw[k];
  for (const k of ['name', 'version', 'commit', 'build_time', 'env', 'host']) {
    if (typeof cfg[k] !== 'string' || !cfg[k].trim()) errors.push(`${k}: must be a non-empty string`);
  }
  if (typeof cfg.name === 'string' && !/^[a-z][a-z0-9-]{0,62}$/.test(cfg.name)) {
    errors.push("name: lowercase letters, digits and '-', starting with a letter");
  }
  const port = Number(cfg.port);
  if (!Number.isInteger(port)) errors.push(`port: not an integer: ${JSON.stringify(cfg.port)}`);
  else if (port < 0 || port > 65535) errors.push('port: must be 0..65535');
  else cfg.port = port;
  if (!(cfg.log_level in LEVELS)) errors.push(`log_level: one of ${Object.keys(LEVELS).sort().join(', ')}`);
  for (const [k, lo] of [['request_timeout_s', 0.001], ['drain_delay_s', 0], ['shutdown_grace_s', 0]]) {
    const n = Number(cfg[k]);
    if (Number.isNaN(n)) errors.push(`${k}: not a number`);
    else if (n < lo) errors.push(`${k}: must be >= ${lo}`);
    else cfg[k] = n;
  }
  const mb = Number(cfg.max_body_bytes);
  if (!Number.isInteger(mb) || mb < 1) errors.push('max_body_bytes: integer >= 1');
  else cfg.max_body_bytes = mb;
  return { cfg, errors };
}

function loadConfig(path, env = process.env) {
  let raw = {};
  if (path) {
    try { raw = JSON.parse(fs.readFileSync(path, 'utf8')); } catch (e) {
      return { cfg: { ...DEFAULTS }, errors: [`config file ${path}: ${e.message}`] };
    }
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
      return { cfg: { ...DEFAULTS }, errors: [`config file ${path}: top level must be an object`] };
    }
  }
  for (const [v, k] of Object.entries(ENV_MAP)) if (env[v]) raw[k] = env[v];
  return validateConfig(raw);
}

function makeLogger(cfg, write = (s) => process.stdout.write(s)) {
  const threshold = LEVELS[cfg.log_level] || 20;
  return (level, msg, fields = {}) => {
    if (LEVELS[level] < threshold) return;
    const rec = { ts: new Date().toISOString(), level, msg, service: cfg.name, version: cfg.version, env: cfg.env };
    for (const [k, v] of Object.entries(fields)) if (v !== undefined && v !== null) rec[k] = v;
    write(JSON.stringify(rec) + '\n');
  };
}

function correlationFrom(headers) {
  const cid = String(headers['x-correlation-id'] || '').trim();
  if (CID_OK.test(cid)) return { cid, parent: null, source: 'header' };
  const m = TRACEPARENT.exec(String(headers.traceparent || '').trim().toLowerCase());
  if (m && m[1] !== '0'.repeat(32)) return { cid: m[1], parent: m[2], source: 'traceparent' };
  return { cid: crypto.randomUUID().replace(/-/g, ''), parent: null, source: 'minted' };
}

async function runChecks(checks) {
  const out = [];
  for (const [name, fn] of Object.entries(checks)) {
    const start = process.hrtime.bigint();
    let ok = false; let detail = '';
    try {
      const res = await fn();
      if (Array.isArray(res)) [ok, detail] = res; else ok = Boolean(res);
    } catch (e) { ok = false; detail = `${e.name}: ${e.message}`; }
    const ms = Number(process.hrtime.bigint() - start) / 1e6;
    out.push({ name, ok: Boolean(ok), ms: Math.round(ms * 100) / 100, detail: String(detail ?? '') });
  }
  return out;
}

function validateItem(body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return ['body: must be a JSON object'];
  const errs = Object.keys(body).filter((k) => !['name', 'quantity', 'tags'].includes(k)).sort()
    .map((k) => `${k}: unknown field`);
  if (typeof body.name !== 'string' || body.name.trim().length < 1 || body.name.trim().length > 100) {
    errs.push('name: required string, 1..100 characters');
  }
  if ('quantity' in body && (!Number.isInteger(body.quantity) || body.quantity < 0)) errs.push('quantity: integer >= 0');
  if ('tags' in body && (!Array.isArray(body.tags) || body.tags.length > 20
      || !body.tags.every((t) => typeof t === 'string' && t))) errs.push('tags: list of up to 20 non-empty strings');
  return errs;
}

class HttpError extends Error {
  constructor(status, message, errors) { super(message); this.status = status; this.errors = errors; }
}

function createService(cfg, { checks = {}, write } = {}) {
  const log = makeLogger(cfg, write);
  const items = new Map(); let nextId = 1;
  let draining = false; let inflight = 0;
  const routes = [];
  const route = (method, pattern, fn) => routes.push({ method, rx: new RegExp(`^${pattern}$`), fn });

  route('GET', '/healthz', () => [200, { status: 'ok' }]);
  route('GET', '/readyz', async () => {
    const results = await runChecks(checks);
    if (draining) results.unshift({ name: 'shutdown', ok: false, ms: 0, detail: 'draining' });
    const ok = results.every((r) => r.ok);
    return [ok ? 200 : 503, { status: ok ? 'ready' : 'not_ready', checks: results }];
  });
  route('GET', '/version', () => [200, { name: cfg.name, version: cfg.version, commit: cfg.commit, build_time: cfg.build_time }]);
  route('GET', '/api/v1/items', () => [200, { items: [...items.values()] }]);
  route('GET', '/api/v1/items/(\\d+)', (req, m) => {
    const it = items.get(Number(m[1]));
    if (!it) throw new HttpError(404, 'item not found');
    return [200, it];
  });
  route('POST', '/api/v1/items', async (req) => {
    const body = await readJson(req);
    const errs = validateItem(body);
    if (errs.length) throw new HttpError(400, 'invalid item', errs);
    const it = { id: nextId++, name: body.name, quantity: body.quantity ?? 0, tags: body.tags ?? [] };
    items.set(it.id, it);
    return [201, it];
  });

  function readJson(req) {
    const ctype = String(req.headers['content-type'] || '').split(';')[0].trim().toLowerCase();
    if (ctype !== 'application/json') return Promise.reject(new HttpError(415, 'Content-Type must be application/json'));
    const declared = Number(req.headers['content-length'] || 0);
    if (declared > cfg.max_body_bytes) return Promise.reject(new HttpError(413, `body exceeds ${cfg.max_body_bytes} bytes`));
    return new Promise((resolve, reject) => {
      const chunks = []; let size = 0;
      req.on('data', (c) => {
        size += c.length;
        if (size > cfg.max_body_bytes) { reject(new HttpError(413, `body exceeds ${cfg.max_body_bytes} bytes`)); req.pause(); return; }
        chunks.push(c);
      });
      req.on('end', () => {
        try { const t = Buffer.concat(chunks).toString('utf8'); resolve(t ? JSON.parse(t) : null); } catch (e) {
          reject(new HttpError(400, 'body is not valid JSON', [e.message]));
        }
      });
      req.on('error', reject);
    });
  }

  function resolve(method, path) {
    const allowed = new Set();
    for (const r of routes) {
      const m = r.rx.exec(path);
      if (m) { if (r.method === method) return { fn: r.fn, m }; allowed.add(r.method); }
    }
    if (allowed.size) throw new HttpError(405, 'method not allowed', [...allowed].sort());
    throw new HttpError(404, 'not found');
  }

  const server = http.createServer(async (req, res) => {
    const start = process.hrtime.bigint();
    const { cid, parent, source } = correlationFrom(req.headers);
    const span = crypto.randomBytes(8).toString('hex');
    const path = req.url.split('?')[0];
    inflight++;
    let status = 500; let body; let err;
    try {
      const { fn, m } = resolve(req.method, path);
      [status, body] = await fn(req, m);
    } catch (e) {
      if (e instanceof HttpError) {
        status = e.status; body = { error: e.message };
        if (e.errors) body[status === 405 ? 'allow' : 'errors'] = e.errors;
      } else { status = 500; body = { error: 'internal error' }; err = e; }
    }
    const payload = Buffer.from(JSON.stringify(body));
    const headers = {
      'Content-Type': 'application/json', 'Content-Length': payload.length, 'X-Correlation-ID': cid,
      'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
    };
    if (status === 405) headers.Allow = body.allow.join(', ');
    if (draining || status === 413) headers.Connection = 'close';
    res.writeHead(status, headers);
    res.end(req.method === 'HEAD' ? undefined : payload);
    inflight--;
    let level = status >= 500 ? 'error' : status >= 400 ? 'warn' : 'info';
    if ((path === '/healthz' || path === '/readyz') && status < 400) level = 'debug';
    const fields = {
      event: 'http.request', correlation_id: cid, span_id: span, parent_span_id: parent, cid_source: source,
      method: req.method, path, status, duration_ms: Math.round(Number(process.hrtime.bigint() - start) / 1e4) / 100,
    };
    if (err) { fields['err.type'] = err.name; fields['err.msg'] = err.message; }
    log(level, `${req.method} ${path} ${status}`, fields);
    if (inflight === 0 && draining) server.emit('drained');
  });
  server.requestTimeout = Math.round(cfg.request_timeout_s * 1000);
  server.headersTimeout = Math.min(server.requestTimeout, 60000);

  server.gracefulStop = async () => {
    draining = true;
    log('info', 'shutdown: readiness off', { event: 'shutdown.begin' });
    await new Promise((r) => setTimeout(r, cfg.drain_delay_s * 1000));
    const closed = new Promise((r) => server.close(() => r()));
    server.closeIdleConnections();
    const drained = inflight === 0 ? true : await Promise.race([
      new Promise((r) => server.once('drained', () => r(true))),
      new Promise((r) => setTimeout(() => r(false), cfg.shutdown_grace_s * 1000)),
    ]);
    if (!drained) server.closeAllConnections();
    await closed;
    log(drained ? 'info' : 'warn', 'shutdown: complete', { event: 'shutdown.end', drained, inflight });
    return drained;
  };
  server.log = log;
  return server;
}

function main(argv) {
  const args = { config: null, port: null, checkConfig: false };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--config') args.config = argv[++i];
    else if (argv[i] === '--port') args.port = argv[++i];
    else if (argv[i] === '--check-config') args.checkConfig = true;
    else { process.stderr.write(`unknown argument: ${argv[i]}\n`); return process.exit(2); }
  }
  const { cfg, errors } = loadConfig(args.config);
  if (args.port !== null) cfg.port = Number(args.port);
  if (errors.length) { for (const e of errors) process.stderr.write(`config error: ${e}\n`); return process.exit(2); }
  if (args.checkConfig) { process.stdout.write(JSON.stringify(cfg, null, 2) + '\n'); return undefined; }
  const server = createService(cfg, { checks: { config_loaded: () => [true, ''] } });
  server.listen(cfg.port, cfg.host, () => {
    server.log('info', `listening on ${cfg.host}:${server.address().port}`, { event: 'startup', port: server.address().port });
  });
  let stopping = false;
  const stop = () => { if (stopping) return; stopping = true; server.gracefulStop().then(() => process.exit(0)); };
  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);
  return server;
}

module.exports = { createService, validateConfig, loadConfig, correlationFrom, validateItem, runChecks };
if (require.main === module) main(process.argv.slice(2));
