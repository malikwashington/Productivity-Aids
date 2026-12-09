#!/usr/bin/env node
/**
 * fetch_object_ddl.js - resolve a database object's DDL FROM THE CATALOG, not from source.
 *
 * ============================================================================================
 * WHY THIS EXISTS: CATALOG VISIBILITY AND DATA PRIVILEGE ARE SEPARATE THINGS
 * ============================================================================================
 *
 * The pipeline's "recreate blocked objects from source" path
 *  exists because the read-only role is denied
 * SELECT on some objects, and a source hunt for a CREATE statement covers only the source
 * classes it happens to search - returning `status: 'not_found'` when it comes up empty, which a
 * report reads as "no DDL exists".
 *
 * But Postgres does not hide a relation's DEFINITION behind the SELECT privilege on its DATA.
 * `pg_catalog` is world-readable and `pg_get_viewdef()` carries no ACL check, so the definition
 * of a view the role cannot read is available for the asking. VERIFIED LIVE against the UAT
 * warehouses - see the LIVE FINDINGS block below, which records the query and the result rather
 * than asserting the behaviour. That makes the catalog the PRIMARY route to a blocked object's
 * DDL and recreate-from-source a FALLBACK for the cases the catalog genuinely cannot answer
 * (a Redshift stored procedure body; an object that does not exist at all).
 *
 * THE FAILURE THIS CLOSES IS A CONFLATION, NOT A GAP. `information_schema` IS privilege-
 * filtered by the SQL standard: its views expose only objects the role has some privilege on.
 * So `SELECT * FROM information_schema.columns WHERE table_name = '<denied_obj>'` returns ZERO
 * ROWS, WITH NO ERROR, and zero rows is indistinguishable from "the object does not exist"
 * unless you already knew to expect it. That is the same shape as the space-padded
 * `stv_mv_info.name` this repo documents as its worst failure mode: a silently empty result
 * read as a finding about the data. This script therefore reads `pg_catalog` (unfiltered) for
 * existence and shape, and reports `information_schema`'s answer BESIDE it as evidence of the
 * privilege state rather than as the answer.
 *
 * ============================================================================================
 * READ-ONLY DISCIPLINE IS THIS FILE'S OWN RESPONSIBILITY
 * ============================================================================================
 *
 * A guard-postgres PreToolUse hook (see ../../Gates and Hooks) sits on
 * `mcp__postgres__query|mcp__redshift__query|...__explain`. It enforces the leading-keyword
 * allowlist (SELECT/WITH/EXPLAIN/SHOW), the one-statement-per-call rule and the write denylist.
 *
 * THIS SCRIPT CONNECTS DIRECTLY VIA node-postgres, SO THAT HOOK NEVER SEES ITS SQL. There is
 * no tool call to intercept. The discipline is kept here instead, and these are the properties
 * that make it safe:
 *
 *   1. EVERY statement in this file is a single `SELECT`. They are the constants in QUERIES
 *      below - there is no code path that assembles a statement from a verb, and no caller can
 *      supply SQL. `--object` supplies two IDENTIFIERS, nothing more (see 3).
 *   2. Catalog relations and server functions: pg_catalog.pg_class, pg_namespace, pg_attribute,
 *      pg_proc, information_schema.columns, stv_mv_info, svv_external_tables,
 *      svv_external_columns, plus current_database()/current_user/version(). A view's text
 *      comes from pg_get_viewdef(c.oid) over pg_class. No user table is ever named, so there
 *      is no unbounded-scan hazard either - the class guard-postgres rule 5 exists for.
 *   3. NO SQL IS BUILT BY CONCATENATION. Schema and object name are validated against
 *      ^[A-Za-z_][A-Za-z0-9_$]{0,62}$ (parseObjectName) and then passed as BIND PARAMETERS.
 *      A name carrying a quote, a semicolon, `--` or `DROP TABLE` is refused as
 *      RESOLVER_ERROR before a connection is opened.
 *   4. NO `SET`, so not even a session-scoped write. The statement timeout is node-postgres's
 *      CLIENT-SIDE `query_timeout` (plus a wall-clock deadline here), specifically so that no
 *      `SET statement_timeout` is emitted. See THE TIMEOUT IS RESOLVER_ERROR... below.
 *   5. `svv_table_info` IS NEVER QUERIED. It is commonly permission-denied for read-only roles (a
 *      missing GRANT, not a missing table) and guard-postgres rule 3 refuses it by name. Row counts are
 *      not this script's job and column metadata comes from pg_attribute.
 *
 * If a write path is ever wanted here: it does not go here. Put it behind the MCP tools where
 * guard-postgres can see it, or it is unguarded by construction.
 *
 * ============================================================================================
 * THE TIMEOUT IS RESOLVER_ERROR, AND IT IS NOT ANY OF THE OTHER THREE
 * ============================================================================================
 *
 * A timeout means THIS HARNESS gave up. It says nothing about whether the object exists or
 * whether the role may read it, so classifying it as NOT_FOUND or PERMISSION_DENIED would
 * write a harness fault up as a finding about the data - which is the failure mode the rest of
 * this pipeline is built to refuse. SQLSTATE 57014 (query_canceled) is included in that rule
 * deliberately: it is what a server-side cancellation looks like, and it is the one error code
 * most easily mistaken for a refusal.
 *
 * ============================================================================================
 * THE TWO WAREHOUSES ARE NOT ALIKE, AND THE DIFFERENCE IS REPORTED RATHER THAN INFERRED
 * ============================================================================================
 *
 * evidence-config.json declares `warehouse` per workspace (e.g. `workspace_a` is `postgres`,
 * `workspace_b` is `redshift`). Redshift speaks the Postgres wire protocol and carries
 * PG 8.0.2-era catalogs, which is exactly what makes it dangerous to reason about by analogy.
 *
 * THIS SCRIPT READS `warehouse` (resolveWarehouse below) and then CHECKS IT AGAINST THE SERVER:
 * `engineFromVersion` derives the engine from `version()` and `warehouseMismatch` reports a
 * disagreement. It REPORTS, it does not enforce - the engine-specific probes follow version(),
 * because that is what the connection actually is, and one of the two declarations being wrong
 * is a registry fault for a human to fix rather than a reason to refuse the lookup.
 *
 * WHERE REDSHIFT CANNOT DO WHAT POSTGRES CAN, the answer is an explicit `unsupported[]` entry
 * naming the capability, the engine and the alternative - NEVER an empty result, because an
 * empty result reads as "no DDL exists". See REDSHIFT_UNSUPPORTED.
 *
 * ============================================================================================
 * CREDENTIALS: ONE SOURCE
 * ============================================================================================
 *
 * evidence-config.json maps each warehouse to the NAME of an environment variable
 * (`warehouses.<name>.dsnEnv`) holding a `postgres://` / `postgresql://` DSN. The file holds no
 * secret; the DSN lives only in the environment. See evidence_config.js.
 *
 * A DSN IS NEVER PRINTED. Not by a blanket pass: the report is emitted as a bare JSON.stringify
 * (emit() below) and carries no DSN field. What redact() guards is the text that could quote one
 * back - every error and diagnostic string is wrapped at its own site, collapsing
 * `scheme://user:secret@host` to `scheme://user:***@host`. The DSN reaches the driver as a value
 * and is never interpolated into text. A NEW error or diagnostic string MUST be wrapped in
 * redact() at the point it is built; nothing downstream will do it.
 *
 * ============================================================================================
 * LIVE FINDINGS - recorded here because the whole design turns on them
 * ============================================================================================
 * See LIVE_FINDINGS below. It is data, not prose, so `--findings` can print it and a reader
 * cannot end up trusting a paragraph that drifted from what was measured.
 *
 * ============================================================================================
 * USAGE
 * ============================================================================================
 *
 *   node fetch_object_ddl.js --object <schema>.<name> --workspace workspace_a
 *   node fetch_object_ddl.js --object <schema>.<name> --warehouse redshift
 *   node fetch_object_ddl.js --object a.b --workspace X --pretty
 *   node fetch_object_ddl.js --object=a.b --warehouse=postgres --timeout-ms 15000
 *   node fetch_object_ddl.js --selftest      # no connection, no credentials
 *   node fetch_object_ddl.js --findings      # what was measured live, as JSON
 *   node fetch_object_ddl.js --help / -h
 *
 * At least one of --workspace / --warehouse is required; there is deliberately no default,
 * because guessing the warehouse would query the wrong server and report NOT_FOUND for an
 * object that exists on the other one. Both together is accepted - an explicit --warehouse is the
 * operator override and wins over the workspace's declared one.
 *
 * Exit codes: 0 = FOUND, 3 = NOT_FOUND, 4 = PERMISSION_DENIED, 1 = RESOLVER_ERROR.
 * A non-zero exit is NEVER a reason to retry: the outcome field says what happened.
 */

'use strict'

const fs = require('fs')
const path = require('path')

// ==============================================================================================
// OUTCOMES - the four values, and what each one licenses a caller to conclude
// ==============================================================================================
//
// FOUND             The catalog answered. `definition` holds DDL text (view/matview/function) or
//                   is null for a table, whose shape IS its DDL (`columns`). NOTE: FOUND is
//                   INDEPENDENT of `selectPrivilege`. FOUND + selectPrivilege:false is the whole
//                   point of this script - the DDL of an object whose DATA is denied.
// NOT_FOUND         No catalog probed knows this name. `schemaExists` distinguishes "no such
//                   schema" from "no such object in an existing schema".
// PERMISSION_DENIED THE CATALOG REFUSED. Not "the data is denied" - that is selectPrivilege.
//                   This is SQLSTATE 42501 raised BY a catalog probe, or (for views only)
//                   pg_get_viewdef returning null on a relation that demonstrably exists.
// RESOLVER_ERROR    THIS HARNESS failed: no DSN, bad arguments, unreachable server, timeout,
//                   or an error whose SQLSTATE is not one of the classified ones. A connection
//                   or transport error is RESOLVER_ERROR; errors from non-relation probes are
//                   recorded in diagnostics and the run continues.
const OUTCOME = {
  FOUND: 'FOUND',
  NOT_FOUND: 'NOT_FOUND',
  PERMISSION_DENIED: 'PERMISSION_DENIED',
  RESOLVER_ERROR: 'RESOLVER_ERROR'
}

const EXIT_CODE = {
  [OUTCOME.FOUND]: 0,
  [OUTCOME.NOT_FOUND]: 3,
  [OUTCOME.PERMISSION_DENIED]: 4,
  [OUTCOME.RESOLVER_ERROR]: 1
}

const DEFAULT_TIMEOUT_MS = 20000

