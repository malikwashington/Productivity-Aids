# SQL Migrate

Versioned SQL migrations with Flyway-compatible file names, a checksummed history table, and an
offline CI check.

**Technology:** Python 3.9+ standard library (sqlite3 built in). A DB-API driver only for
`adapter: dbapi`, or the engine's own CLI (`psql`, `sqlcmd`, `snowsql`, `dbsqlcli`) for `adapter: cli`.

## Why

Answers *"which schema changes has this database had, which are still to run, and has anyone edited
one that already ran?"*. Hand-run DDL scripts drift: dev gets the fixed version, prod gets the
original, and nobody can say which. Here every change is a numbered file. The database records each
one it ran, with the sha256 of exactly what ran. `verify` needs no database at all, so it can gate a
pull request in CI before anything reaches an environment.

The checksum is taken over report-pin `text`-normalised SQL: comments are stripped, whitespace is
collapsed and the trailing `;` is dropped. A reformat is not drift. A changed literal, column or
join is.

## Usage

```bash
# CI, offline: names, gaps, duplicates, risk:high without an undo
python sql_migrate.py verify --migrations migrations

# CI, against an exported history: also edited-after-apply and out-of-order migrations
python sql_migrate.py verify --migrations migrations --history-json prod_schema_history.json

# what would run (no writes)
python sql_migrate.py plan  --config sql-migrate.json --target dev

# preview, then apply
python sql_migrate.py apply --config sql-migrate.json --target dev
python sql_migrate.py apply --config sql-migrate.json --target dev --apply
python sql_migrate.py apply --config sql-migrate.json --target prod --apply --confirm prod

# an existing database: mark V1..V4 as already present
python sql_migrate.py baseline --config sql-migrate.json --target prod --version 4 --apply --confirm prod

# after a failed run or an approved edit: an attributed re-record
python sql_migrate.py repair --config sql-migrate.json --target dev --by <name> --reason "<why>" --apply

# quick local loop on the built-in adapter
python sql_migrate.py apply --migrations migrations --sqlite local.db --apply
```

### Inputs

| Flag | Meaning |
|---|---|
| `--config` | targets, `history_table` (default `schema_history`), `migrations_dir`. Copy `sql-migrate.example.json`. Connection values are `env:NAME` references. |
| `--migrations` | migrations folder, searched recursively (overrides the config) |
| `--target` / `--sqlite` | a configured target, or a sqlite file as an ad hoc target |
| `--dialect` | `sqlite` `postgres` `redshift` `snowflake` `databricks` `sqlserver`. Selects the vendor folder. |
| `--history-json` | history rows as JSON for offline `verify` / `plan`. For a `cli` target this is the ledger. |
| `--apply` / `--confirm <target>` | write; protected targets also need their own name confirmed |
| `--by` / `--reason` | attribution; both are required for `repair` |
| `--out-of-order` | let `apply` run a pending migration older than the latest applied one |

File names:

| File | Meaning |
|---|---|
| `V0001__create_account.sql` | versioned; runs once, in numeric version order (`V1_1` = `V1.1`) |
| `U0001__create_account.sql` | undo for V0001. Required when V0001 says `-- risk: high`. Never run automatically. |
| `R__refresh_views.sql` | repeatable; re-applied, after the versioned ones, whenever its checksum changes |
| `-- split: none` | directive: send the whole file as one statement (procedures, triggers) |

Adapters:

| `adapter` | How it runs | History read from |
|---|---|---|
| `sqlite` | built-in `sqlite3`, explicit `BEGIN` so DDL rolls back | the history table |
| `dbapi` | any DB-API driver named in `driver`, imported only when used; paramstyle from the driver | the history table |
| `cli` | `argv` template from the target or `<dialect>/cli.json`. `{file}` is the script; other `{name}`s come from `vars`, which may be `env:` references. | the JSON ledger (`history_json`), which is updated on every write. The history table is written as well. |

## Output

Stdout lines: `ERROR <check> ...`, `WARN ...`, `PENDING ...`, `APPLIED ...`, `FAILED ...`,
`PREVIEW ...`, `RESULT ...`.

History table (`<dialect>/history.sql`): `installed_rank, version, description, type (V | R | B),
script, checksum, applied_by, applied_at (UTC), execution_ms, success, note`. `success` is `1` for
applied, `0` for failed (this blocks `apply` until it is repaired), and `2` for a failure cleared
by `repair`.

`verify` errors are: `duplicate`, `gap`, `risk_no_undo`, `changed`, `missing_file`, `failed`,
`out_of_order`. `apply` refuses to run while any of them stands.

Exit codes: 0 for clean, nothing to do, or a preview; 1 for verify findings or a failed migration;
2 for bad input or config, a missing `--confirm`, a missing driver, or a missing ledger; 3 for state
needs repair: the statements were committed but no history row could be written. `apply` prints
`APPLIED BUT UNRECORDED: <version> - run 'sql_migrate.py mark-applied --version <version> --apply' after
checking the schema` and stops. A migration that committed only some statements and has no history row
also exits 3, with `PARTLY APPLIED, NO HISTORY ROW`: repair the schema by hand before applying again.
`mark-applied --version <v>` previews by default; with `--apply` it writes one applied history row (and the
cli ledger entry) for a migration file that has none. It exits 2 if the version has no file or is already
recorded as applied. A history-write failure on an engine with transactional DDL rolls the
migration back and exits 1, with a `history write failed` message instead of a statement number; fix the
history table, then apply again.
Exit 3 is outside the kit's 0/1/2 convention on purpose, so it cannot be read as a finding.

## Notes

- **Transactional DDL** varies by engine; see each vendor README. On postgres, redshift, sqlserver
  and sqlite, a migration and its history row commit together. Snowflake and databricks
  auto-commit DDL, and databricks has no multi-statement transactions at all. There, a failure
  leaves the earlier statements applied, so `verify --dialect databricks|snowflake` warns on any
  `CREATE` without `IF NOT EXISTS` / `OR REPLACE` and on any `DROP` without `IF EXISTS`.
- **Never edit an applied file.** Add a new version instead. When an edit was deliberate and
  approved, record it with `repair --by --reason`, which keeps the old and new checksums in `note`.
- After a failure: fix the file, run `repair` (it clears the failed row with an attributed note),
  then run `apply` again.
- `catalog-diff --draft-migration` writes a `V<next>__...sql` draft. Review it, drop it into
  `migrations/`, and `verify` picks it up.
- `-- risk:` and other comments do not affect the checksum, because comments are stripped before
  hashing.
- `cli` mode fails closed without a ledger. Export the history table to JSON first, or write `[]`
  for a database that has never been migrated. Without a ledger the runner would assume nothing
  has been applied.
- The statement splitter understands quotes, comments, `$$` bodies and (on sqlserver) `GO`. It does
  not understand `BEGIN ... END` blocks, so use `-- split: none` for those files.
- Comment stripping comes from the `sql-text` lib (`depends_on`), found by name through `_kitpath.py`. That file is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`): it is the registry bootstrap, so it cannot be loaded by name itself.
