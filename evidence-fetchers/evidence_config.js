'use strict'
/**
 * Single config source for the Node evidence fetchers.
 *
 * Non-secret settings live in evidence-config.json ($EVIDENCE_CONFIG, else found by walking up
 * from this directory, then the cwd). DSNs are never in the file: each warehouse names the
 * ENVIRONMENT VARIABLE holding its postgres:// or postgresql:// connection string.
 */
const fs = require('fs')
const path = require('path')

const CONFIG_NAME = 'evidence-config.json'

function findUp (filename, start) {
  let dir = path.resolve(start)
  const seen = []
  for (;;) {
    const candidate = path.join(dir, filename)
    seen.push(candidate)
    if (fs.existsSync(candidate)) return {path: candidate, searched: seen}
    const parent = path.dirname(dir)
    if (parent === dir) return {path: null, searched: seen}
    dir = parent
  }
}

function locate () {
  const override = process.env.EVIDENCE_CONFIG
  if (override) return {path: fs.existsSync(override) ? override : null, searched: [override]}
  const a = findUp(CONFIG_NAME, __dirname)
  if (a.path) return a
  const b = findUp(CONFIG_NAME, process.cwd())
  return {path: b.path, searched: a.searched.concat(b.searched)}
}

/** The config, shaped like the registry the fetchers expect: {warehouses, workspaces}. */
function loadConfig () {
  const found = locate()
  if (!found.path) {
    throw new Error(
      `${CONFIG_NAME} not found. Searched: ${found.searched.join(', ')} ` +
      `(set $EVIDENCE_CONFIG or copy ${CONFIG_NAME}.example next to these scripts).`
    )
  }
  try {
    return {registry: JSON.parse(fs.readFileSync(found.path, 'utf8')), path: found.path}
  } catch (e) {
    throw new Error(`${CONFIG_NAME} at ${found.path} is not valid JSON: ${e.message}`)
  }
}

/** {servers: {<warehouse>: {dsn, source}}, path} - the DSN read from the env var the config names. */
function loadDsns () {
  const {registry, path: cfgPath} = loadConfig()
  const out = {}
  for (const [name, wh] of Object.entries(registry.warehouses || {})) {
    const envName = wh && wh.dsnEnv
    if (!envName) { out[name] = {dsn: null, source: `warehouses.${name}.dsnEnv not set`}; continue }
    const v = process.env[envName]
    out[name] = v ? {dsn: v, source: `$env:${envName}`} : {dsn: null, source: `$env:${envName} (NOT SET)`}
  }
  return {servers: out, path: cfgPath}
}

module.exports = {CONFIG_NAME, findUp, loadConfig, loadDsns}