// ==============================================================================================
// LIVE FINDINGS
// ==============================================================================================
//
// Recorded as DATA so `--findings` can print it. Each entry is a query that was actually run
// against a UAT warehouse and what came back. The design of this script rests on #1; the rest
// are the traps a future reader would otherwise re-discover.
const LIVE_FINDINGS = [
  {
    id: 'catalog-beats-privilege',
    measuredOn: '2026-08-14',
    engine: 'postgres',
    question: 'Can pg_get_viewdef() return the definition of a relation the role cannot SELECT?',
    query:
      "SELECT n.nspname, c.relname, c.relkind, has_table_privilege(c.oid,'SELECT') AS can_select, " +
      'length(pg_get_viewdef(c.oid, true)) AS def_len ' +
      'FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace ' +
      "WHERE n.nspname = $1 AND c.relname = $2",
    subject: 'example_ext.dblink_vw_example (Postgres UAT)',
    result:
      "relkind='v', can_select=FALSE, def_len=2051. A direct `SELECT 1 FROM " +
      'example_ext.dblink_vw_example LIMIT 1` on the same connection failed ' +
      'with SQLSTATE 42501, "permission denied for view dblink_vw_example" - so the denial is ' +
      'real and the definition came back anyway, along with all 30 columns from pg_attribute.',
    result_note:
      'YES for views and materialized views, on BOTH warehouses. pg_catalog is world-readable and ' +
      'pg_get_viewdef has no ACL check, so a can_select=false relation still yields its full ' +
      'definition text. THE CONSEQUENCE: the catalog answers the blocked-object question ' +
      'DIRECTLY, and recreate-from-source is a ' +
      'FALLBACK for what the catalog cannot supply, not the primary route.'
  },
  {
    id: 'redshift-mv-definition-is-available',
    measuredOn: '2026-08-14',
    engine: 'redshift',
    question: 'Does Redshift expose a materialized view\'s definition?',
    query:
      'SELECT pg_get_viewdef(c.oid) AS definition FROM pg_class c ' +
      'JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = $1 AND c.relname = $2',
    subject: 'example_schema.mv_example (Redshift UAT)',
    result: '27392 characters of definition text returned.',
    result_note:
      'YES - and this contradicts the obvious assumption. Redshift has no pg_matviews and no ' +
      "relkind 'm', but it registers an MV in pg_class as an ordinary relkind 'v' row (storage " +
      "lives in a separate generated mv_tbl__<name>__0 table, relkind 'r'), so pg_get_viewdef " +
      'answers for it exactly as for a view. What Redshift genuinely cannot do is TELL AN MV FROM ' +
      'A VIEW from pg_class alone, or report its freshness - that needs stv_mv_info.'
  },
  {
    id: 'information-schema-is-privilege-filtered',
    measuredOn: '2026-08-14',
    engine: 'both',
    question: 'Does information_schema hide an object the role has no privilege on?',
    query:
      'SELECT count(*) AS n FROM information_schema.columns WHERE table_schema = $1 AND table_name = $2',
    result:
      'n=0 on both warehouses for a denied object whose pg_attribute row count was 30 (Postgres ' +
      'view) and 34 (Redshift table).',
    result_note:
      'ZERO ROWS, NO ERROR, for a denied object that pg_attribute reports in full. This is why ' +
      'existence and shape are read from pg_catalog here and information_schema is asked for ' +
      'neither: it is probed last, and only ever reported - as `informationSchemaVisible`, plus ' +
      'an `informationSchemaNote` when it disagrees with pg_attribute. WHAT A ZERO ' +
      'MEANS DEPENDS ON THE KIND, so `informationSchemaNote` branches on it rather than asserting ' +
      'privilege from the count. For a TABLE or a plain VIEW, a zero beside a non-zero ' +
      'pg_attribute count is positive evidence that the role has no privilege. For a MATERIALIZED ' +
      'VIEW it says nothing about privilege at all - materialized views are not in the SQL ' +
      'standard, so information_schema never lists one at any privilege level and a ' +
      'can_select=TRUE MV returns zero too; there the zero is only evidence that ' +
      'information_schema cannot answer existence. Read selectPrivilege for the grant.'
  },
  {
    id: 'stv-mv-info-is-space-padded',
    measuredOn: '2026-08-14',
    engine: 'redshift',
    question: 'Why does WHERE name = \'mv_foo\' match nothing on stv_mv_info?',
    query:
      'SELECT TRIM(schema) AS schema, TRIM(name) AS name, state, is_stale FROM stv_mv_info ' +
      'WHERE TRIM(schema) = $1 AND TRIM(name) = $2',
    result_note:
      '.name and .schema are fixed-width CHAR, so an untrimmed equality matches nothing and ' +
      'returns zero rows WITHOUT an error. Always TRIM() both sides. Never JOIN it (leader-node ' +
      'only). guard-postgres rules 2 and 4 refuse both shapes through the MCP tools.'
  }
]

// ==============================================================================================
// WHAT REDSHIFT CANNOT DO THAT POSTGRES CAN
// ==============================================================================================
//
// Entries are pushed based on which probe is about to run, not on a relevance check after the
// fact. Emitting the reason is the point: a caller that sees `definition: null` with
// no explanation concludes no DDL exists, and for a Redshift stored procedure that is false -
// the body is retrievable, just not through a catalog SELECT.
const REDSHIFT_UNSUPPORTED = {
  pg_get_functiondef: {
    capability: 'pg_get_functiondef()',
    engine: 'redshift',
    reason:
      'Redshift carries PG 8.0.2-era catalogs and does not implement pg_get_functiondef(), so a ' +
      'function or stored procedure body cannot be reassembled into a CREATE statement by a ' +
      'catalog SELECT the way it can on Postgres.',
    alternative:
      "pg_proc.prosrc holds a UDF's raw body and IS selectable (reported here as " +
      "definitionSource 'pg_proc.prosrc'). For a stored procedure use `SHOW PROCEDURE " +
      '<schema>.<name>` through the MCP query tool - SHOW is on guard-postgres\'s leading-keyword ' +
      'allowlist. This script does not issue it, because it is not a SELECT against a catalog ' +
      'relation and this file holds that line itself (see READ-ONLY DISCIPLINE).'
  },
  prokind: {
    capability: 'pg_proc.prokind',
    engine: 'redshift',
    reason:
      'prokind (which distinguishes f/p/a/w - function, procedure, aggregate, window) arrived in ' +
      'Postgres 11 and does not exist on Redshift, so function-vs-procedure cannot be read off ' +
      'the catalog row.',
    alternative:
      'kind is reported as the generic "routine" on Redshift rather than guessed. proisagg is ' +
      'consulted where present.'
  },
  pg_matviews: {
    capability: 'pg_matviews / relkind = \'m\' (IDENTIFICATION only - the definition IS available)',
    engine: 'redshift',
    reason:
      'Redshift has no pg_matviews view and no pg_class relkind \'m\'. A materialized view is ' +
      "registered in pg_class as an ordinary relkind 'v' row, with its storage in a separate " +
      'generated table (mv_tbl__<name>__0, itself relkind \'r\'). So pg_class alone CANNOT TELL a ' +
      'materialized view from a plain view, and freshness/staleness is not in pg_class at all.',
    alternative:
      'stv_mv_info, queried with TRIM() on both `schema` and `name` and never JOINed, supplies ' +
      'the identification plus state and is_stale. NOTE WHAT IS *NOT* MISSING: because the MV ' +
      "carries a relkind 'v' pg_class row, pg_get_viewdef() RETURNS ITS FULL DEFINITION on " +
      'Redshift - measured live on 2026-08-14 against a production-sized MV, which returned 27392 characters. The gap is IDENTIFICATION and FRESHNESS, not the ' +
      "DDL, and that is what orders a recreate-from-source search: THE CATALOG " +
      'FIRST, then the db-scripts/ SQL tree, then Glue .py. The catalog is first because it ' +
      'answers without an ACL check, so FOUND with selectPrivilege:false is the EXPECTED, ' +
      'SUCCESSFUL result for a denied object and must never be recorded as not_found - a report ' +
      'reads not_found as "no DDL exists". The SQL tree is next because it holds the file a ' +
      'person maintains, which is where a fix lands; Glue is last because it covers one source ' +
      'class of one directory, so a hit there is the narrowest of the three.'
  },
  external_tables: {
    capability: 'Spectrum external tables in pg_class',
    engine: 'redshift',
    reason:
      'An external (Spectrum) table lives in the external catalog, not in pg_class, so the ' +
      'primary relation probe cannot see it at all. A schema named external_* is the signal.',
    alternative:
      'svv_external_tables and svv_external_columns, both probed here. They give location and ' +
      'column shape but no CREATE statement. (svv_table_info is NOT used - it is permission-' +
      'denied for readonly_role and guard-postgres refuses it by name.)'
  }
}

// ==============================================================================================
// PURE HELPERS - everything --selftest exercises. No I/O, no connection.
// ==============================================================================================

/**
 * Collapse the password out of anything DSN-shaped before it can be printed or logged.
 *
 * Called at individual build sites for error and diagnostic strings. Not by a blanket pass: the
 * report is emitted as a bare JSON.stringify and carries no DSN field.
 */
function redact (s) {
  if (s === null || s === undefined) return s
  return String(s).replace(/\S+/g, (tok) => tok.replace(/([a-zA-Z][a-zA-Z0-9+.-]*:\/\/)([^:/\s]+):([^\s]*)@(?=[^@\s]+(?::\d+)?(?:\/|$))/, '$1$2:***@'))
}

const IDENT_RE = /^[A-Za-z_][A-Za-z0-9_$]{0,62}$/

/**
 * Split `schema.name` into validated identifiers.
 *
 * REFUSES rather than sanitises, and refuses BEFORE a connection is opened. These two strings
 * are the only caller-supplied values that reach the database, and they reach it as bind
 * parameters - so this check is defence in depth rather than the only protection. It is here
 * because a name that cannot be an identifier is a CALLER bug, and reporting it as
 * RESOLVER_ERROR up front is more useful than a driver error later.
 *
 * A double-quoted spelling ("schema"."Name") is accepted and unquoted, because that is how a
 * mixed-case object has to be written; the unquoted content still has to pass IDENT_RE.
 */
