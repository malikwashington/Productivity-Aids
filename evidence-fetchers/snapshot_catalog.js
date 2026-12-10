#!/usr/bin/env node
/**
 * snapshot_catalog.js - one warehouse's pg_catalog, written as a lookup index.
 *
 * For every relation in every non-system
 * schema: kind, whether the run's role may SELECT it, its columns in order with types, and the
 * definition where the catalog gives one (views; Postgres materialized views). Redshift adds the
 * stv_mv_info state for its materialized views. information_schema is never consulted: it is
 * privilege-filtered and returns an empty answer for a denied object, which is the confusion
 * fetch_object_ddl.js documents at length. pg_class + pg_namespace + pg_attribute are world-readable.
 *
 * READ-ONLY, BY CONSTRUCTION. Every statement is a constant SELECT over catalog relations with bind
 * parameters only; no SET, no user table. A guard-postgres hook does not see this connection (it hooks
 * MCP tools), so the discipline lives here, as in fetch_object_ddl.js.
 *
 * Usage: node snapshot_catalog.js --warehouse <name> --out <file>
 *        [--schemas a,b,c]   restrict to these schemas (default: every non-system schema)
 * --warehouse is a key of `warehouses` in evidence-config.json (DSN read from its dsnEnv); Redshift triggers on the literal name OR version() matching /redshift/i.
 * stdout's last line is a JSON summary: {warehouse, generatedAt, schemas, relations, columns, definitions, file}.
 * Exit 1 on a connection or failure in server/schemas/relations/columns queries; pg_get_viewdef and stv_mv_info
 * failures are recorded per view/MV as definitionError/mvInfo.error, file still written, exit 0. Missing --warehouse/--out exits 2.
 */
const fs = require('fs')
const path = require('path')
const {Client} = require('pg')
const {loadDsns, redact} = require('./evidence_config.js')

const args = process.argv.slice(2)
const opt = (name, dflt = null) => { const i = args.indexOf(name); return i >= 0 && i + 1 < args.length ? args[i + 1] : dflt }
const warehouse = opt('--warehouse')
const outFile = opt('--out')
const onlySchemas = (opt('--schemas') || '').split(',').map(s => s.trim()).filter(Boolean)
if (!warehouse || !outFile) {
  console.error('usage: node snapshot_catalog.js --warehouse <name> --out <file> [--schemas a,b]')
  process.exit(2)
}

/** The DSN for one warehouse name, from the env var evidence-config.json names for it. */
function dsnFor (name) {
  const {servers, path: cfgPath} = loadDsns()
  const srv = servers[name]
  if (!srv) throw new Error(`${cfgPath} declares no warehouse named ${name}`)
  if (!srv.dsn) throw new Error(`warehouse ${name} has no DSN: ${srv.source}`)
  return srv.dsn
}

const SYSTEM_SCHEMAS = ['pg_catalog', 'information_schema', 'pg_toast', 'pg_internal', 'catalog_history']
const Q = {
  server: 'SELECT current_database() AS db, current_user AS usr, version() AS ver',
  schemas: "SELECT nspname FROM pg_catalog.pg_namespace WHERE nspname NOT LIKE 'pg\\_%' AND nspname <> ALL($1::text[]) ORDER BY nspname",
  relations:
    'SELECT c.oid AS oid, n.nspname AS schema, c.relname AS name, c.relkind AS relkind, ' +
    "has_table_privilege(c.oid, 'SELECT') AS can_select " +
    'FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace ' +
    "WHERE n.nspname = ANY($1::text[]) AND c.relkind IN ('r','v','m','p','f') ORDER BY n.nspname, c.relname",
  columns:
    'SELECT a.attrelid AS oid, a.attnum AS num, a.attname AS name, pg_catalog.format_type(a.atttypid, a.atttypmod) AS type, a.attnotnull AS notnull ' +
    'FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid = a.attrelid JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace ' +
    "WHERE n.nspname = ANY($1::text[]) AND c.relkind IN ('r','v','m','p','f') AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attrelid, a.attnum",
  viewdef: 'SELECT pg_get_viewdef($1::oid, true) AS def',
  mvInfo: 'SELECT TRIM(schema) AS schema, TRIM(name) AS name, state, TRIM(db_name) AS db FROM stv_mv_info'
}
const KIND = {r: 'table', v: 'view', m: 'materialized view', p: 'partitioned table', f: 'foreign table'}

async function main () {
  const dsn = dsnFor(warehouse)
  const client = new Client({connectionString: dsn, ssl: /sslmode=(no-verify|require)/.test(dsn) ? {rejectUnauthorized: false} : undefined, query_timeout: 120000, connectionTimeoutMillis: 20000})
  await client.connect()
  const generatedAt = new Date().toISOString().replace(/\.\d{3}Z$/, 'Z')
  try {
    const server = (await client.query(Q.server)).rows[0]
    let schemas = (await client.query(Q.schemas, [SYSTEM_SCHEMAS])).rows.map(r => r.nspname)
    if (onlySchemas.length) schemas = schemas.filter(s => onlySchemas.includes(s))
    const rels = (await client.query(Q.relations, [schemas])).rows
    const cols = (await client.query(Q.columns, [schemas])).rows
    const byOid = new Map()
    const relations = {}
    for (const r of rels) {
      const key = `${r.schema}.${r.name}`
      const entry = {schema: r.schema, name: r.name, kind: KIND[r.relkind] || r.relkind, selectPrivilege: r.can_select === true, columns: [], definition: null}
      relations[key] = entry
      byOid.set(String(r.oid), entry)
    }
    for (const c of cols) {
      const e = byOid.get(String(c.oid))
      if (e) e.columns.push({name: c.name, type: c.type, notNull: c.notnull === true})
    }
    // Definitions: one call per view - failures are recorded, never fatal (Redshift MVs refuse pg_get_viewdef).
    let defs = 0, defFailures = 0
    for (const r of rels) {
      if (!['v', 'm'].includes(r.relkind)) continue
      try {
        const d = (await client.query(Q.viewdef, [r.oid])).rows[0]
        byOid.get(String(r.oid)).definition = d ? d.def : null
        defs++
      } catch (e) {
        byOid.get(String(r.oid)).definitionError = redact(String(e.message || e)).slice(0, 200)
        defFailures++
      }
    }
    let mvInfo = null
    if (warehouse === 'redshift' || /redshift/i.test(server.ver || '')) {
      try {
        mvInfo = (await client.query(Q.mvInfo)).rows
        for (const m of mvInfo) {
          const e = relations[`${m.schema}.${m.name}`]
          if (e) { e.kind = 'materialized view'; e.mvState = m.state }
        }
      } catch (e) { mvInfo = {error: redact(String(e.message || e)).slice(0, 200)} }
    }
    const doc = {
      version: '1.0', kind: 'catalog', warehouse, generatedAt,
      server: {database: server.db, user: server.usr, version: String(server.ver || '').slice(0, 120)},
      schemas, relationCount: rels.length, columnCount: cols.length, definitions: defs, definitionFailures: defFailures,
      relations
    }
    fs.mkdirSync(path.dirname(path.resolve(outFile)), {recursive: true})
    fs.writeFileSync(outFile, JSON.stringify(doc, null, 1) + '\n', 'utf8')
    console.log(JSON.stringify({warehouse, generatedAt, schemas: schemas.length, relations: rels.length, columns: cols.length, definitions: defs, file: outFile}))
  } finally {
    await client.end().catch(() => {})
  }
}

main().catch(err => { console.error(`snapshot_catalog: ${redact(String(err.message || err))}`); process.exit(1) })
