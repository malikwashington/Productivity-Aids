'use strict';
/**
 * log_kit.js - JSON-lines logging for Node services, per ../SCHEMA.md. No dependencies.
 *
 * Answers "how do I get one greppable, joinable, secret-free log line per event, with the same
 * correlation id across every async hop and every downstream service?".
 *
 *   const lk = require('./log_kit');
 *   const log = lk.createLogger({ service: 'orders-api', version: '1.4.0', env: 'prod' });
 *   http.createServer(lk.httpMiddleware(log, async (req, res) => {
 *     log.info('order accepted', { event: 'order.accepted', order_id: 42 });  // carries correlation_id
 *     await lk.timed(log, 'db.query', () => db.query(...));                   // logs duration_ms
 *     await lk.fetchWithContext('https://downstream.example.com/x');           // propagates the id
 *   }));
 *
 * Correlation context lives in AsyncLocalStorage, so it follows awaits, timers and callbacks
 * without being passed around. Redaction mirrors python/log_kit.py and uses the same config.
 */
const { AsyncLocalStorage } = require('node:async_hooks');
const crypto = require('node:crypto');
const fs = require('node:fs');

const REDACTED = '[REDACTED]';
const DEFAULT_DENY_KEYS = ['password', 'passwd', 'pwd', 'secret', 'token', 'authorization', 'api_key', 'apikey',
  'cookie', 'set-cookie', 'private_key', 'client_secret', 'credential', 'session', 'ssn', 'x-api-key'];
const DEFAULT_ALLOW_KEYS = ['token_count', 'tokens', 'input_tokens', 'output_tokens', 'session_count'];
const DEFAULT_VALUE_PATTERNS = [
  String.raw`\bbearer\s+[a-z0-9._~+/=-]{8,}`,
  String.raw`\b(proxy-)?authorization\s*[:=]\s*\S+(\s+[a-z0-9._~+/=-]{8,})?`,
  String.raw`\beyJ[a-z0-9_-]{5,}\.[a-z0-9_-]{5,}\.[a-z0-9_-]{5,}`,
  String.raw`\bAKIA[0-9A-Z]{16}\b`,
  String.raw`\bgh[pousr]_[a-z0-9]{30,}`,
  String.raw`\bxox[abprs]-[a-z0-9-]{10,}`,
  String.raw`\bsk-[a-z0-9_-]{20,}`,
  String.raw`-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)`,
  String.raw`\b(password|passwd|pwd|secret|token|api[_-]?key)\s*[=:]\s*[^\s,;&"']+`,
  String.raw`\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^@\s/]+@`,
];
const LEVELS = { debug: 10, info: 20, warn: 30, error: 40, fatal: 50 };
const CID_OK = /^[A-Za-z0-9._:-]{1,128}$/;
const TRACEPARENT = /^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$/;
const CORE = new Set(['ts', 'level', 'msg', 'service', 'version', 'env']);

const store = new AsyncLocalStorage();
const norm = (k) => String(k).toLowerCase().replace(/[-_\s]/g, '');

class Redactor {
  constructor({ denyKeys = DEFAULT_DENY_KEYS, allowKeys = DEFAULT_ALLOW_KEYS, valuePatterns = DEFAULT_VALUE_PATTERNS } = {}) {
    this.deny = denyKeys.map(norm);
    this.allow = new Set(allowKeys.map(norm));
    this.patterns = valuePatterns.map((p) => new RegExp(p, 'gi'));
  }

  static fromConfig(cfg) {
    const r = (cfg && cfg.redaction) || cfg || {};
    return new Redactor({ denyKeys: r.deny_keys, allowKeys: r.allow_keys, valuePatterns: r.value_patterns });
  }

  keyDenied(key) {
    const n = norm(key);
    return !this.allow.has(n) && this.deny.some((d) => d && n.includes(d));
  }

  text(s) {
    let out = String(s);
    for (const p of this.patterns) { p.lastIndex = 0; out = out.replace(p, REDACTED); }
    return out;
  }

  value(v, depth = 0) {
    if (depth > 8) return '[TRUNCATED]';
    if (typeof v === 'string') return this.text(v);
    if (v === null || v === undefined || typeof v === 'number' || typeof v === 'boolean') return v;
    if (Array.isArray(v)) return v.map((x) => this.value(x, depth + 1));
    if (v instanceof Error) return this.text(v.message);
    if (typeof v === 'object') {
      const o = {};
      for (const [k, x] of Object.entries(v)) o[k] = this.keyDenied(k) ? REDACTED : this.value(x, depth + 1);
      return o;
    }
    return this.text(String(v));
  }
}

const mintCorrelationId = () => crypto.randomUUID().replace(/-/g, '');
const newSpanId = () => crypto.randomBytes(8).toString('hex');

