# Recon

Reconcile a source table against a target table inside the database. Each side is reduced to bucket totals, and only the buckets that differ are drilled into. The diffs CSV is the same one the reference-compare module writes.

**Technology:** Python 3.9+ (standard library; optional DB-API driver per side; sqlglot optional for the parse-tree read-only check)

## Why

Answers *"did every row arrive, unchanged?"* without pulling a billion-row table out of either system.

Each side is reduced to one row per bucket. A bucket is a date (day or month) or `hash(key) mod N`. Each bucket row holds:

- the row count and the distinct key count;
- the sum, min and max of each measure;
- a **sum of per-row hashes**.

Buckets that match are done. Only mismatched buckets are drilled into row by row, capped by `drill_cap`, so the cost follows the size of the problem, not the size of the table. The row-hash sum catches a change that leaves counts and sums intact, such as a renamed customer.

The comparison works across platforms because values are normalised in SQL before hashing:

- strings are trimmed;
- NULL becomes empty;
- decimals are rendered at a fixed scale;
- timestamps become UTC ISO `YYYY-MM-DDTHH:MM:SS`;
- dates become `YYYY-MM-DD`.

The hash is md5 (or sha256) of the `|`-joined values. Every supported engine has those, so a postgres source reconciles against a snowflake target.

## Usage

```bash
# both tables reachable from one connection (in-database recon)
python recon.py run --config recon.json --connect pg8000.dbapi --connect-env RECON_CONN_JSON

# different systems, one driver per side; sqlite is the reference adapter
python recon.py run --config recon.json --source-sqlite src.db --target-sqlite tgt.db --out diffs.csv

# nothing may be executed by a tool: compile, let a DBA run and export, compare offline
python recon.py compile --config recon.json --out recon_sql/
python recon.py compare --config recon.json --source-buckets source_buckets.csv --target-buckets target_buckets.csv

# carry forward classification tags exactly as reference-compare does (a tag applies only to the same kind, key, column, actual and reference; an unknown classification is exit 2)
python recon.py run ... --classified diffs.csv
```

### Inputs

The config is a JSON file; copy `recon.example.json` to start. Its keys are:

| key | meaning |
|---|---|
| `source` / `target` | `table` (`schema.table`), optional `where`, optional `dialect`, optional `map` (logical column → that side's physical name) |
| `dialect` | default for both sides: `sqlite` (built in), or `postgres`, `snowflake`, `databricks`, `redshift`, `oracle` or `sqlserver`. Each comes from `<dialect>/dialect.json`, which holds the hash, cast, hex-to-int, MOD and LIMIT expressions. |
| `key` | key column names (from `columns`) |
| `columns` | `{name, type}`, with type `string` / `int` / `decimal` (with `scale`) / `date` / `timestamp`. These are the columns hashed and compared. |
| `measures` | int/decimal columns to sum, min and max per bucket |
| `bucket` | `{"by": "date", "column": c, "grain": "day"\|"month"}` or `{"by": "hash", "buckets": N}` |
| `hash` | `md5` (default) or `sha256` |
| `drill_cap` | maximum rows fetched per side from the mismatched buckets (default 1000) |

For connections, use `--sqlite` for both sides, or `--source-sqlite` / `--target-sqlite`. For any other DB-API driver, use `--connect` plus `--connect-env`, or the per-side `--source-connect` / `--target-connect` flags. The env var holds the `connect()` kwargs as JSON, and its value is never printed.

## Output

The diffs CSV has the same columns as reference-compare: `kind, key, column, actual, reference, classification, note`. **target = actual**, **source = reference**.

- Bucket level: `bucket_only_in_actual|reference`, `bucket_row_count`, `bucket_distinct_keys`, `bucket_sum|min|max` (column = the measure), and `bucket_hash` (same counts and sums, different content).
- Row level, from the drill-down: `key_only_in_actual|reference`, `duplicate_key_in_actual|reference`, `value` (key, column, both values).
- `drill_capped`: the row-level detail is partial. Narrow the comparison with `where` or use more buckets.

`compile` writes `source_buckets.sql`, `target_buckets.sql`, and `*_drill_template.sql`. Nothing is executed.

Exit codes are the same as reference-compare: 0 match or every difference classified, 1 unclassified differences remain, 2 bad input.

## Notes

- Every statement passes a read-only check before it runs. That check is the sql-and-write-gates module's `sql_guardrail.py` when sqlglot is installed. Otherwise a built-in check runs: one statement, starting with SELECT or WITH, with no DML or DDL keywords outside literals. Identifiers must be plain `[A-Za-z_][A-Za-z0-9_$]*` parts. `where` is raw SQL, and it is covered by the read-only check.
- Native hashes (`HASH`, `XXHASH64`, `FNV_HASH`) are faster but platform-specific. md5 is the default because the point is cross-platform comparison.
- Dialect caveats are in each `dialect.json` `notes`, chiefly time zones on zone-less timestamps, Oracle `''` = NULL, and SQL Server hashing bytes rather than UTF-8 text.
- Tests run two sqlite databases end to end. The vendor dialects are compiled and passed through the read-only check in the tests, but they have not been run against live engines.

- Reading a classified diffs file is reference-compare's `read_classified` (`depends_on`, export `reference_compare`); recon keeps no copy.
- Read-only keyword scanning comes from the `sql-text` lib (`depends_on`); the comment and literal blanking is no longer a local copy.