function parseObjectName (raw) {
  if (typeof raw !== 'string' || raw.trim() === '') {
    return {ok: false, error: '--object is required and must be <schema>.<name>'}
  }
  const s = raw.trim()
  // Split on dots that are not inside double quotes.
  const parts = []
  let cur = ''
  let inQuote = false
  for (let i = 0; i < s.length; i++) {
    const ch = s[i]
    if (ch === '"') { inQuote = !inQuote; continue }
    if (ch === '.' && !inQuote) { parts.push(cur); cur = ''; continue }
    cur += ch
  }
  parts.push(cur)
  if (inQuote) {
    return {ok: false, error: `--object has an unterminated double quote: ${raw}`}
  }
  if (parts.length === 1) {
    return {
      ok: false,
      error:
        `--object must be SCHEMA-QUALIFIED, got '${raw}'. An unqualified name would be resolved ` +
        `against search_path, which differs per role and would silently answer about a different ` +
        `object than the caller meant.`
    }
  }
  if (parts.length > 2) {
    return {
      ok: false,
      error:
        `--object must be exactly <schema>.<name>, got ${parts.length} parts in '${raw}'. A ` +
        `database-qualified three-part name is not resolvable from a single connection.`
    }
  }
  const [schema, name] = parts
  for (const [label, v] of [['schema', schema], ['object name', name]]) {
    if (!IDENT_RE.test(v)) {
      return {
        ok: false,
        error:
          `the ${label} '${v}' is not a plain SQL identifier (expected ` +
          `${IDENT_RE.source}). Refused before connecting.`
      }
    }
  }
  return {ok: true, schema, name, qualified: `${schema}.${name}`}
}

/**
 * SQLSTATE -> outcome.
 *
 * THE TIMEOUT ROW IS THE LOAD-BEARING ONE. 57014 (query_canceled) and every client-side
 * timeout/socket failure are RESOLVER_ERROR, because they are statements about this harness and
 * not about the database. Anything unrecognised is also RESOLVER_ERROR: an unclassified error
 * must never be reported as an absence or a refusal.
 */
function classifyPgError (err) {
  const code = err && err.code ? String(err.code) : ''
  const msg = err && err.message ? String(err.message) : ''

  // Client-side / transport. node-postgres surfaces its own query_timeout as a plain Error.
  if (
    /timeout/i.test(msg) ||
    code === 'ETIMEDOUT' || code === 'ECONNRESET' || code === 'ECONNREFUSED' ||
    code === 'ENOTFOUND' || code === 'EAI_AGAIN' || code === 'EHOSTUNREACH' ||
    code === 'CERT_HAS_EXPIRED' || code === 'DEPTH_ZERO_SELF_SIGNED_CERT'
  ) {
    return OUTCOME.RESOLVER_ERROR
  }

  switch (code) {
    case '57014':       // query_canceled - a timeout, NOT a block and NOT an absence
    case '57P01':        // admin_shutdown
    case '53300':        // too_many_connections
    case '08000': case '08003': case '08006': case '08001': case '08004':
    case '28000': case '28P01':  // auth - a credential fault, ours not theirs
      return OUTCOME.RESOLVER_ERROR
    case '42501':        // insufficient_privilege - THE CATALOG REFUSED
      return OUTCOME.PERMISSION_DENIED
    case '42P01':        // undefined_table
    case '42883':        // undefined_function
    case '42704':        // undefined_object
    case '3F000':        // invalid_schema_name
      return OUTCOME.NOT_FOUND
    default:
      return OUTCOME.RESOLVER_ERROR
  }
}

/**
 * Is this error the "you asked a catalog relation that does not exist HERE" shape?
 *
 * Distinct from classifyPgError's NOT_FOUND: when a PROBE's own catalog relation is missing
 * (stv_mv_info on Postgres, for example) that is a capability gap in the ENGINE, not an absent
 * user object, and must not contribute to a NOT_FOUND verdict about the object being resolved.
 */
function isMissingCatalogRelation (err) {
  const code = err && err.code ? String(err.code) : ''
  const msg = err && err.message ? String(err.message) : ''
  return code === '42P01' || code === '42883' ||
    /relation ".*" does not exist/i.test(msg) ||
    /function .* does not exist/i.test(msg)
}

function relkindToKind (relkind) {
  switch (relkind) {
    case 'r': case 'p': return 'table'
    case 'v': return 'view'
    case 'm': return 'matview'
    case 'f': return 'foreign_table'
    case 'S': return 'sequence'
    case 'i': case 'I': return 'index'
    case 'c': return 'composite_type'
    case 't': return 'toast'
    default: return null
  }
}

/**
 * prokind (PG 11+) -> kind, with the Redshift degradation spelled out.
 *
 * On Redshift prokind does not exist, so `prokind` arrives null; `proisagg` is consulted where
 * present and otherwise the answer is the honest generic 'routine'. It is NOT guessed to be
 * 'function', because function-vs-procedure changes how a caller would invoke it.
 */
function prokindToKind (prokind, proisagg) {
  switch (prokind) {
    case 'f': return 'function'
    case 'p': return 'procedure'
    case 'a': return 'aggregate'
    case 'w': return 'window_function'
    default:
      if (proisagg === true) return 'aggregate'
      return 'routine'
  }
}

/**
 * The engine, from what the SERVER says rather than from what the registry claims.
 *
 * Redshift reports e.g. 'PostgreSQL 8.0.2 on i686-pc-linux-gnu, ... Redshift 1.0.384821'.
 * Deriving this is what lets warehouseMismatch report a registry that disagrees with reality
 * instead of silently applying Postgres assumptions to a Redshift cluster.
 */
function engineFromVersion (versionString) {
  if (typeof versionString !== 'string' || versionString.trim() === '') return null
  return /redshift/i.test(versionString) ? 'redshift' : 'postgres'
}

/**
 * Resolve which warehouse to connect to.
 *
 * Precedence: an explicit --warehouse wins (it is the
 * operator override), otherwise --workspace is resolved through the registry's
 * workspaces.<ws>.warehouse and that value must be a KEY of `warehouses`. There is NO DEFAULT:
 * guessing would query one server and report NOT_FOUND about an object living on the other.
 */
function resolveWarehouse (registry, {workspace, warehouse}) {
  const declared = registry && registry.warehouses ? Object.keys(registry.warehouses) : []
  if (warehouse) {
    if (!declared.includes(warehouse)) {
      return {
        ok: false,
        error:
          `--warehouse '${warehouse}' is not declared in the registry. Declared: ` +
          `${declared.join(', ') || '(none)'}.`
      }
    }
    return {ok: true, warehouse, source: '--warehouse (explicit override)'}
  }
  if (!workspace) {
    return {
      ok: false,
      error:
        'one of --workspace or --warehouse is required. There is no default: guessing the ' +
        'warehouse would query the wrong server and report NOT_FOUND for an object that exists.'
    }
  }
  const ws = registry && registry.workspaces ? registry.workspaces[workspace] : null
  if (!ws) {
    const known = registry && registry.workspaces ? Object.keys(registry.workspaces) : []
    return {
      ok: false,
      error: `--workspace '${workspace}' is not in the registry. Known: ${known.join(', ') || '(none)'}.`
    }
  }
  if (!ws.warehouse) {
    return {
      ok: false,
      error:
        `the registry declares workspace '${workspace}' but no 'warehouse' for it. Add it - the ` +
        `value must be a key of the 'warehouses' map (${declared.join(', ') || 'none declared'}).`
    }
  }
  if (!declared.includes(ws.warehouse)) {
    return {
      ok: false,
      error:
        `workspace '${workspace}' declares warehouse '${ws.warehouse}', which is not a key of ` +
        `the 'warehouses' map (${declared.join(', ') || 'none declared'}).`
    }
  }
  return {
    ok: true,
    warehouse: ws.warehouse,
    source: `evidence-config.json workspaces.${workspace}.warehouse`
  }
}

/**
 * Match a warehouse key to a configured warehouse name. 'redshift' is tested first because 'postgres' would otherwise match a
 * server named e.g. 'redshift-postgres'.
 */
function pickServerForWarehouse (servers, warehouse) {
  const names = Object.keys(servers)
  const exact = names.find(n => n.toLowerCase() === warehouse.toLowerCase())
  if (exact) return exact
  if (warehouse === 'redshift') return names.find(n => /redshift/i.test(n)) || null
  if (warehouse === 'postgres') {
    return names.find(n => /postgres/i.test(n) && !/redshift/i.test(n)) || null
  }
  return names.find(n => n.toLowerCase().includes(warehouse.toLowerCase())) || null
}

/** Redshift CHAR columns come back space-padded. TRIM() in SQL, and belt-and-braces here. */
function trimPadded (v) {
  return typeof v === 'string' ? v.replace(/\s+$/, '') : v
}

/**
 * The outcome decision, as one function over a plain state object so --selftest can drive the
 * whole table without a database.
 *
 * ORDER MATTERS AND IS DELIBERATE:
 *   1. A harness fault (`resolverError`) wins over everything. A run that could not ask cannot
 *      report an answer.
 *   2. A definition (or, for a table, a resolved kind with columns) is FOUND - INDEPENDENTLY of
 *      selectPrivilege. That is this script's reason to exist.
 *   3. The relation exists but nothing could be read from it AND a catalog probe was refused
 *      -> PERMISSION_DENIED. "The catalog refused" is narrower than "the data is denied".
 *   4. A catalog probe was refused but the relation does not exist -> PERMISSION_DENIED (not
 *      NOT_FOUND). The catalog refused first.
 *   5. Nothing knows the name and no probe was refused -> NOT_FOUND.
 *   6. Existence established but no definition and no refusal -> FOUND with definition null and
 *      an `unsupported[]` entry. NOT NOT_FOUND: the object demonstrably exists, and saying
 *      otherwise is the exact conflation this file was written to remove.
 */
function decideOutcome (state) {
  if (state.resolverError) return OUTCOME.RESOLVER_ERROR
  const hasDefinition = typeof state.definition === 'string' && state.definition.length > 0
  if (hasDefinition) return OUTCOME.FOUND
  if (state.exists) {
    if (state.kind === 'table' || state.kind === 'foreign_table' || state.kind === 'external_table') {
      // A table's DDL IS its column shape - there is no definition text to fetch.
      if (Array.isArray(state.columns) && state.columns.length > 0) return OUTCOME.FOUND
    }
    if (state.catalogRefused) return OUTCOME.PERMISSION_DENIED
    // Exists, no text, nothing refused: a real object whose definition this engine does not
    // expose. FOUND, with the gap named.
    return OUTCOME.FOUND
  }
  if (state.catalogRefused) return OUTCOME.PERMISSION_DENIED
  return OUTCOME.NOT_FOUND
}

// ==============================================================================================
// CONFIG / CREDENTIAL LOADING
// ==============================================================================================

// Config and DSNs come from evidence-config.json + environment variables (evidence_config.js).
// loadRegistry() returns {registry, path} where registry has `warehouses` and `workspaces`;
// loadDsns() returns {servers: {<warehouse>: {dsn, source}}, path}. One credential path.
const {loadConfig: loadRegistry, loadDsns} = require('./evidence_config.js')

