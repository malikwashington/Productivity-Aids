#!/usr/bin/env node
/**
 * validate_metric.js - recompute ONE metric against the live warehouse and write the result to an
 * artifact that no agent can author.
 *
 * ============================================================================================
 * WHY THIS EXISTS: A RELAYED NUMBER IS NOT A MEASURED NUMBER
 * ============================================================================================
 *
 * A metric validator could return
 *
 *     {metric:'avg_fte', query:'SELECT AVG(fte) FROM example_schema.vw_x WHERE ...',
 *      computed:33.0, verdict:'CONFIRMED', findings:[...]}
 *
 * write the same fields to its own artifact, issue NO database call at all, and pass every
 * mechanical check downstream: a shape check can only assert that the SQL LOOKS real, that
 * `computed` is a JSON number BY TYPE, and that the return and the artifact AGREE - and they agree
 * for free, because the same model authored both in the same turn. That reasoning is not this
 * file's; it is stated at length in the header of the `_RcaSqlLedger.ps1` hook, which exists
 * to close the neighbouring half of the same hole (was the statement ever ISSUED).
 *
 * THIS FILE CLOSES THE OTHER HALF: the number itself. It opens its own `pg` client, runs the
 * metric's SQL, and writes what came back. The value in the artifact is one this process read off
 * a result set, so it is an observation rather than a claim.
 *
 * ============================================================================================
 * THE ARTIFACT IS THE EVIDENCE, AND THE ASYMMETRY IS WHAT MAKES IT AUTHENTIC
 * ============================================================================================
 *
 * A workflow script cannot run a program, so a thin agent has to invoke this script and relay its
 * stdout - and a relay is exactly as forgeable as any other model output. So the number must not
 * arrive that way. It arrives in a file:
 *
 *     <dirname of --out>/computed-<sanitised metric>.json
 *
 * `guard-write.ps1` refuses the leaf pattern `computed-*.json` to EVERY agent (verified: the
 * `$agent_type -and $leaf -like 'computed-*.json'` branch, which names THIS script as the intended
 * producer). That branch is keyed on `agent_type` alone and is reached before any path boundary or
 * widening, so nothing loosens it. This process writes the file as a CHILD PROCESS, which is not a
 * tool call, so the refusal does not apply here. That asymmetry is the whole mechanism.
 *
 * WHAT IT DEPENDS ON, STATED PLAINLY SO NOBODY HAS TO INFER IT: the agent being unable to execute
 * arbitrary code - i.e. on `guard-bash.sh`'s shell and interpreter rules, which refuse inline
 * `-c`/`-e`/`-p`/`-m` code to the investigation agents and refuse a script
 * target outside the pipeline's own tree. That set is `$script:RcaDevPipelineAgents`, and the
 * guard fails STRICTER when the list cannot be loaded: every subagent is then treated as one.
 * If those rules regress, an agent can write its own
 * program and run it, a program's file writes are not tool calls either, and THIS ARTIFACT'S
 * GUARANTEE REGRESSES SILENTLY WITH THEM. This file is load-bearing TOGETHER WITH guard-bash, not
 * independently of it.
 *
 * WHY THE ARTIFACT PATH IS DERIVED FROM `--out` AND IS NOT ITS OWN ARGUMENT. An agent that could
 * name the artifact path could name a DIFFERENT one - write the real result to a path nobody
 * reads, and relay whatever it liked. `--out` is the path phase 2 already hands the validator for
 * its own `validation-<metric>.json`; this script takes only the DIRECTORY from it and builds its
 * own leaf. NOTE WHAT THAT MEANS: THIS SCRIPT NEVER WRITES `--out` ITSELF. That file belongs to
 * the agent; this one belongs to the script, they sit side by side in the same run's state
 * directory, and a gate can compare them.
 *
 * The sanitisation of the metric name is `replace(/[^A-Za-z0-9._-]+/g, '_').slice(0, 60)` -
 * byte-for-byte what `rca-phase2-validation.js` uses when it names `validation-<metric>.json`, so
 * the two leaves line up for the same metric. If that expression changes there, it changes here.
 *
 * ============================================================================================
 * THERE IS NO SQL FINGERPRINT IN THIS FILE, DELIBERATELY
 * ============================================================================================
 *
 * `_RcaSqlLedger.ps1` has one, in PowerShell, and its header states why it is shared between its
 * writer (guard-postgres) and its readers (the metric and reviewer gates): two implementations of
 * a normaliser cannot be relied on to agree about when two spellings are the same statement, and
 * this repo has already paid for exactly that drift between two interpreter branches.
 *
 * SO THIS FILE RECORDS THE SQL VERBATIM AND NORMALISES NOTHING. Whoever compares - a gate, a
 * reviewer - does the normalising, with the one implementation. Do not "helpfully" add a
 * JavaScript fingerprint here; a second normaliser is the failure, not the fix.
 *
 * ============================================================================================
 * READ-ONLY DISCIPLINE IS THIS FILE'S OWN RESPONSIBILITY, AND HERE THE SQL IS CALLER-SUPPLIED
 * ============================================================================================
 *
 * `guard-postgres.ps1` is a PreToolUse hook on the four MCP query/explain tools. This script
 * connects directly via node-postgres, so that hook NEVER SEES ITS SQL - there is no tool call to
 * intercept. `fetch_object_ddl.js` is in the same position and holds the line by construction:
 * every statement it can emit is a constant in its `QUERIES`, and `readOnlyViolations()` proves it
 * on every invocation before a connection exists.
 *
 * THIS SCRIPT IS STRICTLY MORE EXPOSED, because `--sql` comes from the caller. So it runs TWO
 * checks, both before connecting, both as RESOLVER_ERROR rather than as a crash and never as a
 * metric result:
 *
 *   internalReadOnlyViolations()  the same rule as fetch_object_ddl.js, over this file's own
 *                                QUERIES constants: leading SELECT, one statement, no write verb.
 *   callerSqlViolations(sql)      the caller's statement: must LEAD with SELECT or WITH, must
 *                                contain NO semicolon (one statement per call), must contain no
 *                                write/DDL verb, must carry no unsubstituted placeholder, and
 *                                `EXPLAIN ANALYZE` is refused BY NAME - it EXECUTES the plan it
 *                                prints, and this script's job is to run the metric query, not a
 *                                plan.
 *
 * These are text checks on SQL this file does not parse, so they are not the only barrier. Anything
 * the scanner and the server could read differently is refused (scanSql), every query goes out in
 * extended mode so the server takes one statement only, and the caller's SQL runs in a READ ONLY
 * transaction (probeReadOnly). A read-only role is still the right credential to give it.
 *
 * A trailing semicolon is refused too, not stripped. "One statement per call" is checked
 * syntactically here rather than by parsing SQL, and the moment this code starts editing the
 * statement it was asked to run, the artifact stops recording what the caller asked for.
 *
 * The emptiness probe (buildNonEmptyProbe) interpolates ONLY parts that passed IDENT_RE or
 * QUOTED_IDENT_RE, and a quoted spelling is re-quoted rather than folded. Every other statement
 * is from QUERIES with $1/$2; buildExplain prepends EXPLAIN without interpolating identifiers.
 *
 * ============================================================================================
 * EXISTENCE COMES FROM pg_catalog, NEVER FROM information_schema
 * ============================================================================================
 *
 * `information_schema` is PRIVILEGE-FILTERED by the SQL standard: for an object the role cannot
 * read it returns ZERO ROWS WITH NO ERROR, which is indistinguishable from absence. Measured on
 * both warehouses - see MEASURED_FACTS below, which cites where each measurement was taken rather
 * than asserting it.
 *
 * That distinction is the reason step 2 of this script exists at all. An empty result set from a
 * READABLE object and an empty result set from an object that is NOT THERE mean opposite things
 * and look identical in a validator's output, so every schema-qualified relation the SQL reads is
 * classified into exactly one of three states before the metric SQL is trusted:
 *
 *     readable       pg_class knows it AND has_table_privilege(oid,'SELECT') is true
 *     exists_denied  pg_class knows it AND the SELECT privilege is absent  -> BLOCKED
 *     absent         pg_class does not know it                             -> NOT_FOUND
 *
 * A relation this scanner cannot tie to a schema (a CTE, a derived table, an unqualified name, a
 * three-part name) is NOT guessed at: it goes into `unverifiedRelations[]` with a reason and the
 * metric SQL still runs. Fewer relations checked, and said so, beats a wrong relation reported
 * absent - which would turn a correct finding into an apparent fabrication.
 *
 * ============================================================================================
 * THE VERDICT IS DERIVED FROM THE DELTA AND IS NEVER ACCEPTED AS INPUT
 * ============================================================================================
 *
 * There is no `--verdict`. The verdict is computed here from the two numbers, and the rules are
 * the ones a downstream `validateValidatorOutput()` enforces,
 * so a result this script produces can never be rejected by it:
 *
 *     no computed value          -> CANNOT_VALIDATE (with method=blocked and a named blocker)
 *     no --reported              -> CANNOT_VALIDATE. CONFIRMED and NOT_REPRODUCED describe a
 *                                   RELATIONSHIP to a value we do not have, so neither is
 *                                   available honestly. The computed number is still reported.
 *     computed == reported       -> NOT_REPRODUCED. Equal values cannot be CONFIRMED.
 *     relative delta > 1%        -> CONFIRMED. That is not agreement on any reading.
 *     0 < relative delta <= 1%   -> NOT_REPRODUCED, with the band stated in the artifact: both
 *                                   readings are defensible there (rounding, a display
 *                                   convention), so the conservative call is taken and said so.
 *
 * THE BOUNDARY CANNOT DISAGREE WITH THE GATE, and that is arithmetic rather than luck: both
 * compute `Math.abs(computed - reported) / Math.abs(reported)` over the same two JSON numbers, so
 * exactly 1% lands on the same side in both. `reported === 0` is the one case where a relative
 * difference is undefined rather than infinite; it is reported as such and judged on the absolute
 * difference, which is what phase 2 does too.
 *
 * ============================================================================================
 * THE TWO WAREHOUSES ARE NOT ALIKE, AND THE BRANCH TAKEN IS RECORDED
 * ============================================================================================
 *
 * `--warehouse` is REQUIRED. There is deliberately no default: guessing queries the wrong server,
 * and the wrong server answers with an empty result or an error, neither of which is a finding
 * about the metric.
 *
 * pg_class, pg_namespace and has_table_privilege exist on both engines, so steps 1-3 are shared.
 * The one place they differ here is MATERIALIZED VIEW STATE, which matters for a metric because a
 * stale MV is a complete explanation of a wrong number:
 *
 *     postgres   relkind 'm' IS the identification. There is no freshness column to read.
 *     redshift   there is no pg_matviews and no relkind 'm'; an MV is a relkind 'v' row, and
 *                stv_mv_info is the only thing that identifies it and carries state/is_stale.
 *                Compared with TRIM() on both columns and never JOINed.
 *
 * `engineBranch` in the output names which branch ran.
 *
 * ============================================================================================
 * CREDENTIALS: THE SAME ONE SOURCE, REUSED RATHER THAN REIMPLEMENTED
 * ============================================================================================
 *
 * The DSN comes from the environment variable that evidence-config.json names for the warehouse
 * (`warehouses.<name>.dsnEnv`); see evidence_config.js.
 *
 * THIS FILE DOES NOT REIMPLEMENT IT. It requires `fetch_object_ddl.js` and calls that file's
 * `loadDsns()` / `pickServerForWarehouse()` / `loadRegistry()` / `resolveWarehouse()`, for the
 * reason its own header gives: DO NOT ADD A SECOND CREDENTIAL PATH. One source, one failure mode
 * to diagnose. The require is lazy and wrapped, so a missing module is a RESOLVER_ERROR with a
 * message rather than a stack trace.
 *
 * A DSN IS NEVER PRINTED. Every string emitted passes through redact().
 *
 * ============================================================================================
 * USAGE
 * ============================================================================================
 *
 *   node validate_metric.js \
 *       --metric avg_fte --warehouse postgres \
 *       --out state/<stamp>/validation-avg_fte.json \
 *       --sql "SELECT AVG(fte) FROM example_schema.vw_x WHERE d >= '2026-07-01'" \
 *       --reported 34.0 --window-start 2026-07-01 --window-end 2026-07-31 --pretty
 *
 *   node validate_metric.js --metric m --warehouse redshift \
 *       --out <dir>/validation-m.json --sql-file <path> --timeout-ms 45000
 *
 *   node validate_metric.js --selftest   # no connection, no credentials
 *   node validate_metric.js --findings   # the measured engine facts, as JSON
 *   node validate_metric.js --help / -h
 *
 * Required: --metric, --out, --warehouse, and exactly one of --sql / --sql-file.
 *
 * Exit codes - distinct, so a caller can tell them apart without parsing anything:
 *   0 COMPUTED         one numeric value was read off the result set
 *   1 RESOLVER_ERROR   THIS HARNESS failed: bad arguments, refused SQL, no DSN, timeout
 *   3 NOT_FOUND        a relation the SQL reads is ABSENT from pg_class
 *   4 BLOCKED          a relation the SQL reads EXISTS but the role may not SELECT it
 *   5 SHAPE_UNEXPECTED the query ran, and its result is not one row of one numeric column
 *   6 EMPTY_RESULT     the query ran and returned no rows (or a single NULL value)
 *
 * A non-zero exit is NEVER a reason to retry: `outcome` says what happened.
 */

'use strict'

const fs = require('fs')
const path = require('path')
const {redact} = require('./evidence_config.js')

const SCHEMA_VERSION = 1
const PRODUCER = 'validate_metric.js'
const PRODUCER_PATH = 'validate_metric.js'
const DEFAULT_TIMEOUT_MS = 30000

// ==============================================================================================
// OUTCOMES - what each value licenses a caller to conclude
// ==============================================================================================
//
// COMPUTED         The metric SQL ran and its result was ONE row with ONE numeric column. That
//                  number is in `computed` and it was read off a result set by this process.
// EMPTY_RESULT     The SQL ran and produced no usable value: zero rows, or one row whose single
//                  column was NULL. THIS IS NOT ZERO. An aggregate over a window that matched
//                  nothing returns NULL, and `objects[]` is what tells an empty window from an
//                  object that is not there.
// SHAPE_UNEXPECTED The SQL ran and its result shape is something else - several rows, several
//                  columns, or a non-numeric column. NO COLUMN IS GUESSED AT: which one was meant
//                  is not something this script can know, and a guessed column returns a number,
//                  which is what would get reported.
// BLOCKED          A relation the SQL reads exists in pg_class and the role may not SELECT it
//                  (or the statement itself was refused with SQLSTATE 42501). A refusal, not an
//                  absence.
// NOT_FOUND        A relation the SQL reads is absent from pg_class. An absence, not a refusal.
// RESOLVER_ERROR   THIS HARNESS failed: bad arguments, SQL this script refuses to run, no DSN,
//                  an unreachable server, a timeout, or an unclassified error. NEVER a finding
//                  about the data - a timeout says nothing about the metric.
const OUTCOME = {
  COMPUTED: 'COMPUTED',
  EMPTY_RESULT: 'EMPTY_RESULT',
  SHAPE_UNEXPECTED: 'SHAPE_UNEXPECTED',
  BLOCKED: 'BLOCKED',
  NOT_FOUND: 'NOT_FOUND',
  RESOLVER_ERROR: 'RESOLVER_ERROR'
}

const OUTCOME_MEANING = {
  [OUTCOME.COMPUTED]:
    'one numeric value was read off the result set. `computed` is that number, `query` is the ' +
    'statement that produced it verbatim, and `verdict` is DERIVED from it and `reported` - not ' +
    'supplied.',
  [OUTCOME.EMPTY_RESULT]:
    'the query ran and yielded no usable value - zero rows, or one row whose single column was ' +
    'NULL. THIS IS NOT A COMPUTED ZERO: an aggregate over a window that matched no rows returns ' +
    'NULL. Read objects[] to tell an empty window from an absent object, and nonEmptyProbe for ' +
    'whether the base relations hold any rows at all.',
  [OUTCOME.SHAPE_UNEXPECTED]:
    'the query ran and its result is not one row of one numeric column. No column was guessed ' +
    'at - `resultShape` says what came back instead. Narrow the SQL to a single scalar and rerun.',
  [OUTCOME.BLOCKED]:
    'THE ROLE MAY NOT READ SOMETHING THE SQL NAMES. A relation exists in pg_class with no SELECT ' +
    'privilege, or the statement was refused with SQLSTATE 42501. This is a REFUSAL and is not ' +
    'the same as the object being absent - objects[] carries exists_denied for each one, and the ' +
    'GRANT needed is in blockers[].',
  [OUTCOME.NOT_FOUND]:
    'a relation the SQL reads is ABSENT from pg_class. An ABSENCE, not a refusal. Read from ' +
    'pg_catalog rather than information_schema precisely so these two cannot be conflated.',
  [OUTCOME.RESOLVER_ERROR]:
    'THIS HARNESS FAILED - bad arguments, SQL this script refuses to run, no DSN, an unreachable ' +
    'server, a timeout, or an unclassified error. A timeout is ALWAYS this and never one of the ' +
    'others: it says nothing about the metric, so writing it up as a finding would be wrong.'
}

const EXIT_CODE = {
  [OUTCOME.COMPUTED]: 0,
  [OUTCOME.RESOLVER_ERROR]: 1,
  [OUTCOME.NOT_FOUND]: 3,
  [OUTCOME.BLOCKED]: 4,
  [OUTCOME.SHAPE_UNEXPECTED]: 5,
  [OUTCOME.EMPTY_RESULT]: 6
}

