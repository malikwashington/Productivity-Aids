# Load Patterns

Render idempotent load SQL (full refresh, watermark incremental, merge/upsert, CDC apply, SCD2) from one JSON spec, in the dialect of the target platform.

**Technology:** Python 3.9+ (standard library only); SQL for ANSI, sqlite, PostgreSQL, Redshift, Snowflake, Databricks; optional AWS Glue job

## Why

Answers *"what is the load SQL for this table, and is it safe to run twice?"*

Every load gets re-run: a retry after a timeout, a backfill, a batch that lands twice. A load that
is not idempotent turns each of those into a data incident. The usual causes are always the same:
a source with duplicate keys, a watermark taken from the clock instead of the data, an update that
rewrites unchanged rows, a CDC batch applied out of order, an SCD2 close without its open. This
renders the five patterns with those failure modes designed out, so a new table is a spec file and
not a fresh piece of hand-written SQL.

| Guarantee | How |
|---|---|
| a replay converges | the source is de-duplicated per key (latest by `order_column`, then `tiebreak_columns`); NULL keys are rejected and counted |
| unchanged rows are not rewritten | the update compares every non-key column null-safely (`IS DISTINCT FROM`, or the dialect's equivalent) |
| a failed run re-reads its window | the watermark is `MAX(target.<column>)`, written in the same transaction as the merge; `lookback` re-reads late arrivals |
| CDC is latest-wins | one event per key by `seq_column`; if the seq column is stored on the target, an older event never overwrites or deletes a newer row |
| SCD2 history is consistent | row hash over the tracked columns; close and open in **one** transaction; a stale replay (effective time not after the current version) is ignored |
| every run is accounted for | one `load_audit` row per run: rows read / inserted / updated / deleted / rejected |

## Usage

```bash
# render the load for a platform (preview: nothing is executed)
python load_patterns.py render --spec load-patterns.example.json --dialect snowflake --out load.sql

# the watermark and load_audit tables
python load_patterns.py ddl --dialect redshift

# dq-assert-style checks for the target (unique key; SCD2 no-overlap / one-current / unique-version)
python load_patterns.py checks --spec spec.json > checks.json

# try it locally against a sqlite file (prints the script unless --apply)
python load_patterns.py run --spec spec.json --db demo.sqlite --apply
python load_patterns.py checks --spec spec.json --db demo.sqlite      # exit 1 if a check returns rows
```

### Inputs

The spec (copy `load-patterns.example.json`):

| Key | Meaning |
|---|---|
| `pattern` | `full_refresh` \| `incremental` \| `merge` \| `cdc` \| `scd2` |
| `dialect` | default dialect; `--dialect` overrides |
| `source`, `target` | `table`, `schema.table` or `catalog.schema.table` (validated; no quoting tricks) |
| `columns` | target data columns (SCD2 metadata columns excluded) |
| `keys` | business key; required except for `full_refresh` (where keys turn on dedupe) |
| `order_column`, `tiebreak_columns` | which duplicate wins (descending). Make the tiebreak total, or a replay may pick a different duplicate |
| `watermark` | `column` (in `columns`), `lookback` (seconds or `30m`/`6h`/`2d`), `initial` |
| `cdc` | `op_column` (default `op`), `seq_column` (default `seq`), `delete_value` (default `D`). Put the seq column in `columns` to store it and get the newer-wins guard |
| `scd2` | `tracked` (default: all non-key columns), `effective_column` (default `order_column`), `valid_from`, `valid_to`, `is_current`, `hash_column`, `end_of_time` |
| `full_refresh.method` | `swap` (build `__new`, rename in a transaction), `replace` (DELETE/TRUNCATE + INSERT in a transaction), `overwrite` (Databricks) |
| `watermark_table`, `audit_table`, `job_name` | defaults `load_watermark`, `load_audit`, `load_<table>` |

### Dialects

| Dialect | Upsert | Full refresh default | Folder |
|---|---|---|---|
| `ansi` | `MERGE` | swap | root |
| `sqlite` | `INSERT ... ON CONFLICT` | replace | root (what the tests execute) |
| `postgres` | `INSERT ... ON CONFLICT`, `UPDATE ... FROM` | replace with transactional `TRUNCATE` | `postgres/` |
| `redshift` | staged `DELETE` + `INSERT` in one transaction | replace with `DELETE`, **never TRUNCATE** | `redshift/` |
| `snowflake` | `MERGE` | `ALTER TABLE ... SWAP WITH` | `snowflake/` |
| `databricks` | Delta `MERGE`; SCD2 as one MERGE | `INSERT OVERWRITE` | `databricks/` |

`aws/glue_load_job.py` is a Glue job (pattern of the glue-job-scaffold module's `job_template.py`) that
lands the source in a Redshift landing table and applies the rendered redshift script as postactions.

## Output

A script with a header naming pattern, dialect, job and run id plus the dialect's caveats, then:
stage (de-duplicated temp table / view) → `BEGIN` → audit row → apply → watermark update → `COMMIT` →
drop stage. `checks` prints `{"checks": [{"id", "table", "description", "sql", "expect": "zero_rows",
"severity"}]}`: a check passes when its query returns no rows.

Exit codes: 0 ok, 1 a check returned rows (`checks --db`), 2 bad spec or input.

## Notes

- **Redshift TRUNCATE commits implicitly.** Inside `BEGIN ... COMMIT` it ends the transaction on the
  spot, so a failure in the following INSERT leaves the target empty. The Redshift rendering uses
  DELETE (and the Glue job refuses a script that contains TRUNCATE). Run `VACUUM DELETE ONLY` later.
- **Snowflake DDL commits implicitly**, so stage tables are built before `BEGIN TRANSACTION`.
- **PostgreSQL views bind to the table OID**, so `swap` would leave views pointing at `__old`; the
  postgres default is a transactional TRUNCATE + INSERT. sqlite rewrites view references on rename
  too, hence `replace` there.
- **Databricks has no multi-statement transaction.** Each MERGE is atomic, SCD2 is a single MERGE
  (the merge-key union), and the target-derived watermark makes a half-finished run self-heal. The
  audit row is written first and marked `pre-apply`.
- ON CONFLICT needs a UNIQUE/PRIMARY KEY on the target keys. Redshift does not enforce keys at all.
- SCD2 keeps only the latest version per key from one batch (intermediate versions inside a batch are
  not replayed), handles NULLs in tracked columns, and treats two versions with the same effective
  time as one (the first wins). Source deletes are not closed out; use the CDC pattern for those.
- A CDC delete leaves no tombstone. If an older insert for that key can arrive in a later batch, keep
  the delete as a soft-delete row (op column on the target) instead.
- Only the sqlite rendering is executed by the tests. The ansi, postgres, redshift, snowflake and
  databricks renderings and the Glue job are **not executed** here; run each once against a
  scratch schema before relying on it.