// ==============================================================================================
// THE QUERIES - constants reading catalog relations or server functions
// ==============================================================================================
//
// Named constants rather than assembled strings, so the complete set of SQL this file can emit
// is readable in one place. $1/$2 are ALWAYS the validated schema and object name.
const QUERIES = {
  // Identity of the connection. Answers "which engine am I actually talking to".
  server:
    'SELECT current_database() AS db, current_user AS usr, version() AS ver',

  // Does the schema exist at all? Separates "no such schema" from "no such object".
  schemaExists:
    'SELECT nspname FROM pg_catalog.pg_namespace WHERE nspname = $1',

  // THE PRIMARY PROBE. pg_class + pg_namespace are world-readable, so this sees an object the
  // role has no privilege on - which information_schema would hide.
  relation:
    'SELECT c.oid AS oid, c.relkind AS relkind, c.relname AS relname, n.nspname AS nspname ' +
    'FROM pg_catalog.pg_class c ' +
    'JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace ' +
    'WHERE n.nspname = $1 AND c.relname = $2',

  // The DATA privilege, asked separately so a failure here degrades to null instead of losing
  // the relation lookup. This is the field that says "blocked", and it is orthogonal to whether
  // the DEFINITION came back.
  privilege:
    "SELECT has_table_privilege(c.oid, 'SELECT') AS can_select " +
    'FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace ' +
    'WHERE n.nspname = $1 AND c.relname = $2',

  // The definition. pg_get_viewdef carries NO ACL check - this is the finding the file is built
  // on. The second argument (pretty) is PG-only; the redshift variant omits it.
  viewdefPretty:
    'SELECT pg_catalog.pg_get_viewdef(c.oid, true) AS definition ' +
    'FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace ' +
    'WHERE n.nspname = $1 AND c.relname = $2',
  viewdefPlain:
    'SELECT pg_get_viewdef(c.oid) AS definition ' +
    'FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace ' +
    'WHERE n.nspname = $1 AND c.relname = $2',

  // Column shape from pg_catalog - NOT privilege-filtered.
  columnsCatalog:
    'SELECT a.attnum AS ordinal, a.attname AS name, ' +
    'pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type, ' +
    'a.attnotnull AS not_null ' +
    'FROM pg_catalog.pg_attribute a ' +
    'JOIN pg_catalog.pg_class c ON c.oid = a.attrelid ' +
    'JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace ' +
    'WHERE n.nspname = $1 AND c.relname = $2 AND a.attnum > 0 AND NOT a.attisdropped ' +
    'ORDER BY a.attnum',

  // information_schema, asked ONLY as a privilege signal. It is privilege-filtered by the SQL
  // standard, so a zero here beside a non-zero from pg_attribute is positive evidence that the
  // role has no privilege - and a demonstration of why nothing may rely on it for existence.
  columnsInfoSchemaCount:
    'SELECT count(*) AS n FROM information_schema.columns ' +
    'WHERE table_schema = $1 AND table_name = $2',

  // Routines. prokind is PG11+; the Redshift variant asks for what 8.0.2 has.
  procPg:
    'SELECT p.oid AS oid, p.proname AS proname, p.prokind AS prokind, ' +
    'pg_catalog.pg_get_function_identity_arguments(p.oid) AS args, ' +
    'pg_catalog.pg_get_function_result(p.oid) AS result_type ' +
    'FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace ' +
    'WHERE n.nspname = $1 AND p.proname = $2',
  procdefPg:
    'SELECT pg_catalog.pg_get_functiondef(p.oid) AS definition ' +
    'FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace ' +
    'WHERE n.nspname = $1 AND p.proname = $2 LIMIT 1',
  procRedshift:
    'SELECT p.oid AS oid, p.proname AS proname, p.proisagg AS proisagg, p.prosrc AS prosrc ' +
    'FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace ' +
    'WHERE n.nspname = $1 AND p.proname = $2',

  // REDSHIFT MATERIALIZED VIEWS. TRIM() ON BOTH COLUMNS, ALWAYS - they are fixed-width CHAR and
  // an untrimmed comparison matches NOTHING with no error. NO JOIN - stv_mv_info is
  // leader-node-only and joining it fails with an error that names no table.
  mvRedshift:
    'SELECT TRIM(schema) AS mv_schema, TRIM(name) AS mv_name, state, is_stale ' +
    'FROM stv_mv_info WHERE TRIM(schema) = $1 AND TRIM(name) = $2',

  // REDSHIFT SPECTRUM. An external table is not in pg_class at all.
  externalTable:
    'SELECT schemaname, tablename, location, input_format ' +
    'FROM svv_external_tables WHERE schemaname = $1 AND tablename = $2',
  externalColumns:
    'SELECT columnnum AS ordinal, columnname AS name, external_type AS data_type ' +
    'FROM svv_external_columns WHERE schemaname = $1 AND tablename = $2 ORDER BY columnnum'
}

/**
 * Every way QUERIES could stop being read-only, as a list of violations. Empty means clean.
 *
 * WHY THIS IS A FUNCTION AND NOT ONLY A SELF-TEST BLOCK
 *
 * This file is the pipeline's SECOND SQL CHANNEL. It opens its own `pg` client and issues its own
 * statements, so `guard-postgres.ps1` never sees any of them: that hook is matched on the four MCP
 * tool names, and nothing here is an MCP call. Every rule that guard
 * enforces - the leading-verb allowlist, the write denylist, the multi-statement check, the
 * unbounded-scan rule - is therefore absent on this path.
 *
 * WHAT STANDS IN FOR IT IS "READ-ONLY BY CONSTRUCTION": every statement is a constant in QUERIES,
 * parameterised with $1/$2, and every one is asserted to lead with SELECT. That reasoning is only
 * as good as its enforcement, and an assertion reachable ONLY under --selftest never executes on
 * the path the pipeline takes - recreate-blocked-objects.js, through an evidence-shell agent, does
 * not pass that flag. A check whose caller cannot fire it is not a check.
 *
 * SO IT RUNS ON EVERY INVOCATION, BEFORE ANY CONNECTION IS OPENED. It costs one pass over a
 * handful of constant strings - there is no query, no credential and no I/O in it - and it is silent
 * unless something is wrong, which is what makes running it unconditionally affordable.
 *
 * ONE RULE, ASKED TWICE: --selftest calls this too, rather than carrying its own copy. Two spellings
 * of the same assertion is drift this repo has already paid for; the verbose self-test reports the
 * violations, and main() refuses to run on them.
 */
function readOnlyViolations () {
  const out = []
  const entries = Object.entries(QUERIES)

  if (entries.length === 0) out.push('QUERIES is empty - nothing to vouch for')

  for (const [name, sql] of entries) {
    if (typeof sql !== 'string' || !sql.trim()) {
      out.push(`QUERIES.${name} is not a non-empty string`)
      continue
    }
    const lead = sql.trim().split(/\s+/)[0].toUpperCase()
    if (lead !== 'SELECT') out.push(`QUERIES.${name} leads with ${lead}, not SELECT`)
    // ONE STATEMENT PER CALL. A semicolon is how a second statement gets in, and the multi-statement
    // rule is the one guard-postgres records as having been the last line of defence when its
    // leading-keyword check only ever saw statement one.
    if (/;/.test(sql)) out.push(`QUERIES.${name} contains a semicolon - one statement per call`)
  }

  const joined = entries.map(([, s]) => String(s)).join(' \n ')
  const writeVerbs = /\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|GRANT|REVOKE|TRUNCATE|COPY|UNLOAD|REFRESH|VACUUM|ANALYZE|SET)\b/i
  const hit = writeVerbs.exec(joined)
  if (hit) out.push(`a write/DDL verb appears in the SQL: ${hit[1].toUpperCase()}`)

  return out
}

// ==============================================================================================
// THE RESOLVER
// ==============================================================================================

/**
 * Run one query, recording its outcome instead of throwing.
 *
 * Every probe is independent by design: a permission error on the privilege probe must not cost
 * us the definition, and a missing catalog relation on one engine must not look like an absent
 * object. `classification` records what this probe observed; decideOutcome reads the aggregate
 * state.
 */
async function probe (client, label, sql, params, diagnostics) {
  try {
    const r = await client.query(sql, params)
    diagnostics.push({probe: label, status: 'ok', rows: r.rows.length})
    return {ok: true, rows: r.rows}
  } catch (e) {
    const classification = classifyPgError(e)
    diagnostics.push({
      probe: label,
      status: 'error',
      sqlstate: e && e.code ? String(e.code) : null,
      classification,
      missingCatalogRelation: isMissingCatalogRelation(e),
      message: redact(e && e.message ? e.message : String(e))
    })
    return {ok: false, error: e, classification, missingCatalogRelation: isMissingCatalogRelation(e)}
  }
}

/**
 * Resolve one object. Returns the report object; never throws for a database condition.
 *
 * `opts.Client` is injected so the shape of this function is testable; production passes
 * require('pg').Client.
 */
