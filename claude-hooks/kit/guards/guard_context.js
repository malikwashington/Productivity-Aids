'use strict';
// guard_context.js - context helper for guard-bash.sh. Not a hook by itself.
// Reads the PreToolUse payload on stdin plus guards.json / hard-deny.json beside this file, and prints
// NUL-delimited KEY\0VALUE\0 records that guard-bash.sh consumes. List values are newline-joined.
// Exit 2 = bad payload, exit 3 = bad config; guard-bash.sh fails closed on any non-zero exit.
const fs = require('fs');
const path = require('path');

const DEFAULT_TTL_MINUTES = 480;
const DEFAULT_MARKER = '.claude/guard-dev-mode.json';

function fail(code, message) {
  process.stderr.write(`${message}\n`);
  process.exit(code);
}

function parseJsonText(text) {
  return JSON.parse(String(text).replace(/^﻿/, ''));
}

// OneDrive/AV can briefly lock a file on Windows; retry EBUSY/EPERM only (2s budget, under the 10s hook timeout).
function parseJsonFileWithRetry(filePath, maxRetries = 10, delayMs = 200) {
  let lastError;
  for (let i = 0; i < maxRetries; i++) {
    try {
      return parseJsonText(fs.readFileSync(filePath, 'utf8'));
    } catch (err) {
      lastError = err;
      if (err.code === 'EBUSY' || err.code === 'EPERM') {
        const start = Date.now();
        while (Date.now() - start < delayMs) { /* busy wait: no async in a sync hook */ }
        continue;
      }
      throw err;
    }
  }
  throw lastError;
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function readPayload() {
  let raw = '';
  try { raw = fs.readFileSync(0, 'utf8'); } catch (err) { fail(2, `stdin could not be read: ${err.message}`); }
  if (!raw.trim()) fail(2, 'stdin is empty; a PreToolUse JSON payload is required');
  let payload;
  try { payload = parseJsonText(raw); } catch (err) { fail(2, `stdin is not JSON: ${err.message}`); }
  if (!isPlainObject(payload)) fail(2, 'stdin JSON is not an object');
  const command = isPlainObject(payload.tool_input) ? payload.tool_input.command : undefined;
  if (typeof command !== 'string') fail(2, 'tool_input.command is missing or not a string');
  if (command.includes('\0')) fail(2, 'tool_input.command contains a NUL character');
  return payload;
}

function toPosixPath(value) {
  const slashed = value.replace(/\\/g, '/');
  const drive = /^([A-Za-z]):(\/|$)/.exec(slashed);
  if (!drive) return slashed.replace(/\/+$/, '') || '/';
  const rest = slashed.slice(2).replace(/\/+$/, '');
  return `/${drive[1].toLowerCase()}${rest}`;
}

// Project root = first ancestor of this file that contains a .claude directory. Never the payload cwd.
function findProjectRoot(startDir) {
  let dir = startDir;
  for (;;) {
    try { if (fs.statSync(path.join(dir, '.claude')).isDirectory()) return dir; } catch (err) { /* keep walking */ }
    const parent = path.dirname(dir);
    if (parent === dir) return null;
    dir = parent;
  }
}

function stringList(value, label, { allowEmpty = true } = {}) {
  if (value === undefined) return [];
  if (!Array.isArray(value) || value.some(s => typeof s !== 'string' || !s.trim() || /[\0\n]/.test(s))) {
    fail(3, `${label} must be a JSON array of non-empty single-line strings`);
  }
  if (!allowEmpty && value.length === 0) fail(3, `${label} must not be empty`);
  return value;
}

function relDir(value, label) {
  const p = value.replace(/\\/g, '/').replace(/^\.\/+/, '').replace(/\/+$/, '');
  if (!p || p.startsWith('/') || /^[A-Za-z]:/.test(p) || p.split('/').includes('..')) {
    fail(3, `${label} entry '${value}' must be a project-relative path without '..'`);
  }
  return p;
}

function positiveInt(value) {
  const n = typeof value === 'string' && /^\s*\d+\s*$/.test(value) ? Number(value) : value;
  return Number.isInteger(n) && n > 0 ? n : null;
}

function devMarkerRel(devCfg) {
  return (devCfg && typeof devCfg.markerPath === 'string' && devCfg.markerPath) || DEFAULT_MARKER;
}

// Same rule as Test-DevMode in common/_DevMode.ps1: pipeline agents never get dev mode, and when no
// pipeline list is configured no subagent gets it either, since the list cannot tell them apart.
function devModeActive(projectRoot, sessionId, agentType, pipelineAgents, devCfg) {
  if (agentType && (pipelineAgents.length === 0 || pipelineAgents.includes(agentType))) return false;
  try {
    const markerPath = process.env.GUARD_DEV_MARKER_PATH ||
      path.join(projectRoot, devMarkerRel(devCfg));
    if (!fs.existsSync(markerPath)) return false;
    const marker = parseJsonFileWithRetry(markerPath);
    if (!isPlainObject(marker)) return false;
    if (typeof marker.enabledAt !== 'string' || !marker.enabledAt) return false;
    const enabledAt = new Date(marker.enabledAt);
    if (Number.isNaN(enabledAt.getTime())) return false;
    const ttl = positiveInt(marker.ttlMinutes) || positiveInt(devCfg && devCfg.ttlMinutes) || DEFAULT_TTL_MINUTES;
    if (Date.now() > enabledAt.getTime() + ttl * 60000) return false;
    if (typeof marker.sessionId !== 'string' || !marker.sessionId) return false;
    if (typeof sessionId !== 'string' || !sessionId) return false;
    return sessionId === marker.sessionId;
  } catch (err) {
    return false;
  }
}

function firstHardDenyHit(command, patterns) {
  for (const pattern of patterns) {
    let re;
    try { re = new RegExp(pattern, 'i'); } catch (err) { fail(3, `hard-deny.json pattern does not compile: ${pattern} (${err.message})`); }
    if (re.test(command)) return pattern;
  }
  return '';
}

function asString(value) {
  return typeof value === 'string' ? value : '';
}

function main() {
  const payload = readPayload();
  const command = payload.tool_input.command;
  const agentType = asString(payload.agent_type);
  const sessionId = asString(payload.session_id);
  const cwd = asString(payload.cwd);

  const projectRoot = findProjectRoot(__dirname);
  if (!projectRoot) fail(3, `no directory above ${__dirname} contains a .claude folder`);

  let cfg;
  const cfgPath = path.join(__dirname, 'guards.json');
  try { cfg = parseJsonFileWithRetry(cfgPath); } catch (err) { fail(3, `guards.json could not be read (${err.message}); copy guards.example.json to guards.json`); }
  if (!isPlainObject(cfg)) fail(3, 'guards.json must be a JSON object');

  let hardDeny;
  try { hardDeny = parseJsonFileWithRetry(path.join(__dirname, 'hard-deny.json')); } catch (err) { fail(3, `hard-deny.json could not be read: ${err.message}`); }
  hardDeny = stringList(hardDeny, 'hard-deny.json', { allowEmpty: false });

  // <placeholder> entries left from guards.example.json are not agents (guard-write.ps1 drops them too)
  const pipelineAgents = stringList(cfg.pipelineAgents, 'pipelineAgents').filter(s => !s.startsWith('<'));
  const outputRoot = relDir(typeof cfg.outputRoot === 'string' ? cfg.outputRoot : 'out', 'outputRoot');
  const dirs = (key, dflt) => stringList(cfg[key] === undefined ? dflt : cfg[key], key).map(d => relDir(d, key));
  const scriptDirs = dirs('reviewedScriptDirs', ['.claude/scripts', 'scripts', 'tests']);
  const shDirs = dirs('shellScriptDirs', ['.claude', 'scripts', 'tests']);
  const psDirs = dirs('powershellScriptDirs', ['.claude/hooks', '.claude/scripts', 'scripts', 'tests']);
  const protectedPaths = dirs('protectedPaths', ['.git', '.claude/hooks']);
  // The dev-mode marker and the preflight cache are written by hooks for the person; an agent that
  // could copy a file onto them could turn dev mode on or skip preflight. Protected whatever the config says.
  for (const rel of [devMarkerRel(cfg.devMode), '.claude/preflight-cache']) {
    const p = path.relative(projectRoot, path.resolve(projectRoot, rel)).replace(/\\/g, '/');
    if (p && !p.startsWith('..') && !path.isAbsolute(p) && !protectedPaths.includes(p)) protectedPaths.push(p);
  }
  const credNames = stringList(cfg.credentialFileNames === undefined ? ['.mcp.json', '.env'] : cfg.credentialFileNames, 'credentialFileNames')
    .map(s => s.toLowerCase());
  const posOut = isPlainObject(cfg.pipelinePositionalOutputs) ? cfg.pipelinePositionalOutputs : {};
  const posOutLines = Object.entries(posOut)
    .filter(([leaf, n]) => !leaf.startsWith('<') && positiveInt(n))
    .map(([leaf, n]) => `${leaf.toLowerCase()}=${positiveInt(n)}`);
  const fileInput = stringList(cfg.pipelineFileFlagIsInput, 'pipelineFileFlagIsInput')
    .filter(s => !s.startsWith('<')).map(s => s.toLowerCase());

  const fields = [
    ['GUARD_COMMAND', command],
    ['GUARD_AGENT_TYPE', agentType],
    ['GUARD_SESSION_ID', sessionId],
    ['GUARD_CWD', cwd ? toPosixPath(cwd) : ''],
    ['GUARD_REPO_ROOT', toPosixPath(projectRoot)],
    ['GUARD_IS_PIPELINE', pipelineAgents.includes(agentType) ? '1' : '0'],
    ['GUARD_DEV_ACTIVE', devModeActive(projectRoot, sessionId, agentType, pipelineAgents, cfg.devMode) ? '1' : '0'],
    ['GUARD_HARD_DENY_HIT', firstHardDenyHit(command, hardDeny)],
    ['GUARD_OUTPUT_ROOT', outputRoot],
    ['GUARD_SCRIPT_DIRS', scriptDirs.join('\n')],
    ['GUARD_SH_DIRS', shDirs.join('\n')],
    ['GUARD_PS_DIRS', psDirs.join('\n')],
    ['GUARD_PROTECTED', protectedPaths.join('\n')],
    ['GUARD_CRED_NAMES', credNames.join('\n')],
    ['GUARD_POS_OUT', posOutLines.join('\n')],
    ['GUARD_FILE_INPUT', fileInput.join('\n')],
  ];
  const records = fields.map(([key, value]) => `${key}\0${value}\0`).join('');
  process.stdout.write(Buffer.from(records, 'utf8'));
}

main();