// The three states every schema-qualified relation is classified into. Named as a constant because
// the artifact's readers key on these strings, and a fourth state invented at a call site would be
// a silent contract change.
const OBJECT_STATE = {
  READABLE: 'readable',
  EXISTS_DENIED: 'exists_denied',
  ABSENT: 'absent'
}

// ==============================================================================================
// MEASURED FACTS - recorded as DATA, each one CITING WHERE IT WAS MEASURED
// ==============================================================================================
//
// This script has measured nothing itself. Every entry below therefore names the file that did,
// so a reader can go and check rather than trusting this paragraph. `--findings` prints it.
const MEASURED_FACTS = [
  {
    id: 'information-schema-is-privilege-filtered',
    engine: 'both',
    measuredOn: '2026-08-14',
    source: 'fetch_object_ddl.js LIVE_FINDINGS[information-schema-is-privilege-filtered]',
    fact:
      'information_schema.columns returned 0 rows, WITH NO ERROR, for a denied object that ' +
      'pg_attribute reported in full (30 columns on Postgres, 34 on Redshift).',
    consequence:
      'existence and privilege are read from pg_catalog.pg_class + pg_namespace + ' +
      'has_table_privilege here. A resolver reading information_schema would report an absence ' +
      'for an object that exists and is merely denied - and a validator would then report the ' +
      'empty result as a finding about the data.'
  },
  {
    id: 'redshift-lacks-pg_matviews-and-pg_get_functiondef',
    engine: 'redshift',
    measuredOn: '2026-08-17',
    source: 'tests/test_object_ddl.mjs (probes both capabilities live against each warehouse)',
    fact:
      'Redshift has no pg_matviews and no pg_get_functiondef, and DOES have stv_mv_info. ' +
      'Postgres has all three.',
    consequence:
      'the materialized-view branch is keyed on --warehouse: relkind \'m\' on Postgres, ' +
      'stv_mv_info on Redshift. `engineBranch` records which one ran, so an empty MV section is ' +
      'never mistaken for "this is not a materialized view".'
  },
  {
    id: 'stv-mv-info-is-space-padded',
    engine: 'redshift',
    measuredOn: '2026-08-14',
    source: 'fetch_object_ddl.js LIVE_FINDINGS[stv-mv-info-is-space-padded]',
    fact:
      'stv_mv_info.schema and .name are fixed-width CHAR, so an untrimmed equality matches ' +
      'NOTHING and returns zero rows without an error. It is also leader-node only and must not ' +
      'be JOINed.',
    consequence:
      'QUERIES.matviewRedshift compares TRIM(schema) and TRIM(name) and contains no JOIN. ' +
      'Asserted in --selftest, because the failure mode is a silent zero.'
  },
  {
    id: 'pg_matviews-has-no-last_refresh',
    engine: 'both',
    measuredOn: '2026-08-17',
    source: 'the RCA validation workflow (the note above renderDiagnostics)',
    fact:
      'pg_matviews has no last_refresh column on either engine, and stv_mv_info is not joinable ' +
      'to it.',
    consequence:
      'no freshness TIMESTAMP is queried anywhere here. On Postgres the MV section reports ' +
      'identification only and says so; on Redshift it reports stv_mv_info.state and is_stale, ' +
      'which is the freshness signal that does exist.'
  }
]

// ==============================================================================================
// PURE HELPERS - the functions --selftest exercises most heavily. No connection.
// ==============================================================================================