async function resolveObject (opts) {
  const started = Date.now()
  const diagnostics = []
  const unsupported = []
  const report = {
    object: null,
    schema: null,
    name: null,
    warehouse: opts.warehouse || null,
    warehouseSource: opts.warehouseSource || null,
    engine: null,
    engineSource: null,
    warehouseMismatch: null,
    outcome: OUTCOME.RESOLVER_ERROR,
    outcomeMeaning: null,
    kind: null,
    definition: null,
    definitionSource: null,
    selectPrivilege: null,
    selectPrivilegeNote: null,
    columns: [],
    columnSource: null,
    informationSchemaVisible: null,
    unsupported,
    diagnostics,
    error: null,
    timedOut: false,
    elapsedMs: null
  }

  const parsed = parseObjectName(opts.object)
  if (!parsed.ok) {
    report.error = parsed.error
    return finish(report, started, {resolverError: true})
  }
  report.object = parsed.qualified
  report.schema = parsed.schema
  report.name = parsed.name

  const Client = opts.Client
  const client = new Client({
    connectionString: opts.dsn,
    // BOTH TIMEOUTS ARE CLIENT-SIDE, deliberately: node-postgres implements query_timeout in
    // the driver, so no `SET statement_timeout` statement is emitted and this file's
    // "only SELECTs" claim stays literally true. A wall-clock deadline wraps the whole run
    // below as the backstop for a hang that neither of these covers.
    connectionTimeoutMillis: Math.min(opts.timeoutMs, 10000),
    query_timeout: opts.timeoutMs,
    application_name: 'rca-fetch-object-ddl'
  })

  try {
    await client.connect()
  } catch (e) {
    report.error =
      'could not connect to the ' + report.warehouse + ' warehouse: ' +
      redact(e && e.message ? e.message : String(e))
    report.timedOut = /timeout/i.test(String(e && e.message))
    diagnostics.push({probe: 'connect', status: 'error', message: redact(String(e && e.message))})
    try { await client.end() } catch (_) { /* already down */ }
    return finish(report, started, {resolverError: true})
  }

  const params = [parsed.schema, parsed.name]
  let catalogRefused = false
  let exists = false

  try {
    // ---- 1. WHICH ENGINE IS THIS, REALLY -----------------------------------------------------
    const srv = await probe(client, 'server', QUERIES.server, [], diagnostics)
    if (srv.ok && srv.rows[0]) {
      report.engine = engineFromVersion(srv.rows[0].ver)
      report.engineSource = 'version()'
      report.connectedAs = {db: srv.rows[0].db, user: srv.rows[0].usr}
      if (report.warehouse && report.engine && report.warehouse !== report.engine) {
        report.warehouseMismatch =
          `the registry declares warehouse '${report.warehouse}' but version() reports a ` +
          `'${report.engine}' server. The engine-specific probes below follow version(), not the ` +
          `registry - but one of the two declarations is wrong and should be fixed.`
      }
    } else {
      // Cannot even ask version(). Fall back to the declared warehouse so the engine-specific
      // probes still run, and say which source was used.
      report.engine = report.warehouse
      report.engineSource = 'registry warehouse (version() failed)'
    }
    const isRedshift = report.engine === 'redshift'

    // ---- 2. DOES THE SCHEMA EXIST ------------------------------------------------------------
    const sch = await probe(client, 'schemaExists', QUERIES.schemaExists, [parsed.schema], diagnostics)
    report.schemaExists = sch.ok ? sch.rows.length > 0 : null
    if (sch.ok && !sch.rows.length && /^external_/i.test(parsed.schema) && isRedshift) {
      report.schemaExistsNote =
        'not in pg_namespace, which is expected for a Spectrum external schema - see the ' +
        'external table probe below.'
    }
    if (!sch.ok && sch.classification === OUTCOME.PERMISSION_DENIED) catalogRefused = true

    // ---- 3. THE RELATION ---------------------------------------------------------------------
    const rel = await probe(client, 'relation', QUERIES.relation, params, diagnostics)
    if (!rel.ok && rel.classification === OUTCOME.PERMISSION_DENIED) catalogRefused = true
    if (!rel.ok && rel.classification === OUTCOME.RESOLVER_ERROR && !rel.missingCatalogRelation) {
      report.error = 'the pg_class probe failed: ' + redact(String(rel.error && rel.error.message))
      report.timedOut = /timeout/i.test(String(rel.error && rel.error.message)) ||
        (rel.error && rel.error.code === '57014')
      return finish(report, started, {resolverError: true, catalogRefused})
    }

    let oid = null
    if (rel.ok && rel.rows.length) {
      exists = true
      oid = rel.rows[0].oid
      report.kind = relkindToKind(rel.rows[0].relkind)
      report.relkind = rel.rows[0].relkind
    }

    // ---- 4. THE DATA PRIVILEGE (orthogonal to everything else) -------------------------------
    if (exists) {
      const priv = await probe(client, 'privilege', QUERIES.privilege, params, diagnostics)
      if (priv.ok && priv.rows.length) {
        report.selectPrivilege = priv.rows[0].can_select === true
        report.selectPrivilegeNote = report.selectPrivilege
          ? 'the role may SELECT this object\'s data.'
          : 'THE ROLE MAY NOT SELECT THIS OBJECT\'S DATA. That is what "blocked" means, and it ' +
            'is INDEPENDENT of whether the definition below was retrieved - catalog visibility ' +
            'and data privilege are separate grants.'
      } else if (!priv.ok) {
        report.selectPrivilegeNote =
          'has_table_privilege() could not be evaluated (' +
          redact(String(priv.error && priv.error.message)) + '), so the privilege state is ' +
          'unknown rather than false.'
      }
    }

    // ---- 5. THE DEFINITION -------------------------------------------------------------------
    if (exists && (report.kind === 'view' || report.kind === 'matview')) {
      // Pretty-printing is a PG nicety; Redshift's pg_get_viewdef takes one argument.
      const q = isRedshift ? QUERIES.viewdefPlain : QUERIES.viewdefPretty
      const src = isRedshift ? 'pg_get_viewdef(oid)' : 'pg_get_viewdef(oid, true)'
      let def = await probe(client, 'viewdef', q, params, diagnostics)
      if (!def.ok && !isRedshift) {
        // Two-argument form unavailable: retry the one-argument spelling before giving up, so a
        // server older than expected degrades instead of reporting nothing.
        def = await probe(client, 'viewdefFallback', QUERIES.viewdefPlain, params, diagnostics)
      }
      if (def.ok && def.rows.length && def.rows[0].definition) {
        report.definition = String(def.rows[0].definition)
        report.definitionSource = src
      } else if (!def.ok && def.classification === OUTCOME.PERMISSION_DENIED) {
        catalogRefused = true
      } else if (def.ok && def.rows.length && def.rows[0].definition === null) {
        // The relation exists and the function ran but yielded nothing. This is NOT a privilege-
        // suppressed definition - pg_get_viewdef carries no ACL check, so a relation the role
        // cannot SELECT still yields its full text (LIVE_FINDINGS[catalog-beats-privilege]). It is
        // the second half of the PERMISSION_DENIED rule at the top of this file: a definition
        // function returning null on a relation that demonstrably exists. Reported as a catalog
        // refusal rather than as an absence, because the object is there.
        catalogRefused = true
        diagnostics.push({
          probe: 'viewdef',
          status: 'null-definition',
          note:
            'pg_get_viewdef returned NULL for a relation that exists in pg_class. Treated as ' +
            'PERMISSION_DENIED (the catalog refused), not as NOT_FOUND (the object is absent).'
        })
      }
    }

    // ---- 6. ROUTINES (only if no relation matched) --------------------------------------------
    if (!exists) {
      if (isRedshift) {
        unsupported.push(REDSHIFT_UNSUPPORTED.pg_get_functiondef)
        unsupported.push(REDSHIFT_UNSUPPORTED.prokind)
        const pr = await probe(client, 'procRedshift', QUERIES.procRedshift, params, diagnostics)
        if (pr.ok && pr.rows.length) {
          exists = true
          report.kind = prokindToKind(null, pr.rows[0].proisagg === true)
          report.overloads = pr.rows.length
          if (pr.rows[0].prosrc) {
            report.definition = String(pr.rows[0].prosrc)
            report.definitionSource = 'pg_proc.prosrc'
            report.definitionNote =
              'this is the routine BODY as stored, not a CREATE statement - Redshift has no ' +
              'pg_get_functiondef(). See unsupported[] for the alternative.'
          }
        } else if (!pr.ok && pr.classification === OUTCOME.PERMISSION_DENIED) {
          catalogRefused = true
        }
      } else {
        const pr = await probe(client, 'procPg', QUERIES.procPg, params, diagnostics)
        if (pr.ok && pr.rows.length) {
          exists = true
          report.kind = prokindToKind(pr.rows[0].prokind, false)
          report.overloads = pr.rows.length
          report.signature = pr.rows.map(r => `${parsed.name}(${r.args || ''}) -> ${r.result_type || '?'}`)
          const pd = await probe(client, 'procdefPg', QUERIES.procdefPg, params, diagnostics)
          if (pd.ok && pd.rows.length && pd.rows[0].definition) {
            report.definition = String(pd.rows[0].definition)
            report.definitionSource = 'pg_get_functiondef(oid)'
            if (pr.rows.length > 1) {
              report.definitionNote =
                `${pr.rows.length} overloads exist; the definition above is one of them. See ` +
                `signature[] for the full list.`
            }
          } else if (!pd.ok && pd.classification === OUTCOME.PERMISSION_DENIED) {
            catalogRefused = true
          }
        } else if (!pr.ok && pr.classification === OUTCOME.PERMISSION_DENIED) {
          catalogRefused = true
        }
      }
    }

    // ---- 7. REDSHIFT MATERIALIZED VIEWS -------------------------------------------------------
    // Run even when a relation matched, because on Redshift an MV's pg_class row (if any) does
    // not carry relkind 'm' and stv_mv_info is the only thing that identifies it as an MV.
    if (isRedshift) {
      const mv = await probe(client, 'stv_mv_info', QUERIES.mvRedshift, params, diagnostics)
      if (mv.ok && mv.rows.length) {
        exists = true
        report.kind = 'matview'
        report.matviewState = {
          state: mv.rows[0].state,
          isStale: mv.rows[0].is_stale,
          schema: trimPadded(mv.rows[0].mv_schema),
          name: trimPadded(mv.rows[0].mv_name)
        }
        // THE GAP IS DECLARED EITHER WAY, and it is a gap in IDENTIFICATION, not in the
        // definition: pg_class calls a Redshift MV a plain view and only stv_mv_info knows
        // better, while pg_get_viewdef answers for it - so step 5 above will usually already
        // have filled `definition` in.
        unsupported.push(REDSHIFT_UNSUPPORTED.pg_matviews)
        if (!report.definition) {
          report.definitionNote =
            'stv_mv_info confirms this materialized view EXISTS, and no definition text could be ' +
            'retrieved for it. Reported as FOUND-with-a-gap rather than NOT_FOUND, because the ' +
            'object is demonstrably there. THIS IS UNUSUAL ON REDSHIFT - an MV normally carries a ' +
            "relkind 'v' pg_class row whose pg_get_viewdef() answers - so check the diagnostics " +
            'for a refused or failed viewdef probe before concluding that no DDL exists.'
        } else {
          report.definitionNote =
            'IDENTIFIED AS A MATERIALIZED VIEW BY stv_mv_info, not by pg_class - Redshift ' +
            "registers an MV as relkind 'v', so pg_class alone would have called this a plain " +
            'view. The definition above still comes from pg_get_viewdef, which answers for a ' +
            'Redshift MV exactly as it does for a view.'
        }
      } else if (!mv.ok && mv.missingCatalogRelation) {
        diagnostics.push({
          probe: 'stv_mv_info',
          status: 'absent',
          note: 'stv_mv_info does not exist here, which is expected off Redshift.'
        })
      } else if (!mv.ok && mv.classification === OUTCOME.PERMISSION_DENIED) {
        catalogRefused = true
      }
    }

    // ---- 8. REDSHIFT SPECTRUM EXTERNAL TABLES -------------------------------------------------
    if (isRedshift && !exists) {
      unsupported.push(REDSHIFT_UNSUPPORTED.external_tables)
      const ext = await probe(client, 'svv_external_tables', QUERIES.externalTable, params, diagnostics)
      if (ext.ok && ext.rows.length) {
        exists = true
        report.kind = 'external_table'
        report.externalLocation = ext.rows[0].location
        const ec = await probe(client, 'svv_external_columns', QUERIES.externalColumns, params, diagnostics)
        if (ec.ok && ec.rows.length) {
          report.columns = ec.rows.map(r => ({
            ordinal: Number(r.ordinal),
            name: trimPadded(r.name),
            dataType: trimPadded(r.data_type),
            nullable: null
          }))
          report.columnSource = 'svv_external_columns'
        }
      } else if (!ext.ok && ext.classification === OUTCOME.PERMISSION_DENIED) {
        catalogRefused = true
      }
    }

    // ---- 9. COLUMN SHAPE ----------------------------------------------------------------------
    if (exists && report.columns.length === 0 && report.kind !== 'routine' &&
        report.kind !== 'function' && report.kind !== 'procedure' && report.kind !== 'aggregate') {
      const cols = await probe(client, 'columnsCatalog', QUERIES.columnsCatalog, params, diagnostics)
      if (cols.ok && cols.rows.length) {
        report.columns = cols.rows.map(r => ({
          ordinal: Number(r.ordinal),
          name: r.name,
          dataType: r.data_type,
          nullable: r.not_null !== true
        }))
        report.columnSource = 'pg_catalog.pg_attribute (NOT privilege-filtered)'
      } else if (!cols.ok && cols.classification === OUTCOME.PERMISSION_DENIED) {
        catalogRefused = true
      }

      // The privilege signal. Asked LAST and never relied upon.
      const isc = await probe(
        client, 'columnsInfoSchemaCount', QUERIES.columnsInfoSchemaCount, params, diagnostics
      )
      if (isc.ok && isc.rows.length) {
        const n = Number(isc.rows[0].n)
        report.informationSchemaVisible = n > 0
        if (n === 0 && report.columns.length > 0) {
          // TWO REASONS FOR A ZERO HERE, AND THEY LICENSE DIFFERENT CONCLUSIONS.
          // MATERIALIZED VIEWS ARE NOT IN THE SQL STANDARD, so information_schema does not list
          // them AT ALL, at any privilege level - a can_select=TRUE MV returns zero here too.
          // Only for a table or a plain VIEW is a zero attributable to the privilege filter, so
          // the note branches on `kind` rather than asserting privilege from the count alone.
          report.informationSchemaNote = report.kind === 'matview'
            ? `information_schema.columns returned 0 rows while pg_attribute returned ` +
              `${report.columns.length}. FOR A MATERIALIZED VIEW THIS SAYS NOTHING ABOUT ` +
              `PRIVILEGE: materialized views are not in the SQL standard, so information_schema ` +
              `never lists one, at any privilege level. Read selectPrivilege for the grant. What ` +
              `it does show is that information_schema cannot be used for existence at all here ` +
              `- a resolver relying on it would report NOT_FOUND, with no error, for an MV whose ` +
              `full shape and definition are available from pg_catalog.`
            : `information_schema.columns returned 0 rows while pg_attribute returned ` +
              `${report.columns.length}. information_schema is PRIVILEGE-FILTERED by the SQL ` +
              `standard, so for a ${report.kind || 'relation'} this is positive evidence that ` +
              `the role has no privilege on the object - NOT evidence that it is absent. A ` +
              `resolver reading information_schema alone would report NOT_FOUND here, with no ` +
              `error, for an object that exists and whose full shape and definition are ` +
              `available.`
        }
      }
    }

    report.outcome = decideOutcome({
      resolverError: false,
      exists,
      kind: report.kind,
      definition: report.definition,
      columns: report.columns,
      catalogRefused
    })
    return finish(report, started, {resolverError: false, catalogRefused, exists})
  } catch (e) {
    // Anything that escapes a probe is a harness fault by definition.
    report.error = 'unexpected resolver failure: ' + redact(e && e.stack ? e.stack : String(e))
    report.timedOut = /timeout/i.test(String(e && e.message))
    return finish(report, started, {resolverError: true, catalogRefused})
  } finally {
    try { await client.end() } catch (_) { /* nothing to do */ }
  }
}

