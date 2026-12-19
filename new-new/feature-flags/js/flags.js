// flags.js - Node evaluator equivalent to ../flags.py. Same file format, same evaluation order,
// same bucket rule, so a subject gets the same answer from the backend and the JS tier.
//
// Answers "is this feature on for this subject, in this environment, and why?" with no network.
//
// Bucket rule (shared with flags.py - change both or neither):
//   bucket = parseInt(sha256("<flag>:<subject>").hex.slice(0, 8), 16) % 10000
//
// Usage (library):
//   const { Flags } = require('./flags.js');
//   const ff = Flags.load('flags.json', 'prod');
//   if (ff.enabled('new-checkout', 'user-42')) { ... }
// Usage (CLI):
//   node flags.js eval --flags flags.json --env prod --flag new-checkout --subject user-42 [--json]
//   node flags.js bucket --flag new-checkout --subject user-42
//
// Exit codes: 0 flag on / ok, 1 flag off, 2 bad input or config.
// Requires Node's built-in `crypto` (no packages). For a browser, precompute decisions server-side.
'use strict';

const crypto = require('crypto');
const fs = require('fs');

const BUCKETS = 10000;
const NAME_RE = /^[a-z0-9][a-z0-9._-]{0,63}$/;
const ALLOWED_FIELDS = new Set(['owner', 'description', 'expires', 'default', 'enabled', 'rollout_percent',
  'allowlist', 'denylist', 'env', 'created', 'ticket']);
const OVERRIDABLE = new Set(['default', 'enabled', 'rollout_percent', 'allowlist', 'denylist']);

function bucket(flag, subject) {
  const hex = crypto.createHash('sha256').update(`${flag}:${subject}`, 'utf8').digest('hex');
  return parseInt(hex.slice(0, 8), 16) % BUCKETS;
}

const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);

function validate(doc) {
  if (!isObj(doc) || !isObj(doc.flags)) return ['top level must be {"flags": {<name>: {...}}}'];
  const errs = [];
  for (const [name, spec] of Object.entries(doc.flags)) {
    if (!NAME_RE.test(name)) errs.push(`${name}: bad name`);
    if (!isObj(spec)) { errs.push(`${name}: definition must be an object`); continue; }
    for (const k of Object.keys(spec)) if (!ALLOWED_FIELDS.has(k)) errs.push(`${name}: unknown field ${k}`);
    const layers = [['', spec]];
    const env = spec.env === undefined ? {} : spec.env;
    if (!isObj(env)) errs.push(`${name}: env must be an object`);
    else for (const [e, ov] of Object.entries(env)) {
      if (!isObj(ov)) { errs.push(`${name}: env.${e} must be an object`); continue; }
      for (const k of Object.keys(ov)) if (!OVERRIDABLE.has(k)) errs.push(`${name}: env.${e} may not override ${k}`);
      layers.push([`env.${e}.`, ov]);
    }
    for (const [p, l] of layers) {
      for (const k of ['default', 'enabled']) {
        if (k in l && typeof l[k] !== 'boolean') errs.push(`${name}: ${p}${k} must be true or false`);
      }
      if ('rollout_percent' in l) {
        const v = l.rollout_percent;
        if (typeof v !== 'number' || !(v >= 0 && v <= 100)) errs.push(`${name}: ${p}rollout_percent must be 0..100`);
      }
      for (const k of ['allowlist', 'denylist']) {
        if (k in l && !(Array.isArray(l[k]) && l[k].every((s) => typeof s === 'string'))) {
          errs.push(`${name}: ${p}${k} must be a list of strings`);
        }
      }
    }
  }
  return errs;
}

class Flags {
  constructor(doc, env) {
    const errs = validate(doc);
    if (errs.length) throw new Error(errs.join('; '));
    this.doc = doc;
    this.env = env || null;
  }

  static load(path, env) {
    return new Flags(JSON.parse(fs.readFileSync(path, 'utf8')), env);
  }

  resolved(name) {
    if (!Object.prototype.hasOwnProperty.call(this.doc.flags, name)) return null;
    const spec = this.doc.flags[name];
    const out = {};
    for (const [k, v] of Object.entries(spec)) if (k !== 'env') out[k] = v;
    if (this.env && spec.env && isObj(spec.env[this.env])) Object.assign(out, spec.env[this.env]);
    return out;
  }

  evaluate(name, subject) {
    const s = subject === undefined ? null : subject;
    const res = { flag: name, env: this.env, subject: s, on: false, reason: 'undefined', bucket: null };
    const spec = this.resolved(name);
    if (spec === null) return res;
    const dflt = spec.default === true;
    if (s !== null) res.bucket = bucket(name, s);
    if (spec.enabled === false) res.reason = 'killed';
    else if (s !== null && (spec.denylist || []).includes(s)) res.reason = 'denylist';
    else if (s !== null && (spec.allowlist || []).includes(s)) { res.on = true; res.reason = 'allowlist'; }
    else if (s !== null && 'rollout_percent' in spec) {
      const hit = res.bucket < Math.round(spec.rollout_percent * 100);
      res.on = hit ? true : dflt;
      res.reason = hit ? 'rollout' : 'rollout-miss';
    } else { res.on = dflt; res.reason = 'default'; }
    return res;
  }

  enabled(name, subject) { return this.evaluate(name, subject).on === true; }
}

function parseArgs(argv) {
  const out = { _: [] };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--json') out.json = true;
    else if (a.startsWith('--')) out[a.slice(2)] = argv[++i];
    else out._.push(a);
  }
  return out;
}

function main(argv) {
  const a = parseArgs(argv);
  const cmd = a._[0];
  if (cmd === 'bucket') {
    if (!a.flag || a.subject === undefined) { console.error('bucket needs --flag and --subject'); return 2; }
    console.log(String(bucket(a.flag, a.subject)));
    return 0;
  }
  if (cmd !== 'eval' || !a.flags || !a.flag) {
    console.error('usage: node flags.js eval --flags <file> [--env <env>] --flag <name> [--subject <id>] [--json]');
    return 2;
  }
  let ff;
  try { ff = Flags.load(a.flags, a.env); } catch (e) { console.error(`flags: ${e.message}`); return 2; }
  const r = ff.evaluate(a.flag, a.subject);
  if (a.json) console.log(JSON.stringify(r));
  else console.log(`${r.on ? 'on ' : 'off'}  ${a.flag}  reason=${r.reason} bucket=${r.bucket}`);
  return r.on ? 0 : 1;
}

module.exports = { Flags, bucket, validate, BUCKETS };

if (require.main === module) process.exitCode = main(process.argv.slice(2));