function fromHeaders(headers = {}) {
  const h = {};
  const entries = (typeof Headers !== 'undefined' && headers instanceof Headers) || headers instanceof Map
    ? [...headers.entries()] : Object.entries(headers || {});
  for (const [k, v] of entries) h[String(k).toLowerCase()] = Array.isArray(v) ? v[0] : String(v);
  const cid = (h['x-correlation-id'] || '').trim();
  if (CID_OK.test(cid)) return { correlationId: cid, parentSpanId: null, source: 'header' };
  const m = TRACEPARENT.exec((h.traceparent || '').trim().toLowerCase());
  if (m && m[1] !== '0'.repeat(32)) return { correlationId: m[1], parentSpanId: m[2], source: 'traceparent' };
  return { correlationId: mintCorrelationId(), parentSpanId: null, source: 'minted' };
}

/** Run fn with a correlation context. `from` is an id string, a headers object, or nothing (mint). */
function withCorrelation(from, fn) {
  let ctx;
  if (typeof from === 'string' && CID_OK.test(from)) ctx = { correlationId: from, parentSpanId: null };
  else ctx = fromHeaders(from && typeof from === 'object' ? from : {});
  return store.run({ correlationId: ctx.correlationId, spanId: newSpanId(), parentSpanId: ctx.parentSpanId }, fn);
}

const current = () => store.getStore() || {};

function traceIdFor(cid) {
  return /^[0-9a-f]{32}$/.test(cid) ? cid : crypto.createHash('sha256').update(cid).digest('hex').slice(0, 32);
}

function outgoingHeaders(extra = {}) {
  const c = current();
  const cid = c.correlationId || mintCorrelationId();
  return { ...extra, 'X-Correlation-ID': cid, traceparent: `00-${traceIdFor(cid)}-${c.spanId || newSpanId()}-01` };
}

/** fetch() with correlation headers injected. */
function fetchWithContext(url, opts = {}) {
  return fetch(url, { ...opts, headers: outgoingHeaders(opts.headers || {}) });
}

function createLogger({ service, version = '0.0.0', env = process.env.SERVICE_ENV || 'local', level = 'info',
  write = (s) => process.stdout.write(s), redactor = new Redactor(), static: fixed = {} } = {}) {
  if (!service) throw new Error('createLogger: service is required');
  const threshold = LEVELS[level];
  if (threshold === undefined) throw new Error(`createLogger: level must be one of ${Object.keys(LEVELS).join(', ')}`);
  function emit(lvl, msg, fields = {}) {
    if (LEVELS[lvl] < threshold) return;
    const c = current();
    const rec = { ts: new Date().toISOString(), level: lvl, msg: redactor.text(msg), service, version, env };
    if (c.correlationId) {
      rec.correlation_id = c.correlationId;
      rec.span_id = c.spanId;
      if (c.parentSpanId) rec.parent_span_id = c.parentSpanId;
    }
    Object.assign(rec, redactor.value(fixed));
    let err = null;
    for (const [k, v] of Object.entries(fields || {})) {
      if (CORE.has(k)) continue;
      if (k === 'err' && v instanceof Error) { err = v; continue; }
      rec[k] = redactor.keyDenied(k) ? REDACTED : redactor.value(v);
    }
    if (err) {
      rec['err.type'] = err.name;
      rec['err.msg'] = redactor.text(err.message);
      rec['err.stack'] = redactor.text(err.stack || '');
    }
    write(JSON.stringify(rec) + '\n');
  }
  const log = {};
  for (const l of Object.keys(LEVELS)) log[l] = (msg, fields) => emit(l, msg, fields);
  return log;
}

/** Await fn(); log `event` with duration_ms, at error level with err.* if it throws. */
async function timed(log, event, fn, fields = {}) {
  const start = process.hrtime.bigint();
  const ms = () => Math.round(Number(process.hrtime.bigint() - start) / 1e4) / 100;
  try {
    const out = await fn();
    log.info(event, { ...fields, event, duration_ms: ms() });
    return out;
  } catch (e) {
    log.error(`${event} failed`, { ...fields, event, duration_ms: ms(), err: e });
    throw e;
  }
}

/** Wrap a node:http handler: bind correlation from the request, echo it, log one line per request. */
function httpMiddleware(log, handler) {
  return (req, res) => withCorrelation(req.headers, async () => {
    const start = process.hrtime.bigint();
    res.setHeader('X-Correlation-ID', current().correlationId);
    res.on('finish', () => {
      const status = res.statusCode;
      const lvl = status >= 500 ? 'error' : status >= 400 ? 'warn' : 'info';
      log[lvl](`${req.method} ${req.url.split('?')[0]} ${status}`, {
        event: 'http.request', method: req.method, path: req.url.split('?')[0], status,
        duration_ms: Math.round(Number(process.hrtime.bigint() - start) / 1e4) / 100,
      });
    });
    try { await handler(req, res); } catch (e) {
      log.error('handler failed', { event: 'http.error', err: e });
      if (!res.headersSent) { res.statusCode = 500; res.end('{"error":"internal error"}'); }
    }
  });
}

function loadConfig(path) { return JSON.parse(fs.readFileSync(path, 'utf8')); }

module.exports = {
  Redactor, createLogger, withCorrelation, current, fromHeaders, outgoingHeaders, fetchWithContext, timed,
  httpMiddleware, mintCorrelationId, newSpanId, traceIdFor, loadConfig, REDACTED,
  DEFAULT_DENY_KEYS, DEFAULT_ALLOW_KEYS, DEFAULT_VALUE_PATTERNS,
};