function finish (report, started, state) {
  if (state.resolverError) report.outcome = OUTCOME.RESOLVER_ERROR
  report.elapsedMs = Date.now() - started
  report.catalogRefused = state.catalogRefused === true
  report.exists = state.exists === true
  report.outcomeMeaning = OUTCOME_MEANING[report.outcome]
  if (report.outcome === OUTCOME.FOUND && report.selectPrivilege === false) {
    report.headline =
      'THE CATALOG ANSWERED FOR A BLOCKED OBJECT: the role cannot SELECT this object\'s data, ' +
      'and its DDL was retrieved from the catalog anyway. Recreate-from-source is not needed here.'
  }
  return report
}

const OUTCOME_MEANING = {
  [OUTCOME.FOUND]:
    'the catalog answered. Check selectPrivilege separately - FOUND says nothing about whether ' +
    'the DATA is readable, and definition may be null for a table (whose shape IS its DDL) or ' +
    'for an object whose engine exposes no definition text (see unsupported[]).',
  [OUTCOME.NOT_FOUND]:
    'no catalog knows this name. Check schemaExists to tell "no such schema" from "no such ' +
    'object in that schema". This is an absence, NOT a refusal.',
  [OUTCOME.PERMISSION_DENIED]:
    'THE CATALOG ITSELF REFUSED (SQLSTATE 42501, or pg_get_viewdef returning null for a view that ' +
    'exists - routines with a null definition are FOUND with definition null). This is NOT the ' +
    'same as the role being unable to SELECT the data - that is selectPrivilege, and it is ' +
    'compatible with FOUND.',
  [OUTCOME.RESOLVER_ERROR]:
    'THIS HARNESS FAILED - no DSN, bad arguments, unreachable server, timeout, or an ' +
    'unclassified error. A timeout is ALWAYS this and never one of the other three: it says ' +
    'nothing about the object, so writing it up as a finding about the data would be wrong.'
}