const IDENT_RE = /^[A-Za-z_][A-Za-z0-9_$]{0,62}$/
// A quoted identifier may hold anything except a quote - that is what the quoting is for - so it
// gets its own, looser test. What both forms have in common is the thing that matters: no double
// quote can appear inside, so re-quoting cannot terminate the identifier early.
const QUOTED_IDENT_RE = /^[^"]{1,63}$/

/**
 * The artifact leaf, from the metric name.
 *
 * BYTE-FOR-BYTE the expression rca-phase2-validation.js uses for validation-<metric>.json
 * (`metric.name.replace(/[^A-Za-z0-9._-]+/g, '_').slice(0, 60)`), so the script's artifact and the
 * agent's artifact carry the SAME sanitised stem for the same metric and a gate can pair them.
 * If that expression changes there, it changes here, and --selftest asserts the pairing.
 */
function sanitiseMetricName (metric) {
  return String(metric === null || metric === undefined ? '' : metric)
    .replace(/[^A-Za-z0-9._-]+/g, '_')
    .slice(0, 60)
}

/**
 * The artifact path, DERIVED from --out and never accepted as an argument.
 *
 * Only the DIRECTORY of --out is used. An agent that could name this path could point the evidence
 * at a file nobody reads and then relay whatever it liked, which is the exact substitution the
 * artifact exists to prevent.
 */
function artifactPathFor (outPath, metric) {
  const stem = sanitiseMetricName(metric)
  if (stem === '' || /^_+$/.test(stem)) {
    return {
      ok: false,
      error:
        `--metric '${metric}' sanitises to '${stem}', which cannot name an artifact. The leaf is ` +
        `computed-<metric>.json and a metric whose name is entirely punctuation would collide ` +
        `with every other such metric in the same state directory.`
    }
  }
  const dir = path.dirname(path.resolve(outPath))
  return {ok: true, dir, leaf: `computed-${stem}.json`, path: path.join(dir, `computed-${stem}.json`), stem}
}

/**
 * The path with symlinks resolved, for a path that may not exist yet: the deepest existing
 * ancestor goes through realpath and the rest is appended.
 */
function realResolve (p) {
  let head = path.resolve(p)
  const rest = []
  for (;;) {
    try {
      return path.join(fs.realpathSync(head), ...rest)
    } catch (e) {
      const up = path.dirname(head)
      if (up === head) return path.resolve(p)
      rest.unshift(path.basename(head))
      head = up
    }
  }
}

/**
 * Case-insensitive on win32, because that is what the filesystem is. Symlinks are resolved on
 * both sides, so a link inside the repo that points outside it does not count as inside.
 */
function isInside (parent, child) {
  const p = realResolve(parent)
  const c = realResolve(child)
  const norm = (s) => (process.platform === 'win32' ? s.toLowerCase() : s)
  return norm(c) === norm(p) || norm(c).startsWith(norm(p) + path.sep)
}

/**
 * SQLSTATE -> outcome.
 *
 * Same shape and the same load-bearing row as fetch_object_ddl.js's classifyPgError, mapped into
 * THIS file's enum: 42501 becomes BLOCKED rather than PERMISSION_DENIED, and there is no FOUND.
 *
 * THE TIMEOUT ROW IS THE ONE THAT MATTERS. 57014 (query_canceled) and every client-side
 * timeout/socket failure are RESOLVER_ERROR: they are statements about this harness, not about the
 * metric. Anything unrecognised is RESOLVER_ERROR too - an unclassified error must never be
 * reported as an absence, a refusal, or a value.
 */
function classifyPgError (err) {
  const code = err && err.code ? String(err.code) : ''
  const msg = err && err.message ? String(err.message) : ''

  if (
    /timeout/i.test(msg) ||
    code === 'ETIMEDOUT' || code === 'ECONNRESET' || code === 'ECONNREFUSED' ||
    code === 'ENOTFOUND' || code === 'EAI_AGAIN' || code === 'EHOSTUNREACH' ||
    code === 'CERT_HAS_EXPIRED' || code === 'DEPTH_ZERO_SELF_SIGNED_CERT'
  ) {
    return OUTCOME.RESOLVER_ERROR
  }

  switch (code) {
    case '57014':                                        // query_canceled - a timeout
    case '57P01': case '53300': case '53200':
    case '08000': case '08003': case '08006': case '08001': case '08004':
    case '28000': case '28P01':                          // auth - our credential fault
      return OUTCOME.RESOLVER_ERROR
    case '42501':                                        // insufficient_privilege
      return OUTCOME.BLOCKED
    case '42P01': case '42883': case '42704': case '3F000':
      return OUTCOME.NOT_FOUND
    default:
      return OUTCOME.RESOLVER_ERROR
  }
}

/** A probe's own catalog relation missing (no stv_mv_info off Redshift) is an ENGINE gap. */
function isMissingCatalogRelation (err) {
  const code = err && err.code ? String(err.code) : ''
  const msg = err && err.message ? String(err.message) : ''
  return code === '42P01' || code === '42883' ||
    /relation ".*" does not exist/i.test(msg) ||
    /function .* does not exist/i.test(msg)
}

/**
 * The engine, from what the SERVER says rather than from what --warehouse claims. Redshift reports
 * '... Redshift 1.0.x' in version(). A disagreement is REPORTED, not enforced.
 */
function engineFromVersion (versionString) {
  if (typeof versionString !== 'string' || versionString.trim() === '') return null
  return /redshift/i.test(versionString) ? 'redshift' : 'postgres'
}

function relkindToKind (relkind) {
  switch (relkind) {
    case 'r': case 'p': return 'table'
    case 'v': return 'view'
    case 'm': return 'matview'
    case 'f': return 'foreign_table'
    case 'S': return 'sequence'
    default: return null
  }
}

/** Redshift CHAR columns arrive space-padded. TRIM() in SQL, and belt-and-braces here. */
function trimPadded (v) {
  return typeof v === 'string' ? v.replace(/\s+$/, '') : v
}

/**
 * Comments out, string literals emptied, QUOTED IDENTIFIERS PRESERVED, plus every construct this
 * scanner and the server could read differently.
 *
 * WHY EACH: a comment is where a write verb hides from a leading-keyword check, and a string
 * literal is where a semicolon hides from a one-statement check. A double-quoted identifier is
 * NEITHER - it is the object being read, and the relation scanner needs it, so it survives intact.
 *
 * NOT A SQL PARSER, so `ambiguous` matters as much as `text`. Once the two disagree on where a
 * string or comment ends, `text` says nothing about what runs: a quote inside $$...$$, inside a
 * nested comment, or after a backslash can hide a second statement. callerSqlViolations refuses
 * all of them.
 */
function scanSql (sql) {
  const s = String(sql === null || sql === undefined ? '' : sql)
  const ambiguous = new Set()
  let out = ''
  let i = 0
  while (i < s.length) {
    const ch = s[i]
    const nxt = s[i + 1]
    if (ch === '-' && nxt === '-') {
      // Postgres ends the comment at a carriage return too
      while (i < s.length && s[i] !== '\n' && s[i] !== '\r') i++
      out += ' '
      continue
    }
    if (ch === '/' && nxt === '*') {
      i += 2
      while (i < s.length && !(s[i] === '*' && s[i + 1] === '/')) {
        if (s[i] === '/' && s[i + 1] === '*') ambiguous.add('a comment inside a comment')
        i++
      }
      if (i >= s.length) ambiguous.add('a comment that is never closed')
      i += 2
      out += ' '
      continue
    }
    if (ch === "'") {
      i++
      let closed = false
      let slashes = 0
      while (i < s.length) {
        if (s[i] === "'") {
          // Redshift and E'' strings read \' as a quote character; a standard Postgres string ends there
          if (slashes % 2 === 1) ambiguous.add("a backslash before a quote in a string (use chr(92) for a backslash)")
          slashes = 0
          if (s[i + 1] === "'") { i += 2; continue }
          i++
          closed = true
          break
        }
        slashes = s[i] === '\\' ? slashes + 1 : 0
        i++
      }
      if (!closed) ambiguous.add('a string that is never closed')
      out += "''"
      continue
    }
    if (ch === '"') {
      if (/(?:^|[^\w$])U&$/i.test(out)) ambiguous.add('a U&"..." identifier, which can spell any name in escapes')
      out += ch
      i++
      while (i < s.length && s[i] !== '"') { out += s[i]; i++ }
      if (i < s.length) { out += '"'; i++ } else ambiguous.add('a quoted identifier that is never closed')
      continue
    }
    if (ch === '$' && /^\$(?:[^\s$'"\d][^\s$'"]*)?\$/.test(s.slice(i, i + 130))) ambiguous.add('a dollar-quoted string')
    out += ch
    i++
  }
  return {text: out, ambiguous: [...ambiguous]}
}

function stripSqlNoise (sql) {
  return scanSql(sql).text
}

// Every verb that could change state, plus the three that read but must not be issued here. SET is
// on the list for the same reason fetch_object_ddl.js keeps it there: a session-scoped write is
// still a write, and no statement_timeout is set from this file.
const WRITE_VERBS =
  /\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|GRANT|REVOKE|TRUNCATE|COPY|UNLOAD|MERGE|UPSERT|REFRESH|VACUUM|ANALYZE|REINDEX|CLUSTER|LOCK|CALL|DO|SET|RESET|DISCARD|BEGIN|COMMIT|ROLLBACK|PREPARE|EXECUTE|DEALLOCATE|LISTEN|NOTIFY|INTO|FOR\s+(?:NO\s+KEY\s+)?UPDATE|FOR\s+(?:KEY\s+)?SHARE)\b|(?:nextval|setval|pg_read_file|pg_read_binary_file|pg_ls_dir|pg_stat_file|lo_export|lo_import|pg_cancel_backend|pg_terminate_backend|pg_reload_conf|pg_rotate_logfile|pg_switch_wal|pg_notify|set_config|pg_(?:try_)?advisory_[a-z_]+|lo_[a-z_]+|lowrite|pg_sleep[a-z_]*|dblink[a-z_]*|ts_stat|ts_rewrite|query_to_xml[a-z_]*|crosstab[a-z0-9_]*|connectby|xpath_table)"?\s*\(/i

/**
 * Every way the CALLER'S statement could stop being a single read-only metric query, as a list.
 * Empty means clean.
 *
 * THIS IS THE CHECK fetch_object_ddl.js DOES NOT NEED. Its SQL is a set of constants; ours arrives
 * on the command line. Same placement though, and for the same reason: main() runs this BEFORE a
 * credential is read or a client constructed, so a violation cannot reach the server even in
 * principle, and it reports as RESOLVER_ERROR rather than throwing - the caller is an agent
 * relaying this output into a workflow that classifies on `outcome`, and a stack trace would be
 * read as a finding about the metric.
 *
 * ONE RULE, ASKED TWICE: --selftest calls this same function rather than carrying its own copy of
 * the rules. Two spellings of one assertion is the drift this repo has already paid for.
 */
function callerSqlViolations (sql) {
  const out = []
  if (typeof sql !== 'string' || sql.trim() === '') {
    out.push('the SQL is empty - supply the metric statement with --sql or --sql-file')
    return out
  }

  const {text: stripped, ambiguous} = scanSql(sql)
  for (const what of ambiguous) {
    out.push(
      `the statement contains ${what}. This check cannot be sure the server reads it the same way, ` +
      'so a second statement could be hidden behind it. Rewrite the statement without it.'
    )
  }
  const bare = stripped.trim()
  if (bare === '') {
    out.push('the SQL contains nothing but comments and whitespace')
    return out
  }

  // THE FIRST WORD, not the first token. `(SELECT 1)` is a legitimate statement, and splitting on
  // whitespace-or-paren yields an EMPTY first element for it - which reads as "leads with nothing"
  // and refuses a valid metric query. --selftest covers it ('a parenthesised SELECT is clean').
  // ANCHORED at the start, allowing only whitespace and opening parens before the word: an
  // unanchored search would find SELECT anywhere and pass `1; SELECT 1` on the strength of a word
  // that is not the leading one.
  const leadMatch = /^[\s(]*([A-Za-z_]\w*)/.exec(bare)
  const lead = leadMatch ? leadMatch[1].toUpperCase() : ''
  if (lead !== 'SELECT' && lead !== 'WITH') {
    out.push(
      `the statement leads with ${lead}, not SELECT or WITH. This script runs a metric query and ` +
      `nothing else; a leading EXPLAIN, SHOW or anything further is refused here rather than at ` +
      `the server, because guard-postgres.ps1 cannot see this channel.`
    )
  }

  // ONE STATEMENT PER CALL. A semicolon is how a second statement gets in, and the multi-statement
  // rule is the one guard-postgres records as having been the last line of defence when its
  // leading-keyword check only ever saw statement one. A TRAILING semicolon is refused as well,
  // not stripped: the artifact records the statement as given, so this code does not edit it.
  if (/;/.test(stripped)) {
    out.push(
      'the statement contains a semicolon. One statement per call, and a trailing semicolon is ' +
      'refused rather than stripped - this script records the SQL verbatim and does not edit what ' +
      'it was asked to run. Remove it and resubmit.'
    )
  }

  const hit = WRITE_VERBS.exec(stripped)
  if (hit) {
    const verb = (hit[1] || hit[2] || hit[0]).toUpperCase()
    out.push(
      `a write/DDL/session verb appears in the statement: ${verb}. This channel is ` +
      `unguarded by construction (guard-postgres.ps1 matches MCP tool names and nothing here is a ` +
      `tool call), so it is refused here.`
    )
  }

  // EXPLAIN ANALYZE, BY NAME. It is caught by ANALYZE above too, but the reason deserves its own
  // message: EXPLAIN ANALYZE EXECUTES the statement it plans. This script's job is to run the
  // metric query and record the number, not to run a plan - and a plan run under a different
  // spelling is a second execution nothing accounted for.
  if (/\bEXPLAIN\b[\s\S]*\bANALYZE\b/i.test(stripped)) {
    out.push(
      'EXPLAIN ANALYZE is refused outright: it EXECUTES the statement it plans. If a plan is ' +
      'wanted, this script issues a plain EXPLAIN itself when the result looks anomalous - the ' +
      'plan is in explain.plan.'
    )
  }

  // AN UNSUBSTITUTED PLACEHOLDER IS A CALLER BUG WORTH NAMING. No parameters are bound to the
  // metric SQL, so a :start or a $1 reaches the server and errors there with a message about
  // syntax rather than about the substitution that never happened. `::cast` is not a placeholder
  // and the lookbehind is what keeps it from being read as one.
  const named = /(?<!:):[A-Za-z_]\w*/.exec(stripped)
  if (named) {
    out.push(
      `the statement carries an unsubstituted placeholder '${named[0]}'. No parameters are bound ` +
      `to the metric SQL - substitute the window and the columns before calling, and pass the ` +
      `window separately with --window-start/--window-end so the artifact records it.`
    )
  }
  const numbered = /\$\d/.exec(stripped)
  if (numbered) {
    out.push(
      `the statement carries a bind placeholder '${numbered[0]}' and this script binds no ` +
      `parameters to it. Substitute the value before calling.`
    )
  }
  const angle = /<[A-Za-z_][A-Za-z0-9_]*>/.exec(stripped)
  if (angle) {
    out.push(
      `the statement carries a template placeholder '${angle[0]}' - a template was passed through ` +
      `without substitution. The four diagnostic templates in the postgres-validation skill are ` +
      `parameterised exactly this way.`
    )
  }

  return out
}

// ==============================================================================================
// THE QUERIES - every one a single SELECT against a catalog relation only
// ==============================================================================================
//
// Constants rather than assembled strings, so the complete set of SQL this file emits ON ITS OWN
// BEHALF is readable in one place. $1/$2 are ALWAYS the validated schema and relation name. The
// caller's metric statement is NOT here - it has its own, stricter check.
const QUERIES = {
  // Which engine is this, really. Answers the --warehouse claim rather than trusting it.
  server: 'SELECT current_database() AS db, current_user AS usr, version() AS ver',

  // THE EXISTENCE AND PRIVILEGE PROBE, and the reason this file reads pg_catalog at all.
  // pg_class + pg_namespace are world-readable, so this SEES an object the role cannot read -
  // which information_schema would hide behind zero rows and no error. has_table_privilege is the
  // separate question, asked in the same row so the two cannot drift apart.
  relation:
    'SELECT c.oid AS oid, c.relkind AS relkind, ' +
    "has_table_privilege(c.oid, 'SELECT') AS can_select " +
    'FROM pg_catalog.pg_class c ' +
    'JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace ' +
    'WHERE n.nspname = $1 AND c.relname = $2',

  // Does the schema exist at all? Separates "no such schema" from "no such object in it", which is
  // the difference between a typo in the name and a missing GRANT on a schema that is really there.
  schemaExists: 'SELECT nspname FROM pg_catalog.pg_namespace WHERE nspname = $1',

  // REDSHIFT MATERIALIZED VIEW STATE. TRIM() ON BOTH COLUMNS, ALWAYS - they are fixed-width CHAR
  // and an untrimmed comparison matches NOTHING with no error. NO JOIN - stv_mv_info is
  // leader-node-only. Both properties are asserted in --selftest because the failure is silent.
  matviewRedshift:
    'SELECT TRIM(schema) AS mv_schema, TRIM(name) AS mv_name, state, is_stale ' +
    'FROM stv_mv_info WHERE TRIM(schema) = $1 AND TRIM(name) = $2'
}

/**
 * Every way THIS FILE'S OWN SQL could stop being read-only. Empty means clean.
 *
 * The same function, the same placement and the same reasoning as fetch_object_ddl.js's
 * readOnlyViolations(): it runs on EVERY invocation, before any connection is opened, because a
 * check that runs only under --selftest is a check that never executes on the path that matters.
 * It costs one pass over four constant strings.
 */
function internalReadOnlyViolations () {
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
    if (/;/.test(sql)) out.push(`QUERIES.${name} contains a semicolon - one statement per call`)
  }
  const joined = entries.map(([, s]) => String(s)).join(' \n ')
  const hit = WRITE_VERBS.exec(joined)
  if (hit) {
    const verb = (hit[1] || hit[2] || hit[0]).toUpperCase()
    out.push(`a write/DDL verb appears in this file's own SQL: ${verb}`)
  }
  if (/information_schema/i.test(joined)) {
    out.push(
      'information_schema appears in this file\'s own SQL. It is privilege-filtered by the SQL ' +
      'standard and returns zero rows with no error for a denied object, which is exactly the ' +
      'conflation this script exists to prevent. Read pg_catalog.'
    )
  }
  return out
}

// ==============================================================================================
// RELATION EXTRACTION - a scanner, not a parser, and its failure mode is deliberate
// ==============================================================================================
//
// WHAT IS EXTRACTED: the table references that follow FROM and JOIN, including a comma-separated
// FROM list and an aliased or double-quoted spelling.
//
// WHAT IS NOT, AND WHY THAT IS THE SAFE DIRECTION. Only SCHEMA-QUALIFIED references are checked
// against the catalog. A CTE name, a derived table, an unqualified relation and a three-part
// name all land in `unverifiedRelations[]` with a reason, and the metric SQL still runs.
//
// The alternative - scanning for any dotted pair anywhere - would pick up `count(x.fte)`, where
// `x` is an ALIAS, and report a schema named `x` as ABSENT. That turns a correct validation into
// an apparent fabrication, which is the most expensive way this could be wrong. So the scanner is
// narrow on purpose, and what it could not check is SURFACED rather than assumed clean.

const ALIAS_STOP_WORDS = new Set([
  'WHERE', 'GROUP', 'ORDER', 'HAVING', 'LIMIT', 'OFFSET', 'FETCH', 'ON', 'USING', 'JOIN', 'INNER',
  'LEFT', 'RIGHT', 'FULL', 'OUTER', 'CROSS', 'NATURAL', 'UNION', 'EXCEPT', 'INTERSECT', 'WINDOW',
  'QUALIFY', 'FOR', 'AS', 'LATERAL', 'TABLESAMPLE', 'WITH', 'SELECT'
])

function skipWs (s, i) {
  while (i < s.length && /\s/.test(s[i])) i++
  return i
}

/** One table reference at or after `i`, or null when there is not one (a derived table, EOF). */
function readTableRef (s, start) {
  let i = skipWs(s, start)
  if (i >= s.length) return null
  if (s[i] === '(') return null                 // a derived table / subquery - nothing to name
  const parts = []
  for (;;) {
    i = skipWs(s, i)
    if (s[i] === '"') {
      let j = i + 1
      let v = ''
      while (j < s.length && s[j] !== '"') { v += s[j]; j++ }
      if (j >= s.length) return null            // unterminated quote - refuse to guess
      parts.push({value: v, quoted: true})
      i = j + 1
    } else {
      const m = /^[A-Za-z_][A-Za-z0-9_$]*/.exec(s.slice(i))
      if (!m) return parts.length ? {parts, next: i} : null
      parts.push({value: m[0], quoted: false})
      i += m[0].length
    }
    const k = skipWs(s, i)
    if (s[k] === '.') { i = k + 1; continue }
    break
  }
  return {parts, next: i}
}

/** Step over an alias (`x`, `AS x`) so a comma-separated FROM list can be followed. */
function skipAlias (s, start) {
  let i = skipWs(s, start)
  const m = /^[A-Za-z_][A-Za-z0-9_$]*/.exec(s.slice(i))
  if (!m) return i
  if (m[0].toUpperCase() === 'AS') {
    let j = skipWs(s, i + 2)
    const n = /^(?:"[^"]*"|[A-Za-z_][A-Za-z0-9_$]*)/.exec(s.slice(j))
    return n ? j + n[0].length : j
  }
  if (ALIAS_STOP_WORDS.has(m[0].toUpperCase())) return i
  return i + m[0].length
}

/** Render a parsed reference back to the spelling that will be interpolated. */
function renderRelation (parts) {
  return parts.map(p => (p.quoted ? `"${p.value}"` : p.value)).join('.')
}

/**
 * Whether the FROM at `at` starts a FROM clause. SQL also writes FROM inside expressions:
 * `EXTRACT(YEAR FROM t.d)`, `SUBSTRING(s FROM 2)`, `TRIM(LEADING '0' FROM c)` and
 * `a IS [NOT] DISTINCT FROM b.col`. Reading `t.d` there as schema `t`, relation `d` would
 * report it ABSENT and stop a valid metric. A FROM clause always follows a SELECT at the same
 * parenthesis depth; the expression forms never do, except IS DISTINCT FROM, checked by name.
 * `s` is the text after stripSqlNoise, so strings and comments are already gone.
 */
function isTableFrom (s, at) {
  if (/\bIS\s+(?:NOT\s+)?DISTINCT\s*$/i.test(s.slice(0, at))) return false
  let depth = 0
  for (let i = at - 1; i >= 0; i--) {
    const ch = s[i]
    if (ch === '"') {                           // a quoted identifier may hold a paren or a keyword
      i = s.lastIndexOf('"', i - 1)
      if (i < 0) return true
      continue
    }
    if (ch === ')') depth++
    else if (ch === '(') {
      if (depth === 0) return false             // the enclosing paren, and no SELECT inside it
      depth--
    } else if (depth === 0 && /^SELECT$/i.test(s.slice(Math.max(0, i - 5), i + 1)) &&
      !/[\w$]/.test(s[i - 6] || '') && !/[\w$]/.test(s[i + 1] || '')) {
      return true
    }
  }
  return false
}

/**
 * Every table reference the statement names, split into the checkable and the not.
 *
 * Returns {relations: [{schema, name, parts, text}], unverified: [{text, reason}]}.
 */
function extractRelations (sql) {
  const s = stripSqlNoise(sql)
  const relations = []
  const unverified = []
  const seen = new Set()
  const push = (parts) => {
    const text = renderRelation(parts)
    if (seen.has(text)) return
    seen.add(text)
    if (parts.length === 1) {
      unverified.push({
        text,
        reason:
          'UNQUALIFIED. It is a CTE, a temporary relation, or a name resolved through search_path ' +
          '- and search_path differs per role, so checking it would answer about a possibly ' +
          'different object than the statement reads.'
      })
      return
    }
    if (parts.length > 2) {
      unverified.push({
        text,
        reason:
          'a database-qualified name of ' + parts.length + ' parts. pg_class holds one database, ' +
          'so this connection cannot answer for it.'
      })
      return
    }
    const [schema, name] = parts
    for (const [label, p] of [['schema', schema], ['relation', name]]) {
      const ok = p.quoted ? QUOTED_IDENT_RE.test(p.value) : IDENT_RE.test(p.value)
      if (!ok) {
        unverified.push({
          text,
          reason: `the ${label} '${p.value}' is not a usable SQL identifier, so it is not probed.`
        })
        return
      }
    }
    relations.push({
      schema: schema.value,
      name: name.value,
      parts,
      text,
      // Kept so the emptiness probe can reproduce the caller's own spelling. Postgres folds an
      // unquoted identifier to lower case and preserves a quoted one, so re-quoting a name the
      // caller wrote bare would address a DIFFERENT object.
      schemaQuoted: schema.quoted,
      nameQuoted: name.quoted
    })
  }

  const kw = /\b(FROM|JOIN)\b/gi
  let m
  while ((m = kw.exec(s)) !== null) {
    const isFrom = m[1].toUpperCase() === 'FROM'
    if (isFrom && !isTableFrom(s, m.index)) continue
    let i = kw.lastIndex
    for (;;) {
      const ref = readTableRef(s, i)
      if (!ref) break
      push(ref.parts)
      i = ref.next
      if (!isFrom) break                        // JOIN takes exactly one reference
      i = skipAlias(s, i)
      i = skipWs(s, i)
      if (s[i] === ',') { i++; continue }        // a comma-separated FROM list
      break
    }
  }
  return {relations, unverified}
}

/**
 * `SELECT 1 FROM <rel> LIMIT 1` - the window sanity check, in the only portable form there is.
 *
 * WHY NOT count(*). This script is not told which column carries the date (TRIAGE_SCHEMA has no
 * dateColumn field - rca-phase2-validation.js says so at length), so it cannot count rows IN the
 * window. What it CAN establish is whether the relation holds any rows at all, and that is the
 * distinction that matters: a metric of zero over a NON-EMPTY relation means the predicate
 * excluded everything, while a metric of zero over an EMPTY one is meaningless rather than zero.
 * `count(*)` would also be an unbounded scan - the class guard-postgres rule 5 exists for.
 *
 * BUILT BY INTERPOLATION, WHICH IS WHY EVERY PART IS RE-VALIDATED HERE rather than trusted from
 * the caller: an identifier reaching this point has already passed extractRelations, and asking
 * again costs one regex. A quoted part is re-quoted and an unquoted one is left bare, because
 * folding a name the caller wrote bare would address a different object.
 */
function buildNonEmptyProbe (rel) {
  if (!rel || typeof rel !== 'object') return {ok: false, error: 'no relation supplied'}
  const parts = [
    {value: rel.schema, quoted: rel.schemaQuoted === true, label: 'schema'},
    {value: rel.name, quoted: rel.nameQuoted === true, label: 'relation'}
  ]
  for (const p of parts) {
    const ok = p.quoted ? QUOTED_IDENT_RE.test(p.value) : IDENT_RE.test(p.value)
    if (!ok) {
      return {ok: false, error: `the ${p.label} '${p.value}' is not a usable SQL identifier`}
    }
  }
  const rendered = parts.map(p => (p.quoted ? `"${p.value}"` : p.value)).join('.')
  return {ok: true, sql: `SELECT 1 AS present FROM ${rendered} LIMIT 1`}
}

/**
 * A plain EXPLAIN of the caller's own statement, issued only on an anomaly: a plan that scans an
 * unexpected partition or joins the wrong way is itself a finding about a wrong number.
 *
 * PLAIN, NEVER ANALYZE. EXPLAIN reports the plan the planner chose; EXPLAIN ANALYZE runs the
 * statement to get real timings, which would be a SECOND execution nothing accounted for, and it
 * is refused by callerSqlViolations before this is ever reached. This refuses again anyway, at the
 * point where someone would otherwise add the word for better numbers.
 */
function buildExplain (sql) {
  const stripped = stripSqlNoise(sql)
  if (/\bANALYZE\b/i.test(stripped)) {
    return {ok: false, error: 'refusing to EXPLAIN a statement containing ANALYZE'}
  }
  if (/;/.test(stripped)) {
    return {ok: false, error: 'refusing to EXPLAIN a statement containing a semicolon'}
  }
  return {ok: true, sql: 'EXPLAIN ' + sql}
}

/**
 * A value as a finite number, or null.
 *
 * NOT Number(). node-postgres returns numeric and bigint as STRINGS to avoid precision loss, so a
 * legitimately computed 33.0 can arrive as '33.0' and must be accepted. But Number('') is 0 and
 * Number(null) is 0, either of which would silently turn an absent value into a computed zero -
 * and a computed zero compares equal to a reported zero, which is the one comparison that must
 * never be fabricated. So the WHOLE string has to be numeric, or the answer is null.
 */
function coerceNumeric (v) {
  if (typeof v === 'number') return Number.isFinite(v) ? v : null
  if (typeof v === 'bigint') return Number(v)
  if (typeof v === 'string' && /^\s*-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?\s*$/.test(v)) {
    const n = Number(v)
    return Number.isFinite(n) ? n : null
  }
  return null
}

/**
 * The verdict, DERIVED. There is no --verdict, on purpose: a verdict accepted as input is a
 * conclusion nothing checked, and this whole script exists because a relayed conclusion is
 * forgeable.
 *
 * THE RULES ARE validateValidatorOutput()'s, so a result from here cannot be rejected by it. See
 * the header block "THE VERDICT IS DERIVED" for the table and for why the 1% boundary cannot
 * disagree between the two implementations.
 */
function deriveVerdict (computedRaw, reportedRaw) {
  const computed = coerceNumeric(computedRaw)
  const reported = coerceNumeric(reportedRaw)

  if (computed === null) {
    return {
      verdict: 'CANNOT_VALIDATE',
      delta: null,
      basis:
        'no value was computed, so there is nothing to compare. CANNOT_VALIDATE is the only ' +
        'honest verdict here and it is the only one that needs no reported value.'
    }
  }
  if (reported === null) {
    return {
      verdict: 'CANNOT_VALIDATE',
      delta: null,
      basis:
        'a value WAS computed (' + computed + ') but no reported value was supplied. CONFIRMED and ' +
        'NOT_REPRODUCED each state a RELATIONSHIP to the value the ticket claimed, so neither is ' +
        'available without it. The computed number stands on its own; pass --reported to get a ' +
        'comparative verdict, and do NOT pass the computed number back as the reported one - that ' +
        'makes every validation agree with itself.'
    }
  }

  const absolute = Math.abs(computed - reported)
  // Relative where there is a magnitude to be relative to. A reported zero makes a percentage
  // UNDEFINED rather than infinite, and Infinity does not survive JSON.stringify (it becomes
  // null), so it is recorded as null with the reason beside it and judged on the absolute
  // difference - which is what rca-phase2-validation.js does with the same case.
  const relativeDefined = reported !== 0
  const relative = relativeDefined ? absolute / Math.abs(reported) : null
  const delta = {
    absolute,
    relative,
    relativePercent: relative === null ? null : relative * 100,
    relativeUndefinedReason: relativeDefined
      ? null
      : 'reported is 0, so a relative difference is undefined rather than infinite. The absolute ' +
        'difference is the comparison.'
  }

  if (absolute === 0) {
    return {
      verdict: 'NOT_REPRODUCED',
      delta,
      basis:
        `computed (${computed}) EQUALS reported (${reported}). Equal values cannot be CONFIRMED - ` +
        `there is no discrepancy to confirm - so the verdict is NOT_REPRODUCED. That is a real and ` +
        `useful result: it redirects the investigation toward caching, the frontend, or a ` +
        `misunderstanding of the metric.`
    }
  }
  if (!relativeDefined || relative > 0.01) {
    return {
      verdict: 'CONFIRMED',
      delta,
      basis: relativeDefined
        ? `computed (${computed}) differs from reported (${reported}) by ${absolute} ` +
          `(${(relative * 100).toFixed(4)}%), which is more than 1%. That is not agreement on any ` +
          `reading, so the discrepancy is CONFIRMED.`
        : `reported is 0 and computed is ${computed}. A relative difference is undefined against ` +
          `zero, and an absolute difference of ${absolute} against a reported zero is a real ` +
          `discrepancy, so it is CONFIRMED.`
    }
  }
  return {
    verdict: 'NOT_REPRODUCED',
    delta,
    basis:
      `computed (${computed}) differs from reported (${reported}) by ${absolute} ` +
      `(${(relative * 100).toFixed(4)}%), which is inside the 0-1% BAND WHERE BOTH READINGS ARE ` +
      `DEFENSIBLE - rounding, a display convention, or a percentage this code has no per-metric ` +
      `threshold for (nothing in TRIAGE_SCHEMA says whether a metric is a sum or a count). The ` +
      `conservative call is taken: NOT_REPRODUCED. CONFIRMED would also be accepted by ` +
      `validateValidatorOutput() at this delta, so a reader with metric-specific knowledge may ` +
      `disagree with this one and be right.`
  }
}

/**
 * The outcome decision, as one function over a plain state object so --selftest can drive the
 * whole table without a database.
 *
 * ORDER MATTERS AND IS DELIBERATE:
 *   1. A harness fault wins over everything. A run that could not ask cannot report an answer.
 *   2. An ABSENT relation beats a denied one, and both beat whatever the metric query did. If a
 *      relation is missing, the statement's own error would say less than the catalog already did
 *      - and the catalog answer names WHICH relation and distinguishes absent from denied, which
 *      is the entire point of asking pg_catalog first.
 *   3. Otherwise the metric query's own classification stands.
 *   4. Nothing ran at all -> RESOLVER_ERROR. Never a value, never an absence.
 */
function decideOutcome (state) {
  if (state.resolverError) return OUTCOME.RESOLVER_ERROR
  if (state.absentCount > 0) return OUTCOME.NOT_FOUND
  if (state.deniedCount > 0) return OUTCOME.BLOCKED
  if (state.queryOutcome) return state.queryOutcome
  return OUTCOME.RESOLVER_ERROR
}

/**
 * The result shape, named rather than guessed.
 *
 * A single row with a single numeric column is the metric. ANYTHING ELSE IS SAID OUT LOUD: which
 * column was meant in a multi-column result is not knowable here, and a guessed column returns a
 * number - which is what would get reported and believed.
 */
function classifyResultShape (rows, fields) {
  const rowCount = Array.isArray(rows) ? rows.length : 0
  const columns = Array.isArray(fields) ? fields.map(f => f.name) : []
  if (rowCount === 0) {
    return {
      outcome: OUTCOME.EMPTY_RESULT,
      shape: 'zero_rows',
      value: null,
      columns,
      note:
        'the statement returned ZERO ROWS. This is NOT a computed zero. Read objects[] and ' +
        'nonEmptyProbe[] to tell an empty window from an empty relation from an absent object - ' +
        'they mean different things and look identical in a result set.'
    }
  }
  if (rowCount > 1) {
    return {
      outcome: OUTCOME.SHAPE_UNEXPECTED,
      shape: `${rowCount}_rows`,
      value: null,
      columns,
      note:
        `the statement returned ${rowCount} rows. A metric is one number; which row was meant is ` +
        `not something this script can know, so none was picked. Aggregate the statement down to ` +
        `a single scalar and rerun.`
    }
  }
  if (columns.length !== 1) {
    return {
      outcome: OUTCOME.SHAPE_UNEXPECTED,
      shape: `1_row_${columns.length}_columns`,
      value: null,
      columns,
      note:
        `the statement returned one row with ${columns.length} columns (${columns.join(', ')}). ` +
        `NO COLUMN WAS GUESSED AT: picking one would produce a number, and a number is what gets ` +
        `reported. Select exactly the metric.`
    }
  }
  const raw = rows[0][columns[0]]
  if (raw === null || raw === undefined) {
    return {
      outcome: OUTCOME.EMPTY_RESULT,
      shape: 'single_null_value',
      value: null,
      columns,
      note:
        `the single column '${columns[0]}' came back NULL. AN AGGREGATE OVER A WINDOW THAT ` +
        `MATCHED NO ROWS RETURNS NULL, NOT 0 - so this is an absence of data, not a computed ` +
        `zero, and reporting it as 0 would invent a finding.`
    }
  }
  const n = coerceNumeric(raw)
  if (n === null) {
    return {
      outcome: OUTCOME.SHAPE_UNEXPECTED,
      shape: 'single_non_numeric_value',
      value: null,
      columns,
      note:
        `the single column '${columns[0]}' is not numeric (${JSON.stringify(String(raw)).slice(0, 80)}). ` +
        `A metric must be a number; a string is not coerced, because Number('') is 0 and that ` +
        `would fabricate a value.`
    }
  }
  return {
    outcome: OUTCOME.COMPUTED,
    shape: 'single_numeric_value',
    value: n,
    columns,
    note:
      `one row, one column '${columns[0]}', numeric. node-postgres returns numeric/bigint as ` +
      `strings to preserve precision, so the raw value was ${JSON.stringify(raw)} and it was ` +
      `parsed only because the WHOLE string is numeric.`
  }
}

// ==============================================================================================
// CREDENTIALS - reused from fetch_object_ddl.js, never reimplemented
// ==============================================================================================

/**
 * The DSN for a warehouse, and the check that the warehouse is one the registry declares.
 *
 * ONE CREDENTIAL PATH. fetch_object_ddl.js re-exports evidence_config.js's loadDsns(), so this
 * file calls it rather than reading config again. The require is lazy and wrapped so a missing or broken module
 * reports as a RESOLVER_ERROR with a message instead of throwing a stack before main() can emit
 * anything.
 */
function loadDsn (warehouse) {
  let shared
  try {
    shared = require('./fetch_object_ddl.js')
  } catch (e) {
    return {
      ok: false,
      error:
        'could not load fetch_object_ddl.js, which owns this repo\'s single ' +
        'credential path (loadDsns/pickServerForWarehouse): ' + redact(e && e.message ? e.message : String(e))
    }
  }
  let registry
  let registryPath
  try {
    const loaded = shared.loadRegistry()
    registry = loaded.registry
    registryPath = loaded.path
  } catch (e) { return {ok: false, error: redact(e.message)} }

  const wh = shared.resolveWarehouse(registry, {warehouse})
  if (!wh.ok) return {ok: false, error: wh.error}

  let servers
  let configPath
  try {
    const loaded = shared.loadDsns()
    servers = loaded.servers
    configPath = loaded.path
  } catch (e) { return {ok: false, error: redact(e.message)} }

  const serverName = shared.pickServerForWarehouse(servers, wh.warehouse)
  if (!serverName) {
    return {
      ok: false,
      error:
        `no warehouse in ${configPath} is named '${wh.warehouse}'. Declared warehouses: ` +
        `${Object.keys(servers).join(', ') || '(none)'}.`
    }
  }
  if (!servers[serverName].dsn) {
    return {
      ok: false,
      error:
        `warehouse '${serverName}' in ${configPath} carries no usable DSN ` +
        `(${servers[serverName].source}). Set the env var named by warehouses.<name>.dsnEnv in evidence-config.json`
    }
  }
  return {
    ok: true,
    dsn: servers[serverName].dsn,
    warehouse: wh.warehouse,
    warehouseSource: wh.source,
    credentialSource: `${servers[serverName].source} (server '${serverName}')`,
    registryPath
  }
}

/** The repo root, found the way fetch_object_ddl.js finds its config: by walking up. */
function findRepoRoot () {
  // The workspace root is the directory holding evidence-config.json; artifacts must land inside it.
  try {
    return path.dirname(require('./evidence_config.js').loadConfig().path)
  } catch (e) {
    return process.cwd()
  }
}

// ==============================================================================================
// THE VALIDATOR
// ==============================================================================================

/** Run one query, recording its outcome instead of throwing. Every probe is independent. */
async function probe (client, label, sql, params, diagnostics) {
  try {
    // EXTENDED PROTOCOL, ALWAYS. With no parameters node-postgres would send a simple query, and the
    // server runs every statement in one of those. In extended mode it refuses more than one.
    const r = await client.query({text: sql, values: params, queryMode: 'extended'})
    diagnostics.push({probe: label, status: 'ok', rows: r.rows.length})
    return {ok: true, rows: r.rows, fields: r.fields || []}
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
    return {
      ok: false,
      error: e,
      classification,
      missingCatalogRelation: isMissingCatalogRelation(e)
    }
  }
}

/**
 * Run caller SQL inside a READ ONLY transaction that is always rolled back, so the server refuses a
 * write even when callerSqlViolations missed it and the role happens to allow it. If the transaction
 * cannot be opened, the SQL is not run.
 */
async function probeReadOnly (client, label, sql, diagnostics) {
  const begun = await probe(client, `${label}:begin`, 'BEGIN READ ONLY', [], diagnostics)
  if (!begun.ok) return begun
  const r = await probe(client, label, sql, [], diagnostics)
  await probe(client, `${label}:rollback`, 'ROLLBACK', [], diagnostics)
  return r
}

/**
 * Recompute one metric. Returns the result object; never throws for a database condition.
 *
 * `opts.Client` is injected so this function's shape is testable; production passes
 * require('pg').Client.
 */
async function validateMetric (opts) {
  const started = Date.now()
  const diagnostics = []
  const findings = []
  const blockers = []
  const objects = []
  const nonEmptyProbe = []

  const result = {
    schemaVersion: SCHEMA_VERSION,
    producer: PRODUCER,
    producerPath: PRODUCER_PATH,
    generatedAtUtc: new Date().toISOString(),

    metric: opts.metric,
    metricSanitised: sanitiseMetricName(opts.metric),

    warehouse: opts.warehouse || null,
    warehouseSource: opts.warehouseSource || null,
    engine: null,
    engineSource: null,
    engineBranch: null,
    warehouseMismatch: null,
    connectedAs: null,

    // VERBATIM, AND NOT NORMALISED. There is no fingerprint in this file - see the header. A reader
    // comparing this against the ledger uses _RcaSqlLedger.ps1's one normaliser.
    query: opts.sql,
    querySource: opts.sqlSource || null,

    method: 'blocked',
    outcome: OUTCOME.RESOLVER_ERROR,
    outcomeMeaning: null,

    computed: null,
    rowCount: null,
    resultShape: null,
    resultColumns: null,

    reported: opts.reported === undefined ? null : opts.reported,
    reportedSource: opts.reported === undefined || opts.reported === null ? null : '--reported',
    delta: null,
    verdict: 'CANNOT_VALIDATE',
    verdictBasis: null,

    window: {start: opts.windowStart || null, end: opts.windowEnd || null},

    objects,
    unverifiedRelations: opts.unverifiedRelations || [],
    nonEmptyProbe,
    matview: null,
    explain: null,

    findings,
    blockers,
    diagnostics,

    timedOut: false,
    timeoutReason: null,
    error: null,
    elapsedMs: null,
    artifactPath: opts.artifactPath || null,
    artifactWritten: false
  }

  const isRedshift = opts.warehouse === 'redshift'
  result.engineBranch = isRedshift
    ? 'redshift: materialized-view state from stv_mv_info (TRIM on both CHAR columns, no JOIN). ' +
      'pg_matviews and pg_get_functiondef do not exist here.'
    : 'postgres: a materialized view is pg_class relkind \'m\'. There is no freshness column to ' +
      'read on either engine, so identification is all this branch reports.'

  const Client = opts.Client
  const client = new Client({
    connectionString: opts.dsn,
    // BOTH TIMEOUTS ARE CLIENT-SIDE, deliberately: node-postgres implements query_timeout in the
    // driver, so no `SET statement_timeout` is emitted and this file's "no session writes" claim
    // stays literally true. main() wraps the whole run in a wall-clock deadline as the backstop.
    connectionTimeoutMillis: Math.min(opts.timeoutMs, 10000),
    query_timeout: opts.timeoutMs,
    application_name: 'rca-validate-metric'
  })

  try {
    await client.connect()
  } catch (e) {
    const msg = redact(e && e.message ? e.message : String(e))
    result.error = `could not connect to the ${result.warehouse} warehouse: ${msg}`
    result.timedOut = /timeout/i.test(String(e && e.message))
    if (result.timedOut) result.timeoutReason = 'connectionTimeoutMillis'
    diagnostics.push({probe: 'connect', status: 'error', message: msg})
    blockers.push(`RESOLVER_ERROR: ${result.error}`)
    findings.push(
      'No value was computed: this script could not connect to the warehouse. That is a harness ' +
      'fault and says nothing about the metric.'
    )
    try { await client.end() } catch (_) { /* already down */ }
    return finish(result, started, {resolverError: true})
  }

  try {
    // ---- 1. WHICH ENGINE IS THIS, REALLY -----------------------------------------------------
    const srv = await probe(client, 'server', QUERIES.server, [], diagnostics)
    if (srv.ok && srv.rows[0]) {
      result.engine = engineFromVersion(srv.rows[0].ver)
      result.engineSource = 'version()'
      result.connectedAs = {db: srv.rows[0].db, user: srv.rows[0].usr}
      if (result.warehouse && result.engine && result.warehouse !== result.engine) {
        result.warehouseMismatch =
          `--warehouse says '${result.warehouse}' but version() reports a '${result.engine}' ` +
          `server. The engine-specific branch below followed --warehouse, because that is what the ` +
          `pipeline threaded - but one of the two is wrong and the number below was computed ` +
          `against whatever version() describes.`
        findings.push('WAREHOUSE MISMATCH: ' + result.warehouseMismatch)
      }
    } else {
      result.engine = result.warehouse
      result.engineSource = '--warehouse (version() failed)'
    }

    // ---- 2. DO THE RELATIONS EXIST, AND MAY THE ROLE READ THEM -------------------------------
    //
    // BEFORE the metric SQL runs. An empty result set from a readable object and an empty result
    // set from an object that is not there mean opposite things, and this is the only step that
    // can tell them apart. pg_catalog, never information_schema - see MEASURED_FACTS.
    let absentCount = 0
    let deniedCount = 0
    let catalogFailed = null
    for (const rel of (opts.relations || [])) {
      const rec = {
        relation: rel.text,
        schema: rel.schema,
        name: rel.name,
        state: null,
        relkind: null,
        kind: null,
        schemaExists: null,
        note: null
      }
      const r = await probe(client, `relation:${rel.text}`, QUERIES.relation, [rel.schema, rel.name], diagnostics)
      if (!r.ok) {
        // A FAILED CATALOG PROBE IS NOT AN ABSENCE. Record it and let the metric query speak, unless
        // all probes failed. The alternative is reporting NOT_FOUND because our own probe fell over,
        // which is the harness-fault-as-finding confusion this pipeline exists to refuse.
        rec.state = null
        rec.note =
          'the catalog probe itself failed (' +
          redact(String(r.error && r.error.message)) +
          '), so this relation\'s state is UNKNOWN rather than absent.'
        if (r.classification === OUTCOME.RESOLVER_ERROR) catalogFailed = r.error
        objects.push(rec)
        continue
      }
      if (r.rows.length === 0) {
        rec.state = OBJECT_STATE.ABSENT
        absentCount++
        const sch = await probe(client, `schema:${rel.schema}`, QUERIES.schemaExists, [rel.schema], diagnostics)
        rec.schemaExists = sch.ok ? sch.rows.length > 0 : null
        rec.note = rec.schemaExists === false
          ? `NEITHER the relation NOR the schema '${rel.schema}' is in pg_catalog. That is a ` +
            `naming fault, not a permission one.`
          : `the schema exists and pg_class holds no relation '${rel.name}' in it. Read from ` +
            `pg_catalog, which is NOT privilege-filtered, so this is a real absence and not a ` +
            `hidden grant.`
        blockers.push(
          `NOT_FOUND: ${rel.text} is absent from pg_catalog.pg_class (schemaExists=${rec.schemaExists}). ` +
          `The metric SQL cannot succeed against it.`
        )
        findings.push(`${rel.text}: ABSENT. ${rec.note}`)
        objects.push(rec)
        continue
      }
      rec.relkind = r.rows[0].relkind
      rec.kind = relkindToKind(r.rows[0].relkind)
      const canSelect = r.rows[0].can_select === true
      rec.state = canSelect ? OBJECT_STATE.READABLE : OBJECT_STATE.EXISTS_DENIED
      if (!canSelect) {
        deniedCount++
        rec.note =
          'pg_class KNOWS this relation and has_table_privilege(oid, \'SELECT\') is false. EXISTS ' +
          'AND IS DENIED - a refusal, not an absence. information_schema would have returned zero ' +
          'rows here with no error, which is indistinguishable from the object not being there.'
        blockers.push(
          `BLOCKED: ${rel.text} exists (relkind ${rec.relkind}) and the role has no SELECT ` +
          `privilege on it. GRANT SELECT ON ${rel.text} TO <this role> is what would unblock it.`
        )
        findings.push(`${rel.text}: EXISTS_DENIED (relkind ${rec.relkind}). ${rec.note}`)
      } else {
        rec.note = `readable: pg_class relkind ${rec.relkind}, SELECT privilege present.`
        findings.push(`${rel.text}: READABLE (relkind ${rec.relkind}, kind ${rec.kind || 'unknown'}).`)
      }
      objects.push(rec)

      // ---- 2b. MATERIALIZED VIEW STATE - THE ONE PLACE THE ENGINES DIFFER HERE ---------------
      //
      // Worth the probe because a STALE MV is a complete explanation of a wrong metric.
      if (canSelect) {
        if (isRedshift) {
          const mv = await probe(
            client, `stv_mv_info:${rel.text}`, QUERIES.matviewRedshift, [rel.schema, rel.name], diagnostics
          )
          if (mv.ok && mv.rows.length) {
            result.matview = {
              relation: rel.text,
              identifiedBy: 'stv_mv_info (Redshift registers an MV as relkind \'v\', so pg_class alone could not)',
              state: trimPadded(mv.rows[0].state),
              isStale: mv.rows[0].is_stale
            }
            findings.push(
              `${rel.text} IS A MATERIALIZED VIEW: stv_mv_info reports state=` +
              `${result.matview.state}, is_stale=${String(result.matview.isStale)}. A stale MV is a ` +
              `complete explanation of a metric that disagrees with its source tables.`
            )
          } else if (mv.ok && rec.kind === 'view') {
            diagnostics.push({
              probe: `stv_mv_info:${rel.text}`,
              status: 'no-match',
              note:
                'stv_mv_info has no row for this relation, so it is a PLAIN view rather than a ' +
                'materialized one. On Redshift that distinction cannot be read from pg_class at ' +
                'all, which is why it is asked here.'
            })
          } else if (!mv.ok && mv.missingCatalogRelation) {
            diagnostics.push({
              probe: `stv_mv_info:${rel.text}`,
              status: 'absent',
              note: 'stv_mv_info does not exist on this server, which is expected off Redshift.'
            })
          }
        } else if (rec.kind === 'matview') {
          result.matview = {
            relation: rel.text,
            identifiedBy: "pg_class relkind 'm'",
            state: null,
            isStale: null,
            note:
              'IDENTIFIED, NOT DATED. pg_matviews has no last_refresh column on either engine ' +
              '(see MEASURED_FACTS), so no freshness timestamp is available from a catalog SELECT ' +
              'here. If the number below is wrong and the source tables are right, an unrefreshed ' +
              'matview is the first thing to check - by other means.'
          }
          findings.push(
            `${rel.text} IS A MATERIALIZED VIEW (pg_class relkind 'm'). Its refresh time is NOT ` +
            `available from the catalog, so this script cannot say whether it is stale.`
          )
        }
      }
    }

    if (catalogFailed && objects.every(o => o.state === null)) {
      result.error =
        'every catalog probe failed, so nothing is known about the relations the SQL reads: ' +
        redact(String(catalogFailed.message))
      blockers.push('RESOLVER_ERROR: ' + result.error)
      findings.push('No value was computed: the catalog probes failed, which is a harness fault.')
      return finish(result, started, {resolverError: true})
    }

    if (absentCount > 0 || deniedCount > 0) {
      // THE METRIC SQL IS NOT RUN. Its error would say less than the catalog already has: the
      // catalog answer names WHICH relation and separates absent from denied, and running a
      // statement we know cannot succeed spends a query to learn nothing.
      findings.push(
        `The metric SQL was NOT executed: ${absentCount} relation(s) absent and ${deniedCount} ` +
        `exists-but-denied. The catalog answer above already names which and why, and it ` +
        `distinguishes the two - the statement's own error would not.`
      )
      return finish(result, started, {absentCount, deniedCount})
    }

    if ((opts.relations || []).length === 0) {
      findings.push(
        'NO SCHEMA-QUALIFIED RELATION could be extracted from the statement, so nothing was ' +
        'pre-verified and an empty result below cannot be attributed. See unverifiedRelations[].'
      )
    }

    // ---- 3. THE WINDOW SANITY CHECK ----------------------------------------------------------
    //
    // Not a count in the window - this script is not told which column carries the date - but the
    // distinction that matters for reading the number below: is the relation empty at all. See
    // buildNonEmptyProbe.
    for (const rel of (opts.relations || [])) {
      const built = buildNonEmptyProbe(rel)
      if (!built.ok) {
        nonEmptyProbe.push({relation: rel.text, hasRows: null, note: built.error})
        continue
      }
      const p = await probe(client, `nonEmpty:${rel.text}`, built.sql, [], diagnostics)
      if (!p.ok) {
        nonEmptyProbe.push({
          relation: rel.text,
          hasRows: null,
          sql: built.sql,
          note: 'the probe failed: ' + redact(String(p.error && p.error.message))
        })
        continue
      }
      const hasRows = p.rows.length > 0
      nonEmptyProbe.push({relation: rel.text, hasRows, sql: built.sql})
      if (!hasRows) {
        findings.push(
          `${rel.text} IS EMPTY - \`SELECT 1 ... LIMIT 1\` returned no row. A metric computed over ` +
          `an empty relation is MEANINGLESS RATHER THAN ZERO, and any value below must be read ` +
          `with that in mind.`
        )
      }
    }

    // ---- 4. THE METRIC ------------------------------------------------------------------------
    const metricRun = await probeReadOnly(client, 'metric', opts.sql, diagnostics)
    if (!metricRun.ok) {
      const cls = metricRun.classification
      const msg = redact(String(metricRun.error && metricRun.error.message))
      result.error = `the metric statement failed: ${msg}`
      result.timedOut = /timeout/i.test(String(metricRun.error && metricRun.error.message)) ||
        (metricRun.error && metricRun.error.code === '57014')
      if (result.timedOut) {
        result.timeoutReason = metricRun.error && metricRun.error.code === '57014'
          ? 'SQLSTATE 57014 (query_canceled) - a cancellation, which is a harness/server give-up ' +
            'and NOT a refusal or an absence'
          : 'node-postgres query_timeout'
      }
      blockers.push(`${cls}: ${result.error}`)
      findings.push(
        cls === OUTCOME.BLOCKED
          ? `No value was computed: the metric statement was REFUSED (${msg}). A refusal is not an ` +
            `absence; the object is there and the grant is not.`
          : cls === OUTCOME.NOT_FOUND
            ? `No value was computed: the metric statement names something that does not exist ` +
              `(${msg}). The catalog probes above did not catch it, so it is in a part of the ` +
              `statement this script could not extract - see unverifiedRelations[].`
            : `No value was computed: the metric statement failed for a reason that says nothing ` +
              `about the metric (${msg}). That is a harness fault.`
      )
      return finish(result, started, {queryOutcome: cls, resolverError: cls === OUTCOME.RESOLVER_ERROR})
    }

    const shape = classifyResultShape(metricRun.rows, metricRun.fields)
    result.rowCount = Array.isArray(metricRun.rows) ? metricRun.rows.length : 0
    result.resultShape = shape.shape
    result.resultColumns = shape.columns
    findings.push(shape.note)

    if (shape.outcome === OUTCOME.COMPUTED) {
      result.computed = shape.value
      result.method = 'direct'
      findings.push(
        `COMPUTED ${opts.metric} = ${shape.value} from ${result.rowCount} row(s) against ` +
        `${result.warehouse} (version() reports ${result.engine || 'unknown'})` +
        (result.window.start || result.window.end
          ? `, window ${result.window.start || '(open)'} .. ${result.window.end || '(open)'}`
          : ', no window declared') +
        `. Read off the result set by ${PRODUCER}, not relayed.`
      )
    } else {
      blockers.push(`${shape.outcome}: ${shape.note}`)
    }

    // ---- 5. THE VERDICT, DERIVED --------------------------------------------------------------
    const v = deriveVerdict(result.computed, result.reported)
    result.verdict = v.verdict
    result.verdictBasis = v.basis
    result.delta = v.delta
    findings.push(`VERDICT ${v.verdict}: ${v.basis}`)

    // ---- 6. EXPLAIN, ON AN ANOMALY ONLY -------------------------------------------------------
    //
    // PLAIN EXPLAIN - a plan, not an execution. Its own failure is recorded and changes nothing:
    // a missing plan is not a finding about the metric.
    const anomalous = v.verdict === 'CONFIRMED' || shape.outcome === OUTCOME.EMPTY_RESULT
    if (anomalous) {
      const ex = buildExplain(opts.sql)
      if (!ex.ok) {
        result.explain = {ran: false, note: ex.error}
      } else {
        const e = await probeReadOnly(client, 'explain', ex.sql, diagnostics)
        if (e.ok) {
          const planCol = (e.fields && e.fields[0] && e.fields[0].name) || 'QUERY PLAN'
          const plan = e.rows.map(r => String(r[planCol])).join('\n')
          result.explain = {
            ran: true,
            reason: v.verdict === 'CONFIRMED'
              ? 'the computed value disagrees with the reported one by more than 1%'
              : 'the statement returned no usable value',
            sql: ex.sql,
            plan
          }
          findings.push(
            'EXPLAIN was run because the result is anomalous. A plan that scans an unexpected ' +
            'partition, or joins the wrong way, is itself a finding - the plan is in explain.plan.'
          )
        } else {
          result.explain = {
            ran: false,
            note: 'EXPLAIN failed: ' + redact(String(e.error && e.error.message)) +
              '. That is not a finding about the metric.'
          }
        }
      }
    }

    return finish(result, started, {queryOutcome: shape.outcome})
  } catch (e) {
    // Anything escaping a probe is a harness fault by definition.
    result.error = 'unexpected validator failure: ' + redact(e && e.stack ? e.stack : String(e))
    result.timedOut = /timeout/i.test(String(e && e.message))
    blockers.push('RESOLVER_ERROR: ' + result.error)
    findings.push('No value was computed: this script failed unexpectedly, which is a harness fault.')
    return finish(result, started, {resolverError: true})
  } finally {
    try { await client.end() } catch (_) { /* nothing to do */ }
  }
}

/**
 * Seal the result: decide the outcome, and force `method`/`verdict`/`blockers` into the ONE shape
 * validateValidatorOutput() accepts.
 *
 * WHY method BECOMES 'blocked' FOR EVERY NON-COMPUTED OUTCOME, INCLUDING A TIMEOUT. VALIDATION_
 * SCHEMA's `method` enum is ['direct','glue_fallback','view_fallback','blocked'] and
 * validateValidatorOutput() requires a numeric `computed` for every value except 'blocked'. There
 * is no member meaning "the harness fell over", so a resolver error reported as method=direct
 * would be rejected outright and the failure would surface as a contract violation rather than as
 * what happened. 'blocked' is the only method the contract permits without a number.
 *
 * THE TRUTH IS NOT LOST, it is just not in `method`: `outcome` distinguishes all six cases, and
 * every blockers[] entry is PREFIXED WITH THE OUTCOME, so `RESOLVER_ERROR: ...` is never read as a
 * missing GRANT. Do not "fix" this by inventing a fifth method value - that would be a schema
 * change in one file, and phase 2 would reject the result.
 */
function finish (result, started, state) {
  result.outcome = decideOutcome({
    resolverError: state.resolverError === true,
    absentCount: state.absentCount || 0,
    deniedCount: state.deniedCount || 0,
    queryOutcome: state.queryOutcome || null
  })
  result.outcomeMeaning = OUTCOME_MEANING[result.outcome]

  if (result.outcome === OUTCOME.COMPUTED) {
    result.method = 'direct'
  } else {
    result.method = 'blocked'
    result.computed = null
    const v = deriveVerdict(null, result.reported)
    result.verdict = v.verdict
    result.verdictBasis = v.basis
    result.delta = v.delta
    if (result.blockers.length === 0) {
      result.blockers.push(
        `${result.outcome}: no value was computed and no more specific blocker was recorded. ` +
        `Read outcomeMeaning and diagnostics[].`
      )
    }
  }

  if (result.findings.length === 0) {
    result.findings.push(
      `${result.outcome}: ${OUTCOME_MEANING[result.outcome]}`
    )
  }
  result.elapsedMs = Date.now() - started
  return result
}

/**
 * Write the artifact, then report whether it landed.
 *
 * `artifactWritten` is set to true BEFORE the write and only corrected on failure, so a file that
 * exists is byte-identical to what a `--pretty` stdout prints. If the write fails there is no file
 * to diverge from, and the outcome is forced to RESOLVER_ERROR: a stdout-only result is a RELAY,
 * and this script exists precisely because a relay is not evidence.
 */
function writeArtifact (result) {
  result.artifactWritten = true
  try {
    fs.mkdirSync(path.dirname(result.artifactPath), {recursive: true})
    fs.writeFileSync(result.artifactPath, JSON.stringify(result, null, 2) + '\n', 'utf8')
    return {ok: true}
  } catch (e) {
    result.artifactWritten = false
    result.artifactError = redact(e && e.message ? e.message : String(e))
    result.outcome = OUTCOME.RESOLVER_ERROR
    result.outcomeMeaning = OUTCOME_MEANING[OUTCOME.RESOLVER_ERROR]
    result.method = 'blocked'
    result.computed = null
    const v = deriveVerdict(null, result.reported)
    result.verdict = v.verdict
    result.verdictBasis = v.basis
    result.delta = v.delta
    result.blockers.push(
      `RESOLVER_ERROR: the artifact could not be written to ${result.artifactPath} ` +
      `(${result.artifactError}). Nothing downstream may treat the number in this stdout as ` +
      `evidence - the artifact is what a gate reads, and there is no artifact.`
    )
    result.findings.push(
      'THE ARTIFACT DID NOT LAND. Whatever was computed reached stdout only, which is a relay and ' +
      'is exactly as forgeable as any other text. Fix the path and rerun.'
    )
    return {ok: false, error: result.artifactError}
  }
}

// ==============================================================================================
// SELFTEST - no connection and no credentials; performs file I/O to scan its own source
// ==============================================================================================
async function selftest () {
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
    check(label, actual === expected,
      `expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`)

  console.log('--- the outcome enum, its meanings and its exit codes cover the SAME KEYS ---')
  // THE CHECK THAT CATCHES AN OUTCOME ADDED IN ONE PLACE ONLY. fetch_object_ddl.js has the same
  // one, and a missing exit code would make a new outcome exit 'undefined' - i.e. 0 by coercion,
  // i.e. a failure reported as a success.
  const outs = Object.values(OUTCOME)
  eq('six outcomes', outs.length, 6)
  check('every OUTCOME key equals its value', Object.entries(OUTCOME).every(([k, v]) => k === v))
  eq('OUTCOME_MEANING covers every outcome', outs.filter(o => OUTCOME_MEANING[o]).length, outs.length)
  eq('EXIT_CODE covers every outcome', outs.filter(o => EXIT_CODE[o] !== undefined).length, outs.length)
  eq('OUTCOME_MEANING has no extra keys', Object.keys(OUTCOME_MEANING).length, outs.length)
  eq('EXIT_CODE has no extra keys', Object.keys(EXIT_CODE).length, outs.length)
  check('every meaning is substantial prose', outs.every(o => OUTCOME_MEANING[o].length > 80))

  console.log('--- exit codes are DISTINCT, so they are told apart without parsing ---')
  const codes = outs.map(o => EXIT_CODE[o])
  eq('all exit codes distinct', new Set(codes).size, codes.length)
  eq('COMPUTED exits 0', EXIT_CODE[OUTCOME.COMPUTED], 0)
  check('every other outcome exits non-zero',
    outs.filter(o => o !== OUTCOME.COMPUTED).every(o => EXIT_CODE[o] !== 0))
  check('BLOCKED and NOT_FOUND differ',
    EXIT_CODE[OUTCOME.BLOCKED] !== EXIT_CODE[OUTCOME.NOT_FOUND])
  check('RESOLVER_ERROR differs from BLOCKED, NOT_FOUND and COMPUTED',
    EXIT_CODE[OUTCOME.RESOLVER_ERROR] !== EXIT_CODE[OUTCOME.BLOCKED] &&
    EXIT_CODE[OUTCOME.RESOLVER_ERROR] !== EXIT_CODE[OUTCOME.NOT_FOUND] &&
    EXIT_CODE[OUTCOME.RESOLVER_ERROR] !== EXIT_CODE[OUTCOME.COMPUTED])
  check('every exit code is an integer in 0..125', codes.every(c => Number.isInteger(c) && c >= 0 && c <= 125))
  check('the RESOLVER_ERROR meaning states the timeout rule',
    /timeout/i.test(OUTCOME_MEANING[OUTCOME.RESOLVER_ERROR]))
  check('the EMPTY_RESULT meaning says it is not a computed zero',
    /NOT A COMPUTED ZERO/.test(OUTCOME_MEANING[OUTCOME.EMPTY_RESULT]))
  check('the BLOCKED meaning distinguishes itself from absence',
    /absent/i.test(OUTCOME_MEANING[OUTCOME.BLOCKED]))
  eq('three object states', Object.keys(OBJECT_STATE).length, 3)

  console.log('--- redact ---')
  eq('password removed from a DSN',
    redact('postgresql://readonly_role:s3cr$t@db.example:5432/db?sslmode=no-verify'),
    'postgresql://readonly_role:***@db.example:5432/db?sslmode=no-verify')
  eq('short scheme too', redact('postgres://u:p@h:5432/d'), 'postgres://u:***@h:5432/d')
  check('a DSN inside a longer message is redacted',
    !/:hunter2@/.test(redact('connect ECONNREFUSED for postgresql://u:hunter2@h:5432/d')))
  check('a stack trace carrying a DSN is redacted',
    !/:pw@/.test(redact('Error: nope\n    at f (postgres://u:pw@h/d)')))
  eq('a non-DSN string is untouched', redact('plain text'), 'plain text')
  eq('null passes through', redact(null), null)
  eq('undefined passes through', redact(undefined), undefined)
  eq('an @ in the password does not end it', redact('postgres://u:p@ss@w@rd@host:5432/db'), 'postgres://u:***@host:5432/db')
  eq('an empty user still hides the password', redact('postgres://:pw@h/db'), 'postgres://:***@h/db')

  console.log('--- READ-ONLY REFUSALS on the caller-supplied SQL, one at a time ---')
  const okSql = "SELECT AVG(fte) FROM example_schema.vw_example WHERE d >= '2026-07-01'"
  eq('a plain SELECT is clean', callerSqlViolations(okSql).length, 0)
  eq('a WITH is clean',
    callerSqlViolations('WITH x AS (SELECT 1 AS a FROM s.t) SELECT sum(a) FROM x').length, 0)
  eq('a parenthesised SELECT is clean', callerSqlViolations('(SELECT 1)').length, 0)
  const del = callerSqlViolations('DELETE FROM s.t')
  check('DELETE is refused', del.length > 0)
  check('  and the leading-verb rule names SELECT or WITH', /SELECT or WITH/.test(del.join(' ')))
  check('a DELETE hidden after a SELECT is refused by the write-verb rule',
    callerSqlViolations('SELECT 1 FROM s.t WHERE x IN (DELETE FROM s.u)')
      .some(v => /write\/DDL\/session verb/.test(v)))
  check('a semicolon is refused', callerSqlViolations('SELECT 1 FROM s.t; SELECT 2').some(v => /semicolon/.test(v)))
  check('a TRAILING semicolon is refused too, not stripped',
    callerSqlViolations('SELECT 1 FROM s.t;').some(v => /semicolon/.test(v)))
  check('  and the message says the SQL is recorded verbatim rather than edited',
    /verbatim/.test(callerSqlViolations('SELECT 1 FROM s.t;').join(' ')))
  check('EXPLAIN ANALYZE is refused BY NAME, with its own reason',
    callerSqlViolations('EXPLAIN ANALYZE SELECT 1 FROM s.t')
      .some(v => /EXECUTES the statement it plans/.test(v)))
  check('a leading plain EXPLAIN is refused as well (this runs the metric, not a plan)',
    callerSqlViolations('EXPLAIN SELECT 1 FROM s.t').length > 0)
  for (const verb of ['INSERT INTO s.t VALUES (1)', 'UPDATE s.t SET a=1', 'DROP TABLE s.t',
    'ALTER TABLE s.t ADD b int', 'CREATE VIEW s.v AS SELECT 1', 'TRUNCATE s.t',
    'GRANT SELECT ON s.t TO x', 'REVOKE SELECT ON s.t FROM x', 'REFRESH MATERIALIZED VIEW s.m',
    'VACUUM s.t', 'COPY s.t FROM STDIN', 'UNLOAD (\'select 1\') TO \'s3://x\'',
    'SET statement_timeout = 0', 'CALL s.p()', 'BEGIN', 'COMMIT']) {
    check(`  refused: ${verb.split(' ')[0]}`, callerSqlViolations(verb).length > 0)
  }
  // A WRITE VERB INSIDE A COMMENT IS NOT A VIOLATION, and that is deliberate rather than a gap:
  // stripSqlNoise removes comments before the scan, a comment cannot execute, and refusing one
  // would refuse a statement carrying a perfectly ordinary "-- TODO: drop this column" note. The
  // executable case is the check two lines above, which uses no comment.
  eq('a write verb inside a COMMENT is not flagged (a comment cannot execute)',
    callerSqlViolations('SELECT 1 FROM s.t /* then DROP TABLE s.u */').length, 0)
  check('  but the SAME verb after a newline that ENDS a line comment IS refused',
    callerSqlViolations('SELECT 1 FROM s.t -- note\nDROP TABLE s.u').length > 0)
  // Each of these dropped a table on a real Postgres when sent as a simple query and not refused.
  const drop = '; DROP TABLE s.u; SELECT '
  for (const [what, hidden] of [
    ['an escaped quote', "SELECT E'\\''" + drop + "' '"],
    ['an escaped quote mid-string', "SELECT E'a\\' , '" + drop + "' '"],
    ['a dollar-quoted quote', "SELECT $$ ' $$" + drop + "$$ ' $$"],
    ['a tagged dollar quote', "SELECT $a$ ' $a$" + drop + "$a$ ' $a$"],
    ['a nested comment', "SELECT 1 /* /* */ ' */" + drop + "1 /* ' */"],
    ['a carriage return after --', 'SELECT 1 --x\r' + drop + '1']
  ]) check(`a second statement hidden by ${what} is refused`, callerSqlViolations(hidden).length > 0)
  check('a quoted function name is refused', callerSqlViolations('SELECT "setval"(\'s\', 1)').length > 0)
  check('a schema-qualified quoted function is refused', callerSqlViolations('SELECT pg_catalog."setval"(\'s\', 1)').length > 0)
  check('a unicode-escaped identifier is refused', callerSqlViolations('SELECT U&"s\\0065tval"(\'s\', 1)').length > 0)
  check('SQL passed to ts_stat() as a string is refused',
    callerSqlViolations("SELECT * FROM ts_stat('select setval(1, 2)')").length > 0)
  check('SQL passed to query_to_xml() as a string is refused',
    callerSqlViolations("SELECT query_to_xml('select setval(1, 2)', true, true, '')").length > 0)
  check('set_config() is refused', callerSqlViolations("SELECT set_config('a.b', 'x', false)").length > 0)
  check('an unclosed string is refused', callerSqlViolations("SELECT 'abc").length > 0)
  check('an unclosed comment is refused', callerSqlViolations('SELECT 1 /* abc').length > 0)
  eq('a backslash that does not touch the closing quote is clean',
    callerSqlViolations("SELECT count(*) FROM s.t WHERE code ~ '^\\d+$' AND n = 'it''s'").length, 0)
  eq('an even run of backslashes before the quote is clean',
    callerSqlViolations("SELECT count(*) FROM s.t WHERE p LIKE 'a\\\\'").length, 0)
  eq('a dollar sign in a string or a name is clean',
    callerSqlViolations("SELECT sum(cost$usd) FROM s.t WHERE c = '$5 $$'").length, 0)
  check('empty SQL is refused', callerSqlViolations('').length > 0)
  check('undefined SQL is refused', callerSqlViolations(undefined).length > 0)
  check('comments-only SQL is refused', callerSqlViolations('-- nothing here').length > 0)
  check('an unsubstituted :start placeholder is refused',
    callerSqlViolations('SELECT 1 FROM s.t WHERE d >= :start').some(v => /placeholder/.test(v)))
  check('a $1 bind placeholder is refused',
    callerSqlViolations('SELECT 1 FROM s.t WHERE d >= $1').some(v => /placeholder/.test(v)))
  check('a <schema> template placeholder is refused',
    callerSqlViolations('SELECT 1 FROM <schema>.t').some(v => /placeholder/.test(v)))
  eq('a ::date CAST is NOT mistaken for a placeholder',
    callerSqlViolations("SELECT 1 FROM s.t WHERE d::date >= '2026-07-01'::date").length, 0)
  eq("a time literal's colons are not placeholders either",
    callerSqlViolations("SELECT 1 FROM s.t WHERE ts > '2026-07-01 12:30:00'").length, 0)
  eq('the word DELETE inside a string literal is not a write verb',
    callerSqlViolations("SELECT 1 FROM s.t WHERE action = 'DELETE'").length, 0)
  eq('a semicolon inside a string literal is not a second statement',
    callerSqlViolations("SELECT 1 FROM s.t WHERE note = 'a;b'").length, 0)
  check('a column named `analyzed_at` is not read as ANALYZE',
    callerSqlViolations('SELECT max(analyzed_at) FROM s.t').length === 0)
  check('SELECT INTO is refused', callerSqlViolations('SELECT 1 INTO t FROM x').length > 0)
  check('FOR UPDATE is refused', callerSqlViolations('SELECT 1 FROM t FOR UPDATE').length > 0)
  check('FOR NO KEY UPDATE is refused', callerSqlViolations('SELECT 1 FROM t FOR NO KEY UPDATE').length > 0)
  check('FOR SHARE is refused', callerSqlViolations('SELECT 1 FROM t FOR SHARE').length > 0)
  check('FOR KEY SHARE is refused', callerSqlViolations('SELECT 1 FROM t FOR KEY SHARE').length > 0)
  check('nextval() is refused', callerSqlViolations("SELECT nextval('s')").length > 0)
  check('setval() is refused', callerSqlViolations("SELECT setval('s',1)").length > 0)
  check('pg_read_file() is refused', callerSqlViolations("SELECT pg_read_file('x')").length > 0)
  check('pg_read_binary_file() is refused', callerSqlViolations("SELECT pg_read_binary_file('x')").length > 0)
  check('pg_ls_dir() is refused', callerSqlViolations("SELECT pg_ls_dir('x')").length > 0)
  check('pg_stat_file() is refused', callerSqlViolations("SELECT pg_stat_file('x')").length > 0)
  check('lo_export() is refused', callerSqlViolations("SELECT lo_export(1,'f')").length > 0)
  check('lo_import() is refused', callerSqlViolations("SELECT lo_import('f')").length > 0)
  check('dblink() is refused', callerSqlViolations("SELECT * FROM dblink('a','b')").length > 0)
  check('pg_sleep() is refused', callerSqlViolations('SELECT pg_sleep(1)').length > 0)
  check('pg_sleep_for() is refused', callerSqlViolations("SELECT pg_sleep_for('1 second')").length > 0)
  check('pg_sleep_until() is refused', callerSqlViolations("SELECT pg_sleep_until('2026-01-01')").length > 0)
  check('pg_cancel_backend() is refused', callerSqlViolations('SELECT pg_cancel_backend(123)').length > 0)
  check('pg_terminate_backend() is refused', callerSqlViolations('SELECT pg_terminate_backend(123)').length > 0)
  check('pg_reload_conf() is refused', callerSqlViolations('SELECT pg_reload_conf()').length > 0)
  check('pg_advisory_lock() is refused', callerSqlViolations('SELECT pg_advisory_lock(1)').length > 0)
  eq('INTO inside an identifier is not a violation', callerSqlViolations('SELECT into_count FROM t').length, 0)

  console.log('--- what reaches the server ---')
  const sent = []
  class FakeClient {
    async connect () {}
    async end () {}
    async query (q) {
      sent.push(q)
      if (q.text === 'SELECT 41 AS m') return {rows: [{m: 41}], fields: [{name: 'm'}]}
      return {rows: [], fields: []}
    }
  }
  const fakeRun = (Client) => validateMetric({Client, dsn: 'postgres://u:p@h/d', metric: 'm',
    warehouse: 'postgres', sql: 'SELECT 41 AS m', relations: [], timeoutMs: 1000})
  const ran = await fakeRun(FakeClient)
  const texts = sent.map(q => q.text)
  const at = texts.indexOf('SELECT 41 AS m')
  eq('the metric is computed through the fake client', ran.computed, 41)
  check('every query uses the extended protocol', sent.length > 0 && sent.every(q => q.queryMode === 'extended'))
  check('the metric runs in a READ ONLY transaction that is rolled back',
    texts[at - 1] === 'BEGIN READ ONLY' && texts[at + 1] === 'ROLLBACK')
  class NoReadOnly extends FakeClient {
    async query (q) { if (/^BEGIN/.test(q.text)) throw new Error('no'); return super.query(q) }
  }
  sent.length = 0
  await fakeRun(NoReadOnly)
  check('without a READ ONLY transaction the metric is not run', !sent.some(q => q.text === 'SELECT 41 AS m'))

  console.log("--- READ-ONLY REFUSALS on this file's OWN SQL (the same function main() runs) ---")
  const internal = internalReadOnlyViolations()
  if (internal.length === 0) {
    passed++
    console.log(`  ok    all ${Object.keys(QUERIES).length} internal queries are provably read-only`)
  } else {
    for (const v of internal) fail(v)
  }
  check('the internal check main() runs is this same function',
    typeof internalReadOnlyViolations === 'function')
  const joinedInternal = Object.values(QUERIES).join(' \n ')
  check('information_schema appears nowhere in this file\'s own SQL',
    !/information_schema/i.test(joinedInternal))
  check('existence is read from pg_catalog.pg_class + pg_namespace',
    /pg_catalog\.pg_class/.test(QUERIES.relation) && /pg_catalog\.pg_namespace/.test(QUERIES.relation))
  check('the privilege is asked with has_table_privilege(oid, SELECT)',
    /has_table_privilege\(c\.oid, 'SELECT'\)/.test(QUERIES.relation))
  check('stv_mv_info is TRIM()-compared on BOTH columns',
    /TRIM\(schema\)\s*=\s*\$1/.test(QUERIES.matviewRedshift) &&
    /TRIM\(name\)\s*=\s*\$2/.test(QUERIES.matviewRedshift))
  check('stv_mv_info is never JOINed (leader-node only)', !/\bJOIN\b/i.test(QUERIES.matviewRedshift))
  check('every object-scoped internal query binds parameters rather than concatenating',
    Object.entries(QUERIES).filter(([n]) => n !== 'server').every(([, s]) => /\$1/.test(s)))
  check('no internal query names a user schema literally', !/example_schema/i.test(joinedInternal))
  check('svv_table_info is never queried (permission-denied for readonly_role)',
    !/svv_table_info/i.test(joinedInternal))

  console.log('--- stripSqlNoise: what hides where ---')
  eq('a line comment goes',
    stripSqlNoise('SELECT 1 -- DROP TABLE x\nFROM s.t').includes('DROP'), false)
  eq('a block comment goes',
    stripSqlNoise('SELECT /* DELETE */ 1 FROM s.t').includes('DELETE'), false)
  eq('a string literal is emptied', stripSqlNoise("SELECT 'a;b' FROM s.t"), "SELECT '' FROM s.t")
  eq("an escaped '' inside a literal does not end it",
    stripSqlNoise("SELECT 'it''s;fine' FROM s.t"), "SELECT '' FROM s.t")
  check('a QUOTED IDENTIFIER survives (the relation scanner needs it)',
    /"Mixed_Case"/.test(stripSqlNoise('SELECT 1 FROM s."Mixed_Case"')))

  console.log('--- relation extraction from FROM / JOIN ---')
  const r1 = extractRelations('SELECT 1 FROM example_schema.vw_a')
  eq('one relation found', r1.relations.length, 1)
  eq('  schema', r1.relations[0].schema, 'example_schema')
  eq('  name', r1.relations[0].name, 'vw_a')
  const r2 = extractRelations('SELECT 1 FROM s.a AS x JOIN s.b y ON x.i = y.i')
  eq('an AS-aliased and a bare-aliased relation are both found', r2.relations.length, 2)
  eq('  the alias is not mistaken for a relation', r2.relations.map(r => r.name).join(','), 'a,b')
  const r3 = extractRelations('SELECT 1 FROM "Sch"."Mixed_Case"')
  eq('a quoted form is found', r3.relations.length, 1)
  eq('  case is preserved', r3.relations[0].name, 'Mixed_Case')
  eq('  and the rendered text keeps the quotes', r3.relations[0].text, '"Sch"."Mixed_Case"')
  const r4 = extractRelations('SELECT 1 FROM s.a, s.b WHERE a.i = b.i')
  eq('a comma-separated FROM list is followed', r4.relations.length, 2)
  const r5 = extractRelations('SELECT 1 FROM (SELECT 1 FROM s.a) q')
  eq('a derived table contributes only its inner relation', r5.relations.length, 1)
  eq('  which is s.a', r5.relations[0].text, 's.a')
  const r6 = extractRelations('WITH c AS (SELECT 1 FROM s.a) SELECT 1 FROM c')
  eq('the CTE reference is NOT probed as a relation', r6.relations.length, 1)
  eq('  the real relation is', r6.relations[0].text, 's.a')
  check('  and the CTE name is SURFACED rather than dropped silently',
    r6.unverified.some(u => u.text === 'c' && /UNQUALIFIED/.test(u.reason)))
  const r7 = extractRelations('SELECT 1 FROM db.sch.tbl')
  eq('a three-part name is not probed', r7.relations.length, 0)
  check('  and is surfaced with a reason', r7.unverified.some(u => /3 parts/.test(u.reason)))
  const r8 = extractRelations('SELECT count(x.fte) FROM s.a x')
  eq('an ALIAS-QUALIFIED COLUMN IS NOT READ AS A RELATION (the expensive mistake)',
    r8.relations.length, 1)
  eq('  only the real relation is probed', r8.relations[0].text, 's.a')
  eq('a relation named in a comment is not probed',
    extractRelations('SELECT 1 FROM s.a -- FROM ghost.g\n').relations.length, 1)
  eq('a relation named in a string literal is not probed',
    extractRelations("SELECT 1 FROM s.a WHERE q = 'FROM ghost.g'").relations.length, 1)
  eq('the same relation twice is probed once',
    extractRelations('SELECT 1 FROM s.a JOIN s.a b ON true').relations.length, 1)
  eq('lower-case from/join are matched', extractRelations('select 1 from s.a join s.b on true').relations.length, 2)
  eq('a LEFT JOIN is matched', extractRelations('SELECT 1 FROM s.a LEFT JOIN s.b ON true').relations.length, 2)
  eq('nothing extractable yields an empty list, not an error',
    extractRelations('SELECT 1').relations.length, 0)
  for (const [label, sql] of [
    ['EXTRACT(... FROM x.ts)', 'SELECT EXTRACT(epoch FROM x.ts) FROM s.a x'],
    ['SUBSTRING(... FROM 2)', 'SELECT SUBSTRING(x.code FROM 2) FROM s.a x'],
    ['TRIM(LEADING ... FROM x.code)', "SELECT TRIM(LEADING '0' FROM x.code) FROM s.a x"],
    ['OVERLAY(... FROM 2)', "SELECT OVERLAY(x.c PLACING 'y' FROM 2) FROM s.a x"],
    ['IS DISTINCT FROM x.b', 'SELECT 1 FROM s.a x WHERE x.a IS DISTINCT FROM x.b'],
    ['IS NOT DISTINCT FROM x.b', 'SELECT 1 FROM s.a x WHERE x.a IS NOT DISTINCT FROM x.b'],
    ['EXTRACT inside a subquery', 'SELECT (SELECT max(EXTRACT(year FROM y.d)) FROM s.b y) FROM s.a']
  ]) {
    const r = extractRelations(sql)
    check(`a FROM inside ${label} is not read as a table`,
      r.relations.every(x => x.schema === 's') && r.unverified.length === 0,
      JSON.stringify(r.relations.map(x => x.text)))
  }
  eq('  and the real relations around them are still found',
    extractRelations('SELECT (SELECT max(EXTRACT(year FROM y.d)) FROM s.b y) FROM s.a').relations.length, 2)
  eq('a FROM in a subquery under IN is still read', extractRelations(
    'SELECT 1 FROM s.a WHERE i IN (SELECT i FROM s.b)').relations.length, 2)
  eq('a FROM under EXISTS is still read', extractRelations(
    'SELECT 1 FROM s.a WHERE EXISTS (SELECT 1 FROM s.b)').relations.length, 2)

  console.log('--- buildNonEmptyProbe: interpolation, re-validated ---')
  const b1 = buildNonEmptyProbe({schema: 's', name: 't'})
  check('a bare pair builds', b1.ok)
  eq('  and is LIMITed (never an unbounded scan)', b1.sql, 'SELECT 1 AS present FROM s.t LIMIT 1')
  const b2 = buildNonEmptyProbe({schema: 'S', name: 'T', schemaQuoted: true, nameQuoted: true})
  eq('a quoted pair is re-quoted, not folded', b2.sql, 'SELECT 1 AS present FROM "S"."T" LIMIT 1')
  check('a non-identifier is refused', !buildNonEmptyProbe({schema: 's; DROP TABLE x', name: 't'}).ok)
  check('a quote in an unquoted part is refused', !buildNonEmptyProbe({schema: 's"x', name: 't'}).ok)
  check('a quote in a QUOTED part is refused too (it could terminate the identifier)',
    !buildNonEmptyProbe({schema: 'a"b', name: 't', schemaQuoted: true}).ok)
  check('nothing supplied is refused', !buildNonEmptyProbe(null).ok)
  eq('the built probe passes the read-only rules', callerSqlViolations(b1.sql).length, 0)

  console.log('--- buildExplain: a plan, never an execution ---')
  eq('a plain EXPLAIN is built', buildExplain('SELECT 1 FROM s.t').sql, 'EXPLAIN SELECT 1 FROM s.t')
  check('ANALYZE is refused at the builder too', !buildExplain('EXPLAIN ANALYZE SELECT 1 FROM s.t').ok)
  eq('  but the word inside a comment does not block a legitimate plan (it cannot execute)',
    buildExplain('SELECT 1 FROM s.t /* ANALYZE */').ok, true)
  check('a semicolon is refused at the builder', !buildExplain('SELECT 1; SELECT 2').ok)

  console.log('--- coerceNumeric: node-postgres hands numerics back as STRINGS ---')
  eq('a number is itself', coerceNumeric(33), 33)
  eq('a numeric string is parsed', coerceNumeric('33.0'), 33)
  eq('a negative numeric string is parsed', coerceNumeric('-4.5'), -4.5)
  eq('exponent notation is parsed', coerceNumeric('1e3'), 1000)
  eq('a leading-dot decimal is parsed', coerceNumeric('.5'), 0.5)
  eq('zero is a value, not an absence', coerceNumeric(0), 0)
  eq("'0' is a value too", coerceNumeric('0'), 0)
  eq('EMPTY STRING IS NOT ZERO', coerceNumeric(''), null)
  eq('null is not zero', coerceNumeric(null), null)
  eq('undefined is not zero', coerceNumeric(undefined), null)
  eq("'33 rows' is prose, not 33", coerceNumeric('33 rows'), null)
  eq('NaN is null', coerceNumeric(NaN), null)
  eq('Infinity is null', coerceNumeric(Infinity), null)
  eq('a bigint is accepted', coerceNumeric(BigInt(7)), 7)

  console.log('--- deriveVerdict: EVERY BOUNDARY, including exactly 1% and reported=0 ---')
  eq('no computed value -> CANNOT_VALIDATE', deriveVerdict(null, 34).verdict, 'CANNOT_VALIDATE')
  eq('no reported value -> CANNOT_VALIDATE', deriveVerdict(33, null).verdict, 'CANNOT_VALIDATE')
  check('  and the basis says why a comparative verdict is unavailable',
    /RELATIONSHIP/.test(deriveVerdict(33, null).basis))
  check('  and warns against passing the computed number back as reported',
    /agree with itself/.test(deriveVerdict(33, null).basis))
  eq('  the delta is null when there is nothing to compare', deriveVerdict(33, null).delta, null)
  eq('equal values -> NOT_REPRODUCED (equal cannot be CONFIRMED)',
    deriveVerdict(33, 33).verdict, 'NOT_REPRODUCED')
  eq('  including 0 vs 0', deriveVerdict(0, 0).verdict, 'NOT_REPRODUCED')
  eq('  and a numeric string vs a number', deriveVerdict('33.0', 33).verdict, 'NOT_REPRODUCED')
  eq('2.94% apart -> CONFIRMED', deriveVerdict(33, 34).verdict, 'CONFIRMED')
  eq('EXACTLY 1% -> NOT_REPRODUCED (the band is inclusive at 1%)',
    deriveVerdict(101, 100).verdict, 'NOT_REPRODUCED')
  eq('  and the other side of exactly 1%', deriveVerdict(99, 100).verdict, 'NOT_REPRODUCED')
  eq('just over 1% -> CONFIRMED', deriveVerdict(101.5, 100).verdict, 'CONFIRMED')
  eq('just under 1% -> NOT_REPRODUCED', deriveVerdict(100.5, 100).verdict, 'NOT_REPRODUCED')
  check('  and the band is NAMED in the artifact as defensible either way',
    /BOTH READINGS ARE DEFENSIBLE/.test(deriveVerdict(100.5, 100).basis))
  eq('reported 0 with a non-zero computed -> CONFIRMED', deriveVerdict(5, 0).verdict, 'CONFIRMED')
  eq('  the relative delta is null, NOT Infinity (Infinity does not survive JSON)',
    deriveVerdict(5, 0).delta.relative, null)
  check('  and the reason is recorded',
    /undefined rather than infinite/.test(deriveVerdict(5, 0).delta.relativeUndefinedReason))
  eq('  the absolute delta carries the comparison', deriveVerdict(5, 0).delta.absolute, 5)
  eq('computed 0 against a reported 34 -> CONFIRMED', deriveVerdict(0, 34).verdict, 'CONFIRMED')
  eq('a negative pair compares by magnitude', deriveVerdict(-33, -34).verdict, 'CONFIRMED')
  check('every delta survives JSON.stringify without becoming null by accident',
    [[33, 34], [101, 100], [5, 0], [0, 0]].every(([c, r]) => {
      const d = deriveVerdict(c, r).delta
      const round = JSON.parse(JSON.stringify(d))
      return round.absolute === d.absolute && round.relative === d.relative
    }))

  console.log('--- the verdict AGREES WITH validateValidatorOutput()\'s two boundary rules ---')
  // Restated here as the two rules rather than by importing the workflow (a workflow script is not
  // importable - it runs under the harness). The rules: equal values cannot be CONFIRMED, and a
  // relative delta > 1% cannot be NOT_REPRODUCED. Every pair below is checked against both.
  const pairs = [[33, 33], [33, 34], [101, 100], [99, 100], [100.5, 100], [101.5, 100],
    [5, 0], [0, 0], [0, 34], [-33, -34], [1e6, 1e6 + 1]]
  const disagreements = pairs.filter(([c, r]) => {
    const v = deriveVerdict(c, r).verdict
    const absolute = Math.abs(c - r)
    const relative = r === 0 ? (absolute === 0 ? 0 : Infinity) : absolute / Math.abs(r)
    if (v === 'CONFIRMED' && absolute === 0) return true
    if (v === 'NOT_REPRODUCED' && relative > 0.01) return true
    return false
  })
  eq('no derived verdict violates either rule', disagreements.length, 0)
  check('  and the pair table is not empty', pairs.length >= 10)
  eq('a computed value with no reported one is never comparative',
    deriveVerdict(33, undefined).verdict, 'CANNOT_VALIDATE')

  console.log('--- decideOutcome: precedence ---')
  eq('a harness fault beats everything',
    decideOutcome({resolverError: true, absentCount: 1, deniedCount: 1, queryOutcome: OUTCOME.COMPUTED}),
    OUTCOME.RESOLVER_ERROR)
  eq('an absent relation beats a denied one',
    decideOutcome({absentCount: 1, deniedCount: 1}), OUTCOME.NOT_FOUND)
  eq('a denied relation beats the query result',
    decideOutcome({deniedCount: 1, queryOutcome: OUTCOME.COMPUTED}), OUTCOME.BLOCKED)
  eq('otherwise the query outcome stands',
    decideOutcome({queryOutcome: OUTCOME.COMPUTED}), OUTCOME.COMPUTED)
  eq('an empty result stands as its own outcome',
    decideOutcome({queryOutcome: OUTCOME.EMPTY_RESULT}), OUTCOME.EMPTY_RESULT)
  eq('nothing ran at all is a harness fault, never a value',
    decideOutcome({}), OUTCOME.RESOLVER_ERROR)

  console.log('--- classifyResultShape: no column is ever guessed ---')
  const f = (...names) => names.map(n => ({name: n}))
  const s1 = classifyResultShape([{avg: '33.0'}], f('avg'))
  eq('one row one numeric column -> COMPUTED', s1.outcome, OUTCOME.COMPUTED)
  eq('  and the value is parsed', s1.value, 33)
  eq('a computed ZERO is COMPUTED, not empty', classifyResultShape([{n: 0}], f('n')).outcome, OUTCOME.COMPUTED)
  eq('  and its value is 0', classifyResultShape([{n: 0}], f('n')).value, 0)
  eq('zero rows -> EMPTY_RESULT', classifyResultShape([], f('n')).outcome, OUTCOME.EMPTY_RESULT)
  check('  and it says it is not a computed zero',
    /NOT a computed zero/i.test(classifyResultShape([], f('n')).note))
  eq('a single NULL -> EMPTY_RESULT', classifyResultShape([{n: null}], f('n')).outcome, OUTCOME.EMPTY_RESULT)
  check('  and it explains that an aggregate over nothing is NULL, not 0',
    /RETURNS NULL, NOT 0/.test(classifyResultShape([{n: null}], f('n')).note))
  eq('two rows -> SHAPE_UNEXPECTED',
    classifyResultShape([{n: 1}, {n: 2}], f('n')).outcome, OUTCOME.SHAPE_UNEXPECTED)
  eq('two columns -> SHAPE_UNEXPECTED',
    classifyResultShape([{a: 1, b: 2}], f('a', 'b')).outcome, OUTCOME.SHAPE_UNEXPECTED)
  check('  and no column is picked',
    classifyResultShape([{a: 1, b: 2}], f('a', 'b')).value === null)
  check('  and it names the columns so the caller can narrow the SQL',
    /a, b/.test(classifyResultShape([{a: 1, b: 2}], f('a', 'b')).note))
  eq('a non-numeric single column -> SHAPE_UNEXPECTED',
    classifyResultShape([{s: 'ok'}], f('s')).outcome, OUTCOME.SHAPE_UNEXPECTED)

  console.log('--- the artifact path is DERIVED from --out, and the metric name is sanitised ---')
  const ap = artifactPathFor(path.join('x', 'y', 'state', '2026', 'validation-avg_fte.json'), 'avg_fte')
  check('a path is derived', ap.ok)
  eq('  the leaf is computed-<metric>.json', ap.leaf, 'computed-avg_fte.json')
  eq('  and it sits BESIDE the --out file, in the same directory',
    path.resolve(ap.dir),
    path.resolve(path.dirname(path.join('x', 'y', 'state', '2026', 'validation-avg_fte.json'))))
  eq('the leaf matches the pattern guard-write.ps1 refuses to every agent',
    /^computed-.*\.json$/.test(ap.leaf), true)
  // THE PAIRING WITH PHASE 2. rca-phase2-validation.js names the agent's artifact with the same
  // expression; if the two stems ever differ, a gate cannot pair the script's file with the
  // agent's for the same metric.
  const phase2Stem = (m) => m.replace(/[^A-Za-z0-9._-]+/g, '_').slice(0, 60)
  for (const m of ['avg_fte', 'total hours', 'a/b ratio %', 'weird!!name', 'x'.repeat(80)]) {
    eq(`  stem matches phase 2's for ${JSON.stringify(m.slice(0, 20))}`,
      sanitiseMetricName(m), phase2Stem(m))
  }
  eq('spaces become underscores', sanitiseMetricName('total hours'), 'total_hours')
  eq('a run of punctuation collapses to ONE underscore', sanitiseMetricName('a///b'), 'a_b')
  eq('dots, dashes and underscores survive', sanitiseMetricName('a.b-c_d'), 'a.b-c_d')
  eq('the stem is capped at 60 characters', sanitiseMetricName('x'.repeat(200)).length, 60)
  check('an all-punctuation metric name is REFUSED, not silently collided',
    !artifactPathFor('/a/b/validation-x.json', '///').ok)
  check('an empty metric name is refused', !artifactPathFor('/a/b/validation-x.json', '').ok)

  console.log('--- isInside: the artifact may not land outside the repo ---')
  const root = path.resolve('/repo')
  check('a child is inside', isInside(root, path.join(root, 'a', 'b.json')))
  check('the root itself counts as inside', isInside(root, root))
  check('a sibling with a shared prefix is NOT inside', !isInside(root, path.resolve('/repo-other/a')))
  check('a parent is not inside', !isInside(root, path.resolve('/')))
  check('.. escaping is resolved before comparing',
    !isInside(root, path.join(root, '..', 'elsewhere', 'x.json')))
  {
    const os = require('os')
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'vm-inside-'))
    try {
      const inner = path.join(tmp, 'repo')
      const outer = path.join(tmp, 'outside')
      fs.mkdirSync(inner)
      fs.mkdirSync(outer)
      fs.symlinkSync(outer, path.join(inner, 'link'))
      check('a symlink inside the repo that points outside is NOT inside',
        !isInside(inner, path.join(inner, 'link', 'x.json')))
      check('  while a real child still is', isInside(inner, path.join(inner, 'state', 'x.json')))
    } finally {
      fs.rmSync(tmp, {recursive: true, force: true})
    }
  }

  console.log('--- classifyPgError: the timeout rule and the three data states ---')
  eq('57014 query_canceled -> RESOLVER_ERROR', classifyPgError({code: '57014'}), OUTCOME.RESOLVER_ERROR)
  check('  and NOT blocked or absent',
    classifyPgError({code: '57014'}) !== OUTCOME.BLOCKED &&
    classifyPgError({code: '57014'}) !== OUTCOME.NOT_FOUND)
  eq('client query_timeout -> RESOLVER_ERROR',
    classifyPgError({message: 'Query read timeout'}), OUTCOME.RESOLVER_ERROR)
  eq('ETIMEDOUT -> RESOLVER_ERROR', classifyPgError({code: 'ETIMEDOUT'}), OUTCOME.RESOLVER_ERROR)
  eq('42501 -> BLOCKED', classifyPgError({code: '42501'}), OUTCOME.BLOCKED)
  eq('42P01 -> NOT_FOUND', classifyPgError({code: '42P01'}), OUTCOME.NOT_FOUND)
  eq('3F000 -> NOT_FOUND', classifyPgError({code: '3F000'}), OUTCOME.NOT_FOUND)
  eq('28P01 auth -> RESOLVER_ERROR', classifyPgError({code: '28P01'}), OUTCOME.RESOLVER_ERROR)
  eq('an unknown SQLSTATE -> RESOLVER_ERROR', classifyPgError({code: 'XX000'}), OUTCOME.RESOLVER_ERROR)
  eq('no error at all -> RESOLVER_ERROR', classifyPgError(null), OUTCOME.RESOLVER_ERROR)
  check('42P01 is a missing catalog relation', isMissingCatalogRelation({code: '42P01'}))
  check('42501 is NOT a missing relation', !isMissingCatalogRelation({code: '42501'}))

  console.log('--- engineFromVersion / relkindToKind / trimPadded ---')
  eq('a Redshift banner', engineFromVersion('PostgreSQL 8.0.2 ... Redshift 1.0.384821'), 'redshift')
  eq('a plain Postgres banner', engineFromVersion('PostgreSQL 14.10 on x86_64'), 'postgres')
  eq('an empty version is null, not a guess', engineFromVersion(''), null)
  eq("relkind 'v'", relkindToKind('v'), 'view')
  eq("relkind 'm'", relkindToKind('m'), 'matview')
  eq("relkind 'r'", relkindToKind('r'), 'table')
  eq('an unknown relkind is null, not guessed', relkindToKind('z'), null)
  eq('trailing CHAR padding is trimmed', trimPadded('mv_foo    '), 'mv_foo')
  eq('a non-string passes through', trimPadded(42), 42)

  console.log('--- finish(): the contract phase 2 enforces is satisfied by construction ---')
  // A non-COMPUTED outcome MUST come out as method=blocked + CANNOT_VALIDATE + a non-empty
  // blockers[], because that is the only shape validateValidatorOutput() accepts without a number.
  for (const o of outs.filter(x => x !== OUTCOME.COMPUTED)) {
    const r = finish(
      {findings: [], blockers: [], reported: 34, computed: 99, method: 'direct', verdict: 'CONFIRMED'},
      Date.now(),
      o === OUTCOME.RESOLVER_ERROR ? {resolverError: true}
        : o === OUTCOME.NOT_FOUND ? {absentCount: 1}
          : o === OUTCOME.BLOCKED ? {deniedCount: 1}
            : {queryOutcome: o}
    )
    eq(`  ${o} -> method=blocked`, r.method, 'blocked')
    eq(`  ${o} -> verdict=CANNOT_VALIDATE`, r.verdict, 'CANNOT_VALIDATE')
    eq(`  ${o} -> computed forced to null`, r.computed, null)
    check(`  ${o} -> a non-empty blockers[]`, r.blockers.length > 0)
    check(`  ${o} -> a non-empty findings[]`, r.findings.length > 0)
    check(`  ${o} -> blockers[] is non-empty strings`,
      r.blockers.every(b => typeof b === 'string' && b.length > 0))
  }
  const okFinish = finish(
    {findings: ['x'], blockers: [], reported: 34, computed: 33, method: 'direct', verdict: 'CONFIRMED'},
    Date.now(), {queryOutcome: OUTCOME.COMPUTED})
  eq('a COMPUTED outcome keeps method=direct', okFinish.method, 'direct')
  eq('  and keeps its number', okFinish.computed, 33)
  eq('  and its verdict is not overwritten', okFinish.verdict, 'CONFIRMED')
  check('  and an elapsed time is recorded', typeof okFinish.elapsedMs === 'number')

  console.log('--- there is NO SQL FINGERPRINT in this file, deliberately ---')
  // The one property a future "helpful" addition would break. _RcaSqlLedger.ps1 owns the single
  // normaliser; a second one in JavaScript is the drift its header warns about.
  const selfSource = fs.readFileSync(__filename, 'utf8')
  check('no fingerprint/normalise/sha helper is defined here',
    !/function\s+\w*(fingerprint|normalis|normaliz)\w*\s*\(/i.test(selfSource))
  check('no hashing module is required', !/require\(['"](crypto|node:crypto)['"]\)/.test(selfSource))
  check('and the header says why, so nobody adds one back',
    /_RcaSqlLedger\.ps1/.test(selfSource) && /VERBATIM/.test(selfSource))

  console.log('--- MEASURED_FACTS cite where they were measured ---')
  check('at least four facts recorded', MEASURED_FACTS.length >= 4)
  check('every fact names the file that measured it',
    MEASURED_FACTS.every(m => typeof m.source === 'string' && m.source.length > 10))
  check('every fact is dated', MEASURED_FACTS.every(m => /^\d{4}-\d{2}-\d{2}$/.test(m.measuredOn)))
  check('every fact states a consequence for this script',
    MEASURED_FACTS.every(m => typeof m.consequence === 'string' && m.consequence.length > 40))
  check('the information_schema fact is present, since the whole existence check turns on it',
    MEASURED_FACTS.some(m => m.id === 'information-schema-is-privilege-filtered'))
  check('the Redshift capability fact is present, since the MV branch turns on it',
    MEASURED_FACTS.some(m => /redshift/.test(m.id) && /stv_mv_info/.test(m.fact)))

  console.log('--- parseArgv ---')
  const a1 = parseArgv(['--metric', 'avg_fte', '--out', 'o.json', '--warehouse', 'postgres',
    '--sql', 'SELECT 1 FROM s.t', '--reported', '34.5', '--window-start', '2026-07-01',
    '--window-end', '2026-07-31', '--pretty'])
  eq('  metric', a1.metric, 'avg_fte')
  eq('  out', a1.out, 'o.json')
  eq('  warehouse', a1.warehouse, 'postgres')
  eq('  sql', a1.sql, 'SELECT 1 FROM s.t')
  eq('  reported', a1.reported, '34.5')
  eq('  windowStart', a1.windowStart, '2026-07-01')
  eq('  windowEnd', a1.windowEnd, '2026-07-31')
  eq('  pretty', a1.pretty, true)
  eq('  the default timeout is applied', a1.timeoutMs, DEFAULT_TIMEOUT_MS)
  const a2 = parseArgv(['--metric=avg_fte', '--sql=SELECT a = 1 FROM s.t'])
  eq('--flag=value form works', a2.metric, 'avg_fte')
  eq('  and only the FIRST = is the separator', a2.sql, 'SELECT a = 1 FROM s.t')
  check('an unknown flag is captured, not ignored', !!parseArgv(['--nope']).unknown)
  eq('--selftest is recognised', parseArgv(['--selftest']).selftest, true)
  eq('--findings is recognised', parseArgv(['--findings']).findings, true)
  eq('--help is recognised', parseArgv(['--help']).help, true)
  eq('-h is recognised', parseArgv(['-h']).help, true)
  eq('--sql-file is recognised', parseArgv(['--sql-file', 'q.sql']).sqlFile, 'q.sql')
  eq('--timeout-ms is a number', parseArgv(['--timeout-ms', '5000']).timeoutMs, 5000)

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
  const STRINGS = {
    '--metric': 'metric',
    '--out': 'out',
    '--sql': 'sql',
    '--sql-file': 'sqlFile',
    '--warehouse': 'warehouse',
    '--reported': 'reported',
    '--window-start': 'windowStart',
    '--window-end': 'windowEnd'
  }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a === '--selftest') { out.selftest = true; continue }
    if (a === '--findings') { out.findings = true; continue }
    if (a === '--pretty') { out.pretty = true; continue }
    if (a === '--help' || a === '-h') { out.help = true; continue }
    if (a === '--timeout-ms') { out.timeoutMs = Number(argv[++i]); continue }
    if (a.startsWith('--timeout-ms=')) { out.timeoutMs = Number(a.slice(13)); continue }
    if (STRINGS[a]) { out[STRINGS[a]] = argv[++i]; continue }
    // --flag=value, split on the FIRST '=' only: a SQL statement is full of them.
    const eq = a.indexOf('=')
    if (a.startsWith('--') && eq > 2 && STRINGS[a.slice(0, eq)]) {
      out[STRINGS[a.slice(0, eq)]] = a.slice(eq + 1)
      continue
    }
    out.unknown = (out.unknown || []).concat(a)
  }
  return out
}

function emit (obj, pretty) {
  console.log(JSON.stringify(obj, null, pretty ? 2 : 0))
}

async function main () {
  const opts = parseArgv(process.argv.slice(2))

  if (opts.help) {
    console.log(fs.readFileSync(__filename, 'utf8').split('*/')[0])
    return 0
  }
  if (opts.selftest) return selftest()
  if (opts.findings) { console.log(JSON.stringify(MEASURED_FACTS, null, 2)); return 0 }

  /**
   * A refusal, as the SAME SHAPE the successful path emits.
   *
   * NOT a thrown stack and NOT a bare message: the caller is an agent relaying this into a workflow
   * that classifies on `outcome`, so a crash would be read as a finding about the metric. And NO
   * ARTIFACT IS WRITTEN from here - a refusal computed nothing, and a computed-*.json is a record of
   * a measurement. Leaving no file is how a downstream gate can tell "this never ran" from "this
   * ran and found nothing".
   */
  const bad = (msg) => {
    emit({
      schemaVersion: SCHEMA_VERSION,
      producer: PRODUCER,
      producerPath: PRODUCER_PATH,
      generatedAtUtc: new Date().toISOString(),
      metric: opts.metric || null,
      warehouse: opts.warehouse || null,
      query: opts.sql || null,
      method: 'blocked',
      outcome: OUTCOME.RESOLVER_ERROR,
      outcomeMeaning: OUTCOME_MEANING[OUTCOME.RESOLVER_ERROR],
      computed: null,
      reported: null,
      delta: null,
      verdict: 'CANNOT_VALIDATE',
      verdictBasis:
        'nothing was computed: this invocation was refused before any query ran, so there is no ' +
        'value and no comparison.',
      objects: [],
      findings: [`No value was computed. ${redact(msg)}`],
      blockers: [`RESOLVER_ERROR: ${redact(msg)}`],
      diagnostics: [],
      error: redact(msg),
      artifactPath: null,
      artifactWritten: false,
      artifactNote:
        'NO ARTIFACT WAS WRITTEN. A computed-*.json records a measurement, and this invocation ' +
        'measured nothing - the absence of the file is the honest signal.'
    }, opts.pretty)
    return EXIT_CODE[OUTCOME.RESOLVER_ERROR]
  }

  // ---- ARGUMENTS ---------------------------------------------------------------------------
  if (opts.unknown) return bad(`unrecognised argument(s): ${opts.unknown.join(', ')}`)
  if (!opts.metric) return bad('--metric <name> is required: it names the artifact and is how a gate attributes it.')
  if (!opts.out) {
    return bad(
      '--out <path> is required. Its DIRECTORY is where the computed-<metric>.json artifact is ' +
      'written; the artifact path is deliberately not its own argument.'
    )
  }
  if (!opts.warehouse) {
    return bad(
      '--warehouse <postgres|redshift> is required. There is NO DEFAULT: guessing queries the ' +
      'wrong server, and the wrong server answers with an empty result or an error, neither of ' +
      'which is a finding about the metric.'
    )
  }
  if (opts.sql && opts.sqlFile) {
    return bad('--sql and --sql-file are mutually exclusive - pass exactly one, so the artifact records one statement.')
  }
  if (!Number.isFinite(opts.timeoutMs) || opts.timeoutMs <= 0) {
    return bad(`--timeout-ms must be a positive number, got ${opts.timeoutMs}`)
  }

  let sql = opts.sql
  let sqlSource = '--sql'
  if (opts.sqlFile) {
    try {
      sql = fs.readFileSync(opts.sqlFile, 'utf8')
      sqlSource = `--sql-file ${opts.sqlFile}`
    } catch (e) {
      return bad(`could not read --sql-file ${opts.sqlFile}: ${e.message}`)
    }
  }
  if (!sql) return bad('one of --sql <text> or --sql-file <path> is required.')

  let reported = null
  if (opts.reported !== undefined && opts.reported !== null && String(opts.reported).trim() !== '') {
    reported = coerceNumeric(opts.reported)
    if (reported === null) {
      return bad(
        `--reported '${opts.reported}' is not a number. It is the value the ticket CLAIMED, and a ` +
        `verdict is derived by comparing it - so a value that cannot be compared is refused rather ` +
        `than dropped, which would silently turn a comparative validation into CANNOT_VALIDATE.`
      )
    }
  }

  // ---- THE ARTIFACT PATH, DERIVED --------------------------------------------------------
  const ap = artifactPathFor(opts.out, opts.metric)
  if (!ap.ok) return bad(ap.error)
  const repoRoot = findRepoRoot()
  if (!isInside(repoRoot, ap.path)) {
    // THIS WRITE IS NOT A TOOL CALL, so guard-write.ps1 never sees it - which is what makes the
    // artifact authentic and also means the only boundary left on this path is the one this
    // script imposes. Every writable prefix guard-write composes sits under the repo root, and the
    // two out-of-repo subtrees it can ever admit are refused to any caller carrying an agent_type,
    // so no agent's write lands outside the repo; this keeps the same line for the one channel
    // guard-write cannot police.
    return bad(
      `the derived artifact path ${ap.path} resolves OUTSIDE the repo root ${repoRoot}. This ` +
      `script's write is a child-process write that guard-write.ps1 cannot see, so this is the ` +
      `only place that boundary can be held. Pass an --out inside the run's state directory.`
    )
  }

  // ---- READ-ONLY DISCIPLINE, BEFORE A CONNECTION EXISTS -----------------------------------
  //
  // Both checks, in the same place and for the same reason fetch_object_ddl.js runs its one here:
  // after argument validation, before any credential is read or client constructed, so a violation
  // cannot reach the server even in principle. This is the pipeline's second SQL channel and
  // guard-postgres.ps1 cannot see it.
  const internal = internalReadOnlyViolations()
  if (internal.length > 0) {
    return bad(
      'this validator refuses to run: its OWN SQL is no longer provably read-only, and no other ' +
      'guard inspects this channel. Violations: ' + internal.join('; ')
    )
  }
  const callerViolations = callerSqlViolations(sql)
  if (callerViolations.length > 0) {
    return bad(
      'the supplied SQL is refused: this script runs one read-only metric statement and nothing ' +
      'else, and no guard inspects this channel. Violations: ' + callerViolations.join('; ')
    )
  }

  const {relations, unverified} = extractRelations(sql)

  // ---- CREDENTIALS ------------------------------------------------------------------------
  const cred = loadDsn(opts.warehouse)
  if (!cred.ok) return bad(cred.error)

  let Client
  try {
    Client = require('pg').Client
  } catch (e) {
    return bad(
      "node package 'pg' is not installed. Run: npm install pg " +
      `(${e.message})`
    )
  }

  // THE WALL-CLOCK BACKSTOP. query_timeout covers one slow statement and connectionTimeoutMillis
  // covers a slow handshake; this covers everything else, including a hang between them. The
  // deadline is a fixed multiple of the per-statement timeout and can be tighter than the sum of
  // the statements a run issues, since typical runs rarely trigger all probes.
  const deadlineMs = opts.timeoutMs * 3 + 10000
  let timer
  const deadline = new Promise(resolve => {
    timer = setTimeout(() => resolve({
      schemaVersion: SCHEMA_VERSION,
      producer: PRODUCER,
      producerPath: PRODUCER_PATH,
      generatedAtUtc: new Date().toISOString(),
      metric: opts.metric,
      metricSanitised: ap.stem,
      warehouse: cred.warehouse,
      warehouseSource: cred.warehouseSource,
      query: sql,
      querySource: sqlSource,
      method: 'blocked',
      outcome: OUTCOME.RESOLVER_ERROR,
      outcomeMeaning: OUTCOME_MEANING[OUTCOME.RESOLVER_ERROR],
      computed: null,
      reported,
      delta: null,
      verdict: 'CANNOT_VALIDATE',
      verdictBasis: 'nothing was computed: the run exceeded its wall-clock deadline.',
      window: {start: opts.windowStart || null, end: opts.windowEnd || null},
      objects: [],
      unverifiedRelations: unverified,
      timedOut: true,
      timeoutReason: `wall-clock deadline of ${deadlineMs}ms`,
      error:
        `the whole validation exceeded the ${deadlineMs}ms wall-clock deadline. THIS IS A ` +
        `RESOLVER_ERROR AND NOT A RESULT: nothing was learned about the metric, so it must not be ` +
        `reported as a finding about the data.`,
      findings: [
        'No value was computed: the run exceeded its wall-clock deadline. A timeout says nothing ' +
        'about the metric.'
      ],
      blockers: [`RESOLVER_ERROR: the run exceeded its ${deadlineMs}ms wall-clock deadline.`],
      diagnostics: [{probe: 'wall-clock', status: 'timeout', deadlineMs}],
      elapsedMs: null,
      artifactPath: ap.path,
      artifactWritten: false
    }), deadlineMs)
  })

  const work = validateMetric({
    metric: opts.metric,
    sql,
    sqlSource,
    relations,
    unverifiedRelations: unverified,
    reported,
    windowStart: opts.windowStart,
    windowEnd: opts.windowEnd,
    warehouse: cred.warehouse,
    warehouseSource: cred.warehouseSource,
    dsn: cred.dsn,
    timeoutMs: opts.timeoutMs,
    artifactPath: ap.path,
    Client
  })

  const result = await Promise.race([work, deadline])
  clearTimeout(timer)
  result.credentialSource = cred.credentialSource
  result.registryPath = cred.registryPath

  // THE ARTIFACT IS THE EVIDENCE. Written before the emit so that whatever reaches stdout has
  // already been recorded somewhere an agent cannot author - and if the write failed, the emitted
  // object says so and the outcome becomes RESOLVER_ERROR.
  writeArtifact(result)

  // Emitted SO THE RELAY AND THE ARTIFACT CAN BE COMPARED. The same object, field for field; with
  // --pretty it is byte-identical to the file's contents apart from the file's trailing newline.
  emit(result, opts.pretty)
  return EXIT_CODE[result.outcome]
}

module.exports = {
  OUTCOME,
  OUTCOME_MEANING,
  EXIT_CODE,
  OBJECT_STATE,
  QUERIES,
  MEASURED_FACTS,
  SCHEMA_VERSION,
  PRODUCER,
  redact,
  sanitiseMetricName,
  artifactPathFor,
  isInside,
  classifyPgError,
  isMissingCatalogRelation,
  engineFromVersion,
  relkindToKind,
  trimPadded,
  scanSql,
  stripSqlNoise,
  callerSqlViolations,
  internalReadOnlyViolations,
  extractRelations,
  renderRelation,
  buildNonEmptyProbe,
  buildExplain,
  coerceNumeric,
  deriveVerdict,
  decideOutcome,
  classifyResultShape,
  loadDsn,
  findRepoRoot,
  validateMetric,
  finish,
  writeArtifact,
  selftest,
  parseArgv,
  main
}

if (require.main === module) {
  main()
    .then(code => process.exit(code))
    .catch(e => {
      // Nothing should reach here; if it does it is a harness fault, reported as one rather than
      // as a stack trace an agent would relay into a workflow that classifies on `outcome`.
      console.log(JSON.stringify({
        schemaVersion: SCHEMA_VERSION,
        producer: PRODUCER,
        method: 'blocked',
        outcome: OUTCOME.RESOLVER_ERROR,
        outcomeMeaning: OUTCOME_MEANING[OUTCOME.RESOLVER_ERROR],
        computed: null,
        verdict: 'CANNOT_VALIDATE',
        findings: ['No value was computed: this script failed unexpectedly.'],
        blockers: ['RESOLVER_ERROR: unexpected failure'],
        error: redact(e && e.stack ? e.stack : String(e)),
        artifactWritten: false
      }))
      process.exit(EXIT_CODE[OUTCOME.RESOLVER_ERROR])
    })
}
