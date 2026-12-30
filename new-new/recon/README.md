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

The comparison works across platforms because values are rendered by type in SQL before hashing:

- strings are trimmed;
- ints are rendered as whole numbers;
- decimals are rendered at a fixed scale;
- timestamps become UTC ISO `YYYY-MM-DDTHH:MM:SS`;
- dates become `YYYY-MM-DD`.

The row text is then the `rows` lib's `rowset_fingerprint` text rule, written in SQL for every dialect:

1. NULL and `''` become `~`: `COALESCE(NULLIF(v, ''), '~')`.
2. Inside a value, `\` becomes `\\` first, then `~` becomes `\~`, then `|` becomes `\|`, by nested `REPLACE` in that order.
3. The fields are joined with `|`.

The backslash is written as a character code (`CHR(92)`, or `CHAR(92)` in SQL Server and `char(92)` in SQLite), so no engine's string-literal escaping can change it. The hash is md5 (or sha256) of that text. Every supported engine has those, so a postgres source reconciles against a snowflake target. With md5, a row's hash is `rowset_fingerprint.row_digest` of the same rendered values (trimmed strings, ints, `fixed(value, scale)` for decimals, date and timestamp text). The key text and the hash buckets use the same rule.

The rule folds as the lib does, because the text carries no types: NULL and `''` hash alike, as do `1` and `'1'`, and a boolean the engine renders as `true` and the text `'true'`.

### Optional: NULL distinct from the empty string

By default NULL and `''` hash alike (Ruling R71), so a loader that turns NULL into `''`, or the reverse, goes unnoticed. Set `"null_distinct_from_empty": true` in the config to catch it. It is one setting for the whole config, so both sides use it, and it mirrors the lib's `null_distinct_from_empty=True` option.

- Field SQL becomes `COALESCE(v, '~')` (no `NULLIF`): NULL is `~`, `''` is the empty string, so an empty field joins as nothing between two `|`. Escaping is unchanged. With md5 the row hash equals `row_digest(values, null_distinct_from_empty=True)`.
- Drill-down keys use the same mode, and drilled values keep NULL as NULL: a NULL against `''` is reported as a `value` difference with the NULL shown as `<NULL>` and the note "NULL on one side only (null_distinct_from_empty)".
- Default output is byte-identical to before; the setting only changes SQL and keys when it is true.
- **Oracle is refused** (exit 2, nothing written): it stores `''` as NULL, so the two cannot be told apart and the setting would silently fold them. This applies when either side is Oracle. The Oracle `dialect.json` carries `"empty_is_null": true`; a custom dialect for an engine with the same behaviour should set it too.
- **Still folded in this mode:** leading and trailing whitespace in strings is trimmed in SQL (`TRIM`, or `LTRIM(RTRIM())` in SQL Server), so `'  '` becomes `''` and is equal to `''` (not to NULL). Only the trimmed blank and `''` fold with each other; NULL is separate. Also still folded: `1` and `'1'`, and `true` and `'true'`. Numeric and date columns never hold `''` on a real engine; SQLite's templates read a `''` there as NULL.
- Changing the setting changes every row hash and every hash bucket, so regenerate both sides' bucket CSVs together.

### Behaviour change: the text rule (F4)

Before, NULL became an empty string and fields were joined with `|` unescaped, so `("a|b", "c")` and `("a", "b|c")` collided. Now recon follows the lib's rule. So:

- Rows with a NULL or empty field, or a value containing `\`, `~` or `|`, hash differently from before. Bucket hash sums from before this change cannot be compared with new ones: regenerate the bucket CSVs on both sides.
- Hash buckets (`"by": "hash"`) move, because the key text changes the same way.
- Drill-down keys are rendered by the same rule: an empty key part shows as `~`, a `|`, `~` or `\` in a part shows escaped, and the parts of a composite key are joined with `|`.
- A NULL decimal in SQLite used to render as `0.00` (`printf` of NULL). It is now NULL, which hashes as `~`.
- A dialect file has to name `"backslash"` and `"concat"` (`"op"` or `"fn"`). A dialect file that still has `"null"`, or that lacks either key, is refused with exit 2.

### Where the SQL does not match the lib

- **Decimal ties.** A decimal with more decimals than its `scale` is rounded half away from zero by every engine here, but `fixed` rounds half to even. For example, 0.125 at scale 2 is `0.13` in SQL and `0.12` in `fixed`. A value with no more decimals than `scale` is never rounded, so it matches.
- **SQLite reals.** A non-integer decimal goes through a double, about 16 significant digits. An integer stored in a decimal column is exact.
- **SQLite type affinity (known limit).** SQLite lets a column declared int or decimal hold text, and its templates cast that text to a number: `'abc'` in an int or decimal column renders as `0`, so it reconciles equal to a real `0`. A large REAL loses digits past about 16 significant ones before rendering, so two big values that differ only there hash alike. A real engine refuses text in a numeric column; on SQLite, check such columns another way.
- **Booleans.** Booleans are compared as `string` columns, which casts them to text. Postgres, Snowflake and Databricks give `true`/`false`, matching the lib. Redshift's text form of a boolean, and what an Oracle column standing in for one holds (`1`/`0`, `Y`/`N`), are unverified: no live engine has been run. SQL Server `bit` gives `1`/`0`. A boolean compared across engines that render it differently differs.
- **Vendor dialects.** Only the SQLite SQL is run against the lib (`tests/test_text_rule.py`). Each vendor dialect's field SQL is pinned as text in that test, and each dialect's full statements are parsed by sqlglot. None has been run on a live engine.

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
| `null_distinct_from_empty` | `true` keeps NULL distinct from `''` (default `false`: they fold, R71). Refused for Oracle. See above. |
| `drill_cap` | maximum rows fetched per side from the mismatched buckets (default 1000) |

For connections, use `--sqlite` for both sides, or `--source-sqlite` / `--target-sqlite`. For any other DB-API driver, use `--connect` plus `--connect-env`, or the per-side `--source-connect` / `--target-connect` flags. The env var holds the `connect()` kwargs as JSON, and its value is never printed.

## Output

The diffs CSV has the same columns as reference-compare: `kind, key, column, actual, reference, classification, note`, then an eighth, `key_format`, last. **target = actual**, **source = reference**.

Both tools write the key with reference-compare's code. Key parts are joined with `|`. A `\`, `|` or `~` inside a part is escaped with a backslash, and in recon a NULL part is a bare `~` (so is an empty one, unless `null_distinct_from_empty` is on), so recon's key is the rows lib's text for the key values. reference-compare writes an empty key part as an empty field, and shortens only its whole-row keys (no `--keys`) over 500 characters, to the first 400 characters plus `~sha256:` and the sha256 of the whole key. `key_format` is `2` for this format. So a file classified in either tool carries its tags over in the other, except on a key with an empty or NULL part. A row with no `key_format` comes from an older version, and each tool reads it in its own old format, since a file does not say which tool wrote it. recon's old files hold the rows lib's text as the key of a row-level difference (the same text recon writes now) and the bucket id, or the comma-joined bucket list, as the key of a bucket or `drill_capped` row. A tag in an old recon file carries over only to the difference whose key renders to exactly that text, so the old tags on keys with NULL, `\`, `|` or `~` keep their differences. reference-compare's old files are matched on the plain `|`-joined key. A file written before `key_format` by the other tool is read as this tool's old format, so its tags can land on a different difference: an old reference-compare file read by recon (its key `\|`, made for the key backslash-pipe, lands on the key `|`), and an old recon file read by reference-compare (its `~`, made for a NULL key, lands on the literal key `~`). Re-classify such a file in the tool that will read it rather than feeding it across tools. Files with `key_format` 2 carry over correctly in both directions. A tag is carried over only when no more current differences have its kind, key, column and values than the earlier file held rows of it (one, unless the file repeats it). If more do, none of them takes it and an `[INFO]` line says so. In the earlier file, rows that share one identity give it a tag only when all of them are tagged. Rows tagged differently give it the last row's tag; a tagged row beside an untagged one gives it none. This matters for files written before recon wrote a single `drill_capped` row when both sides are capped: those files hold two `drill_capped` rows with one identity. If both are tagged alike, the tag carries to today's one row. If they are tagged differently, the last row's tag carries. If only one is tagged, the row stays unclassified and the run does not exit 0.

- Bucket level: `bucket_only_in_actual|reference`, `bucket_row_count`, `bucket_distinct_keys`, `bucket_sum|min|max` (column = the measure), and `bucket_hash` (same counts and sums, different content).
- Row level, from the drill-down: `key_only_in_actual|reference`, `duplicate_key_in_actual|reference`, `value` (key, column, both values).
- `drill_capped`: the row-level detail is partial. Narrow the comparison with `where` or use more buckets. There is at most one such row; its note names the capped side, or both.

`compile` writes `source_buckets.sql`, `target_buckets.sql`, and `*_drill_template.sql`. Nothing is executed.

Exit codes are the same as reference-compare: 0 match or every difference classified, 1 unclassified differences remain, 2 bad input.

## Notes

- Every statement passes a read-only check before it runs. That check is the sql-and-write-gates module's `sql_guardrail.py` when sqlglot is installed. Otherwise a built-in check runs: one statement, starting with SELECT or WITH, with no DML or DDL keywords outside literals. Identifiers must be plain `[A-Za-z_][A-Za-z0-9_$]*` parts. `where` is raw SQL, and it is covered by the read-only check.
- Native hashes (`HASH`, `XXHASH64`, `FNV_HASH`) are faster but platform-specific. md5 is the default because the point is cross-platform comparison.
- Dialect caveats are in each `dialect.json` `notes`, chiefly time zones on zone-less timestamps, Oracle `''` = NULL, and SQL Server hashing bytes rather than UTF-8 text.
- Tests run two sqlite databases end to end. The vendor dialects are compiled and passed through the read-only check in the tests, but they have not been run against live engines.

- Reading a classified diffs file is reference-compare's `read_classified` (`depends_on`, export `reference_compare`); recon keeps no copy.
- Read-only keyword scanning comes from the `sql-text` lib (`depends_on`); the comment and literal blanking is no longer a local copy.
- The row text rule and the drill-key join come from the `rows` lib (`depends_on`, `rowset_fingerprint`). recon writes the lib's rule in SQL and keeps no separate escaping rule of its own.