// ==============================================================================================
// SELFTEST - parsing and classification, no connection and no credentials
// ==============================================================================================
//
// Follows fetch_glue_job_runs.py --selftest: a real assertion count printed at the end, so a
// suite that silently ran nothing is visible. Every check here is over a PURE function, which is
// exactly the part a live probe cannot cover: a live warehouse cannot be made to return SQLSTATE
// 57014 on demand.
function selftest () {
  let passed = 0
  let failed = 0
  const fail = (label, detail) => {
    failed++
    console.log(`  FAIL  ${label}${detail ? ' -- ' + detail : ''}`)
  }
  const check = (label, cond, detail) => {
    if (cond) { passed++; console.log(`  ok    ${label}`) } else fail(label, detail)
  }
  const eq = (label, actual, expected) =>
    check(label, actual === expected, `expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`)

  console.log('--- parseObjectName ---')
  const p1 = parseObjectName('example_schema.vw_example')
  check('accepts a plain schema-qualified name', p1.ok)
  eq('  schema', p1.schema, 'example_schema')
  eq('  name', p1.name, 'vw_example')
  const p2 = parseObjectName('"example_schema"."Mixed_Case"')
  check('accepts a double-quoted spelling', p2.ok)
  eq('  unquoted schema', p2.schema, 'example_schema')
  eq('  case preserved', p2.name, 'Mixed_Case')
  check('rejects an unqualified name', !parseObjectName('vw_thing').ok)
  check('  and says why (search_path)', /search_path/.test(parseObjectName('vw_thing').error))
  check('rejects a three-part name', !parseObjectName('db.schema.obj').ok)
  check('rejects an empty --object', !parseObjectName('').ok)
  check('rejects undefined', !parseObjectName(undefined).ok)
  check('rejects a semicolon payload', !parseObjectName('a.b; DROP TABLE x').ok)
  check('rejects a quote payload', !parseObjectName("a.b'--").ok)
  check('rejects a comment payload', !parseObjectName('a.b--c').ok)
  check('rejects a space in a name', !parseObjectName('a.b c').ok)
  check('rejects a leading digit', !parseObjectName('a.1b').ok)
  check('rejects an unterminated quote', !parseObjectName('"a.b').ok)
  check('accepts $ in an identifier', parseObjectName('a.b$c').ok)
  check('accepts a leading underscore', parseObjectName('_a._b').ok)
  check('trims surrounding whitespace', parseObjectName('  a.b  ').ok)
  eq('  and keeps the qualified form', parseObjectName(' a.b ').qualified, 'a.b')
  check('rejects a 64-char identifier', !parseObjectName('a.' + 'x'.repeat(64)).ok)
  check('accepts a 63-char identifier', parseObjectName('a.' + 'x'.repeat(63)).ok)

  console.log('--- classifyPgError: the timeout rule ---')
  eq('57014 query_canceled -> RESOLVER_ERROR', classifyPgError({code: '57014'}), OUTCOME.RESOLVER_ERROR)
  eq('  not PERMISSION_DENIED', classifyPgError({code: '57014'}) !== OUTCOME.PERMISSION_DENIED, true)
  eq('  not NOT_FOUND', classifyPgError({code: '57014'}) !== OUTCOME.NOT_FOUND, true)
  eq('client query_timeout -> RESOLVER_ERROR',
    classifyPgError({message: 'Query read timeout'}), OUTCOME.RESOLVER_ERROR)
  eq('ETIMEDOUT -> RESOLVER_ERROR', classifyPgError({code: 'ETIMEDOUT'}), OUTCOME.RESOLVER_ERROR)
  eq('connection timeout text -> RESOLVER_ERROR',
    classifyPgError({message: 'timeout expired'}), OUTCOME.RESOLVER_ERROR)

  console.log('--- classifyPgError: the other three ---')
  eq('42501 -> PERMISSION_DENIED', classifyPgError({code: '42501'}), OUTCOME.PERMISSION_DENIED)
  eq('42P01 -> NOT_FOUND', classifyPgError({code: '42P01'}), OUTCOME.NOT_FOUND)
  eq('42883 -> NOT_FOUND', classifyPgError({code: '42883'}), OUTCOME.NOT_FOUND)
  eq('42704 -> NOT_FOUND', classifyPgError({code: '42704'}), OUTCOME.NOT_FOUND)
  eq('3F000 -> NOT_FOUND', classifyPgError({code: '3F000'}), OUTCOME.NOT_FOUND)
  eq('08006 -> RESOLVER_ERROR', classifyPgError({code: '08006'}), OUTCOME.RESOLVER_ERROR)
  eq('28P01 auth -> RESOLVER_ERROR', classifyPgError({code: '28P01'}), OUTCOME.RESOLVER_ERROR)
  eq('53300 -> RESOLVER_ERROR', classifyPgError({code: '53300'}), OUTCOME.RESOLVER_ERROR)
  eq('unknown SQLSTATE -> RESOLVER_ERROR', classifyPgError({code: 'XX000'}), OUTCOME.RESOLVER_ERROR)
  eq('no code at all -> RESOLVER_ERROR', classifyPgError({}), OUTCOME.RESOLVER_ERROR)
  eq('null error -> RESOLVER_ERROR', classifyPgError(null), OUTCOME.RESOLVER_ERROR)
  eq('redshift leader-node join error -> RESOLVER_ERROR',
    classifyPgError({code: '0A000', message: 'Specified types or functions (one per INFO message) not supported on Redshift tables'}),
    OUTCOME.RESOLVER_ERROR)

  console.log('--- isMissingCatalogRelation ---')
  check('42P01 is a missing catalog relation', isMissingCatalogRelation({code: '42P01'}))
  check('message form is recognised',
    isMissingCatalogRelation({message: 'relation "stv_mv_info" does not exist'}))
  check('function form is recognised',
    isMissingCatalogRelation({message: 'function pg_get_functiondef(oid) does not exist'}))
  check('42501 is NOT a missing relation', !isMissingCatalogRelation({code: '42501'}))

  console.log('--- relkindToKind / prokindToKind ---')
  eq("relkind 'v'", relkindToKind('v'), 'view')
  eq("relkind 'm'", relkindToKind('m'), 'matview')
  eq("relkind 'r'", relkindToKind('r'), 'table')
  eq("relkind 'p'", relkindToKind('p'), 'table')
  eq("relkind 'f'", relkindToKind('f'), 'foreign_table')
  eq("relkind 'S'", relkindToKind('S'), 'sequence')
  eq('unknown relkind is null, not guessed', relkindToKind('z'), null)
  eq("prokind 'f'", prokindToKind('f'), 'function')
  eq("prokind 'p'", prokindToKind('p'), 'procedure')
  eq("prokind 'a'", prokindToKind('a'), 'aggregate')
  eq("prokind 'w'", prokindToKind('w'), 'window_function')
  eq('no prokind (Redshift) degrades to routine, not function', prokindToKind(null), 'routine')
  eq('  proisagg still recognised', prokindToKind(null, true), 'aggregate')

  console.log('--- engineFromVersion ---')
  eq('Redshift banner',
    engineFromVersion('PostgreSQL 8.0.2 on i686-pc-linux-gnu, compiled by GCC gcc (GCC) 3.4.2 20041017 (Red Hat 3.4.2-6.fc3), Redshift 1.0.384821'),
    'redshift')
  eq('plain Postgres banner',
    engineFromVersion('PostgreSQL 14.10 on x86_64-pc-linux-gnu'), 'postgres')
  eq('empty version -> null, not a guess', engineFromVersion(''), null)
  eq('missing version -> null', engineFromVersion(undefined), null)

  console.log('--- redact ---')
  eq('password removed from a DSN',
    redact('postgresql://readonly_role:s3cr$t@db.example:5432/db?sslmode=no-verify'),
    'postgresql://readonly_role:***@db.example:5432/db?sslmode=no-verify')
  eq('short scheme too',
    redact('postgres://u:p@h:5432/d'), 'postgres://u:***@h:5432/d')
  check('a DSN inside a longer message is redacted',
    !/:hunter2@/.test(redact('connect ECONNREFUSED for postgresql://u:hunter2@h:5432/d')))
  eq('a non-DSN string is untouched', redact('plain text'), 'plain text')
  eq('null passes through', redact(null), null)
  eq('password with @ characters is fully masked',
    redact('postgres://u:p@ss@w@rd@host:5432/db'), 'postgres://u:***@host:5432/db')
  check('no @ password fragments leaked',
    !/(p@ss|w@rd|ss@w)/.test(redact('postgres://u:p@ss@w@rd@host:5432/db')))
  eq('two DSNs in one line',
    redact('redshift://a:b@h1:5439/x and postgres://c:d@h2:5432/y'),
    'redshift://a:***@h1:5439/x and postgres://c:***@h2:5432/y')
  eq('password containing :// is fully masked',
    redact('postgres://u:pass://word@host/db'), 'postgres://u:***@host/db')
  check('no password fragments leaked from :// password',
    !/pass|word/.test(redact('postgres://u:pass://word@host/db')))
  eq('DSN in JSON object is redacted',
    redact('{"dsn":"postgres://u:pw@host:5432/db"}'), '{"dsn":"postgres://u:***@host:5432/db"}')
  eq('DSN in double-quoted string is redacted',
    redact('"postgres://u:pw@host/db"'), '"postgres://u:***@host/db"')

  console.log('--- resolveWarehouse: reads registry.warehouse, and never defaults one ---')
  const REG = {
    warehouses: {postgres: {}, redshift: {}},
    workspaces: {
      workspace_a: {warehouse: 'postgres'},
      workspace_b: {warehouse: 'redshift'},
      broken: {},
      bogus: {warehouse: 'oracle'}
    }
  }
  const rw1 = resolveWarehouse(REG, {workspace: 'workspace_a'})
  check('workspace_a resolves', rw1.ok)
  eq('  to postgres', rw1.warehouse, 'postgres')
  check('  and names the registry as the source', /workspaces\.workspace_a\.warehouse/.test(rw1.source))
  eq('workspace_b resolves to redshift', resolveWarehouse(REG, {workspace: 'workspace_b'}).warehouse, 'redshift')
  check('an explicit --warehouse wins', resolveWarehouse(REG, {workspace: 'workspace_a', warehouse: 'redshift'}).warehouse === 'redshift')
  check('an undeclared --warehouse is refused', !resolveWarehouse(REG, {warehouse: 'oracle'}).ok)
  check('an unknown workspace is refused', !resolveWarehouse(REG, {workspace: 'Nope'}).ok)
  check('a workspace with no warehouse is refused, not defaulted',
    !resolveWarehouse(REG, {workspace: 'broken'}).ok)
  check('a warehouse that is not a warehouses[] key is refused',
    !resolveWarehouse(REG, {workspace: 'bogus'}).ok)
  check('neither flag is refused (no default)', !resolveWarehouse(REG, {}).ok)
  check('  and the message says why guessing is wrong',
    /NOT_FOUND/.test(resolveWarehouse(REG, {}).error))

  console.log('--- pickServerForWarehouse ---')
  const SERVERS = {postgres: {}, redshift: {}}
  eq('postgres -> postgres', pickServerForWarehouse(SERVERS, 'postgres'), 'postgres')
  eq('redshift -> redshift', pickServerForWarehouse(SERVERS, 'redshift'), 'redshift')
  eq('redshift is not matched by the postgres arm',
    pickServerForWarehouse({'redshift-postgres': {}}, 'postgres'), null)
  eq('  but IS matched by the redshift arm',
    pickServerForWarehouse({'redshift-postgres': {}}, 'redshift'), 'redshift-postgres')
  eq('no server -> null', pickServerForWarehouse({}, 'postgres'), null)

  console.log('--- trimPadded (stv_mv_info CHAR padding) ---')
  eq('trailing spaces removed', trimPadded('mv_foo          '), 'mv_foo')
  eq('non-string passes through', trimPadded(42), 42)
  eq('null passes through', trimPadded(null), null)

  console.log('--- decideOutcome: the four values ---')
  eq('a definition is FOUND',
    decideOutcome({exists: true, kind: 'view', definition: 'SELECT 1'}), OUTCOME.FOUND)
  eq('FOUND EVEN WHEN THE DATA IS DENIED (the whole point)',
    decideOutcome({exists: true, kind: 'view', definition: 'SELECT 1', selectPrivilege: false}),
    OUTCOME.FOUND)
  eq('a table with columns is FOUND without a definition',
    decideOutcome({exists: true, kind: 'table', definition: null, columns: [{name: 'a'}]}),
    OUTCOME.FOUND)
  eq('an existing object whose engine has no definition text is FOUND, not NOT_FOUND',
    decideOutcome({exists: true, kind: 'matview', definition: null, columns: []}), OUTCOME.FOUND)
  eq('nothing found anywhere is NOT_FOUND',
    decideOutcome({exists: false, definition: null, columns: []}), OUTCOME.NOT_FOUND)
  eq('a refused catalog with no object is PERMISSION_DENIED, not NOT_FOUND',
    decideOutcome({exists: false, catalogRefused: true}), OUTCOME.PERMISSION_DENIED)
  eq('a refused definition on an existing relation is PERMISSION_DENIED',
    decideOutcome({exists: true, kind: 'view', definition: null, catalogRefused: true}),
    OUTCOME.PERMISSION_DENIED)
  eq('a resolver error beats everything, including a definition',
    decideOutcome({resolverError: true, exists: true, kind: 'view', definition: 'SELECT 1'}),
    OUTCOME.RESOLVER_ERROR)
  eq('a resolver error beats a refusal',
    decideOutcome({resolverError: true, catalogRefused: true}), OUTCOME.RESOLVER_ERROR)
  eq('a resolver error beats an absence',
    decideOutcome({resolverError: true, exists: false}), OUTCOME.RESOLVER_ERROR)

  console.log('--- the four outcomes are distinct and all documented ---')
  const outs = Object.values(OUTCOME)
  eq('exactly four outcomes', outs.length, 4)
  eq('all four have a meaning', outs.filter(o => OUTCOME_MEANING[o]).length, 4)
  eq('all four have an exit code', outs.filter(o => EXIT_CODE[o] !== undefined).length, 4)
  check('FOUND exits 0', EXIT_CODE[OUTCOME.FOUND] === 0)
  check('the other three exit non-zero',
    outs.filter(o => o !== OUTCOME.FOUND).every(o => EXIT_CODE[o] !== 0))
  check('NOT_FOUND and PERMISSION_DENIED have DIFFERENT exit codes',
    EXIT_CODE[OUTCOME.NOT_FOUND] !== EXIT_CODE[OUTCOME.PERMISSION_DENIED])
  check("the PERMISSION_DENIED meaning warns it is not the same as selectPrivilege",
    /selectPrivilege/.test(OUTCOME_MEANING[OUTCOME.PERMISSION_DENIED]))
  check('the RESOLVER_ERROR meaning states the timeout rule',
    /timeout/i.test(OUTCOME_MEANING[OUTCOME.RESOLVER_ERROR]))

  console.log('--- read-only discipline, asserted over the SQL this file can emit ---')
  const sqls = Object.entries(QUERIES)
  eq('every query is present', sqls.length > 0, true)

  // THE SAME FUNCTION main() REFUSES TO RUN ON, called rather than re-implemented here. A private
  // copy of the leading-verb loop, the semicolon test and the write-verb regex would be the ONLY
  // place they ran, which asserts the discipline under --selftest and leaves it unenforced on the
  // path the pipeline takes. One rule, two readers: this reports the violations, main() declines to
  // open a connection on them.
  const violations = readOnlyViolations()
  if (violations.length > 0) {
    for (const v of violations) fail(v)
  } else {
    passed++
    console.log(`  ok    all ${sqls.length} queries are provably read-only (leading SELECT, single statement, no write verb)`)
  }
  check('the read-only check main() runs is this same function',
    typeof readOnlyViolations === 'function')
  const joined = sqls.map(([, s]) => s).join(' \n ')
  check('svv_table_info is never queried (permission-denied for readonly_role)',
    !/svv_table_info/i.test(joined))
  check('no semicolon inside a statement (one statement per call)', !/;/.test(joined))
  check('stv_mv_info is TRIM()-compared, never bare',
    /TRIM\(schema\)\s*=\s*\$1/.test(QUERIES.mvRedshift) && /TRIM\(name\)\s*=\s*\$2/.test(QUERIES.mvRedshift))
  check('stv_mv_info is never JOINed (leader-node only)', !/JOIN/i.test(QUERIES.mvRedshift))
  check('every object-scoped query binds parameters rather than concatenating',
    sqls.filter(([n]) => n !== 'server' && n !== 'schemaExists').every(([, s]) => /\$1/.test(s)))
  check('no query names a user schema literally',
    !/example_schema/i.test(joined))

  console.log('--- Redshift capability gaps are declared, not left as empty results ---')
  const gaps = Object.values(REDSHIFT_UNSUPPORTED)
  eq('four gaps declared', gaps.length, 4)
  check('every gap names the engine', gaps.every(g => g.engine === 'redshift'))
  check('every gap has a reason', gaps.every(g => typeof g.reason === 'string' && g.reason.length > 40))
  check('every gap names an alternative', gaps.every(g => typeof g.alternative === 'string' && g.alternative.length > 10))
  check('the MV gap names stv_mv_info as the identification route',
    /stv_mv_info/.test(REDSHIFT_UNSUPPORTED.pg_matviews.alternative))
  check('the MV gap states the definition IS retrievable, by pg_get_viewdef, on Redshift',
    /pg_get_viewdef\(\) RETURNS ITS FULL DEFINITION on Redshift/
      .test(REDSHIFT_UNSUPPORTED.pg_matviews.alternative))
  check('the MV gap is scoped to identification and freshness, and names the catalog-first order',
    /IDENTIFICATION and FRESHNESS, not the DDL/.test(REDSHIFT_UNSUPPORTED.pg_matviews.alternative) &&
    /THE CATALOG FIRST, then the db-scripts\/ SQL tree, then Glue \.py/
      .test(REDSHIFT_UNSUPPORTED.pg_matviews.alternative))
  check('the MV gap says a denied object with a definition is never recorded as not_found',
    /never be recorded as not_found/.test(REDSHIFT_UNSUPPORTED.pg_matviews.alternative))
  check('the functiondef gap names SHOW PROCEDURE as the alternative',
    /SHOW PROCEDURE/.test(REDSHIFT_UNSUPPORTED.pg_get_functiondef.alternative))

  console.log('--- live findings are recorded as data ---')
  check('at least three findings recorded', LIVE_FINDINGS.length >= 3)
  check('each carries a query', LIVE_FINDINGS.every(f => typeof f.query === 'string' && /SELECT/i.test(f.query)))
  check('each carries a result note', LIVE_FINDINGS.every(f => typeof f.result_note === 'string'))
  check('each is dated', LIVE_FINDINGS.every(f => /^\d{4}-\d{2}-\d{2}$/.test(f.measuredOn)))

  console.log('')
  if (failed > 0) {
    console.log(`FAILED: ${failed} of ${passed + failed} checks failed.`)
    return 1
  }
  console.log(`All ${passed} checks passed.`)
  return 0
}

// ==============================================================================================
// CLI
// ==============================================================================================

function parseArgv (argv) {
  const out = {timeoutMs: DEFAULT_TIMEOUT_MS}
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a === '--selftest') out.selftest = true
    else if (a === '--findings') out.findings = true
    else if (a === '--pretty') out.pretty = true
    else if (a === '--help' || a === '-h') out.help = true
    else if (a === '--object') out.object = argv[++i]
    else if (a === '--workspace') out.workspace = argv[++i]
    else if (a === '--warehouse') out.warehouse = argv[++i]
    else if (a === '--timeout-ms') out.timeoutMs = Number(argv[++i])
    else if (a.startsWith('--object=')) out.object = a.slice(9)
    else if (a.startsWith('--workspace=')) out.workspace = a.slice(12)
    else if (a.startsWith('--warehouse=')) out.warehouse = a.slice(12)
    else out.unknown = (out.unknown || []).concat(a)
  }
  return out
}

function emit (report, pretty) {
  console.log(JSON.stringify(report, null, pretty ? 2 : 0))
}

async function main () {
  const opts = parseArgv(process.argv.slice(2))

  if (opts.help) {
    console.log(fs.readFileSync(__filename, 'utf8').split('*/')[0])
    return 0
  }
  if (opts.selftest) return selftest()
  if (opts.findings) { console.log(JSON.stringify(LIVE_FINDINGS, null, 2)); return 0 }

  const bad = (msg) => {
    const r = {
      object: opts.object || null,
      outcome: OUTCOME.RESOLVER_ERROR,
      outcomeMeaning: OUTCOME_MEANING[OUTCOME.RESOLVER_ERROR],
      error: redact(msg),
      definition: null,
      kind: null,
      columns: [],
      unsupported: [],
      diagnostics: []
    }
    emit(r, opts.pretty)
    return EXIT_CODE[OUTCOME.RESOLVER_ERROR]
  }

  if (opts.unknown) return bad(`unrecognised argument(s): ${opts.unknown.join(', ')}`)
  if (!Number.isFinite(opts.timeoutMs) || opts.timeoutMs <= 0) {
    return bad(`--timeout-ms must be a positive number, got ${opts.timeoutMs}`)
  }

  // READ-ONLY DISCIPLINE, ENFORCED BEFORE A CONNECTION EXISTS.
  //
  // This is the second SQL channel in the pipeline and guard-postgres.ps1 cannot see it - see
  // readOnlyViolations() for why that matters and why this check must not be reachable only under
  // --selftest. Placed here, after argument validation and before any credential is read or client
  // constructed, so a violation cannot reach the server even in principle.
  //
  // FAILS AS RESOLVER_ERROR, not as a crash: the caller is an agent relaying this output into a
  // workflow that classifies on `outcome`, and a thrown stack would be read as "no DDL exists" -
  // which is the absence-vs-fault confusion this file's outcome enum exists to prevent.
  const violations = readOnlyViolations()
  if (violations.length > 0) {
    return bad(
      'this resolver refuses to run: its own SQL is no longer provably read-only, and no other ' +
      'guard inspects this channel. Violations: ' + violations.join('; ')
    )
  }

  let registry
  let registryPath
  try {
    const loaded = loadRegistry()
    registry = loaded.registry
    registryPath = loaded.path
  } catch (e) { return bad(e.message) }

  const wh = resolveWarehouse(registry, {workspace: opts.workspace, warehouse: opts.warehouse})
  if (!wh.ok) return bad(wh.error)

  let servers
  let mcpPath
  try {
    const loaded = loadDsns()
    servers = loaded.servers
    mcpPath = loaded.path
  } catch (e) { return bad(e.message) }

  const serverName = pickServerForWarehouse(servers, wh.warehouse)
  if (!serverName) {
    return bad(
      `no warehouse in ${mcpPath} matches warehouse '${wh.warehouse}'. Servers running ` +
      `server-postgres: ${Object.keys(servers).join(', ') || '(none)'}. Set the env var named by warehouses.<name>.dsnEnv in evidence-config.json`
    )
  }
  if (!servers[serverName].dsn) {
    return bad(
      `warehouse '${serverName}' in ${mcpPath} carries no usable DSN ` +
      `(${servers[serverName].source}). Set the env var named by warehouses.<name>.dsnEnv in evidence-config.json`
    )
  }

  let Client
  try {
    Client = require('pg').Client
  } catch (e) {
    return bad(
      "node package 'pg' is not installed. Run: npm install pg " +
      `(${e.message})`
    )
  }

  // THE WALL-CLOCK BACKSTOP. query_timeout covers a slow query and connectionTimeoutMillis
  // covers a slow handshake; this covers everything else, including a hang between them. It
  // resolves to a RESOLVER_ERROR report - never to one of the other three outcomes.
  const deadlineMs = opts.timeoutMs + 5000
  let timer
  const deadline = new Promise(resolve => {
    timer = setTimeout(() => resolve({
      object: opts.object || null,
      warehouse: wh.warehouse,
      warehouseSource: wh.source,
      outcome: OUTCOME.RESOLVER_ERROR,
      outcomeMeaning: OUTCOME_MEANING[OUTCOME.RESOLVER_ERROR],
      timedOut: true,
      error:
        `the whole resolution exceeded the ${deadlineMs}ms wall-clock deadline. THIS IS A ` +
        `RESOLVER_ERROR AND NOT A BLOCK: nothing was learned about whether the object exists or ` +
        `whether the role may read it, so it must not be reported as a finding about the data.`,
      definition: null,
      kind: null,
      columns: [],
      unsupported: [],
      diagnostics: [{probe: 'wall-clock', status: 'timeout', deadlineMs}]
    }), deadlineMs)
  })

  const work = resolveObject({
    object: opts.object,
    dsn: servers[serverName].dsn,
    warehouse: wh.warehouse,
    warehouseSource: wh.source,
    timeoutMs: opts.timeoutMs,
    Client
  })

  const report = await Promise.race([work, deadline])
  clearTimeout(timer)
  report.credentialSource = `${servers[serverName].source} (server '${serverName}')`
  report.registryPath = registryPath
  emit(report, opts.pretty)
  return EXIT_CODE[report.outcome]
}

module.exports = {
  OUTCOME,
  OUTCOME_MEANING,
  EXIT_CODE,
  QUERIES,
  REDSHIFT_UNSUPPORTED,
  LIVE_FINDINGS,
  redact,
  parseObjectName,
  classifyPgError,
  isMissingCatalogRelation,
  relkindToKind,
  prokindToKind,
  engineFromVersion,
  resolveWarehouse,
  pickServerForWarehouse,
  trimPadded,
  decideOutcome,
  loadRegistry,
  loadDsns,
  resolveObject,
  selftest,
  parseArgv,
  main
}

if (require.main === module) {
  main()
    .then(code => process.exit(code))
    .catch(e => {
      // Nothing should reach here; if it does it is a harness fault, reported as one.
      console.log(JSON.stringify({
        outcome: OUTCOME.RESOLVER_ERROR,
        outcomeMeaning: OUTCOME_MEANING[OUTCOME.RESOLVER_ERROR],
        error: redact(e && e.stack ? e.stack : String(e))
      }))
      process.exit(EXIT_CODE[OUTCOME.RESOLVER_ERROR])
    })
}
