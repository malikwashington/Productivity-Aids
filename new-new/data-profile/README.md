# Data Profile

Profile every column of a CSV file or database table, then diff two profiles for drift.

**Technology:** Python 3.9+ standard library (any DB-API driver, imported only when used; `sqlite3` built in). Needs the `column-actions`, `data-classes` and `column-classify` modules, found by name through `_kitpath`.

## Why

Answers *"what is actually in this data, before I trust it, map it or build on it?"*. A column called
`customer_id` is only a key if it is unique and never null. A column documented as a date is only a
date if every value parses. Profiling first replaces those guesses with measurements, and it takes
minutes.

The second half is drift. A profile saved today is the baseline. Next week's profile is compared to
it, so the day a source starts sending nulls, new code shapes or a doubled row count, you find out
from the diff and not from a downstream report.

Values stay where they are. For a column marked sensitive, the top values, min / max, quantiles,
patterns and length figures are written as `"suppressed"`; only `count`, `nulls` and `distinct` stay. In database
mode (and in `compile` output) only a count-only query is issued for it: no top-value, min / max, length or
quantile SQL.

## Usage

```bash
# profile one or more CSV files; candidate FKs are searched across all of them
python data_profile.py profile --csv customers.csv --csv orders.csv --sensitive column_classes.csv \
    --policy client-policy.json

# profile a table over DB-API (sqlite built in; any other driver by module name)
python data_profile.py profile --dbapi sqlite --database local.db --table customer
python data_profile.py profile --dbapi <driver_module> --dsn-env WAREHOUSE_DSN --table sales.orders --dialect postgres

# nothing may connect: write the SQL for a DBA to run
python data_profile.py compile --dialect snowflake --table sales.orders --columns-csv columns.csv --out-sql profile.sql

# drift between two profiles (exit 1 on drift)
python data_profile.py diff --base profile_last_week.json --new profile.json
```

### Inputs

| Flag | Meaning |
|---|---|
| `--csv` | UTF-8 CSV with a header row (BOM tolerated). Read once, streaming. Repeatable. The table name is the file stem. |
| `--delimiter` | override the delimiter; by default the most frequent of `, ; \| TAB` in the header line is used |
| `--dbapi` | `sqlite`, or the name of an installed DB-API driver module |
| `--database` | sqlite file, opened read-only |
| `--dsn-env` | the *name* of an env var that holds the connect string; the value is never printed |
| `--table` | `[catalog.]schema.table`; only plain identifiers are accepted, and every part is quoted |
| `--dialect` | `sqlite` (built in) or `postgres`, `snowflake`, `databricks`, `redshift`, `sqlserver` from `sql/<dialect>.json` |
| `--sensitive` | a text file of `table.column` or `column` names, one per line, or a `new stuff/column-classify` `column_classes.csv`, read through its `load_classes`. A row counts as sensitive when its `release` action under `--policy` is anything but `keep`: a recorded override to `keep` releases it, and a class with no `release` rule resolves to `drop`, so it counts. A row no pattern matched, and any profiled column no row of the file names, counts when the policy's optional `unclassified` sets a `release` rule other than `keep`. Each row resolves for its own object; a table matches every object ending in its name, so one object's override never loosens another's column. A class the policy does not define exits 2. |
| `--policy` | the client policy (`data-classes`) a `column_classes.csv` was written under. Required with one (exit 2 without it); a file classified under another policy exits 2, naming both hashes. A plain name list needs no policy. |
| `--columns-csv` | `Lineage/catalog-harvest` `columns.csv` (`table_schema, table_name, column_name, data_type`), for `compile` |
| `--config` | caps and thresholds; copy `data-profile.example.json` |

## Output

`profile.json` has one entry per table: `row_count`, `candidate_keys`, and per column
`inferred_type` (int, decimal, date, timestamp, bool, str, empty), `nulls`, `null_pct`, `distinct`
(with `distinct_exact`), `min`, `max`, `length` (min / max / mean and a bucketed histogram),
`top_values`, `patterns` (letters become `A` and digits become `9`, so `ABC-123` becomes `AAA-999`),
`quantiles` (p01 / p25 / p50 / p75 / p99, numeric columns only) and `sensitive`. At top level,
`candidate_foreign_keys` lists child-to-parent pairs with their value containment. `profile.md`
presents the same data as tables.

`diff` reports these finding kinds: `table_added` / `table_removed`, `column_added` / `column_removed`,
`row_count`, `type_changed`, `null_pct`, `distinct`, `key_lost`, `range_expanded`, `distribution`
(PSI over the top values plus an "other" bucket) and `new_patterns`. It writes `profile_diff.json`
and `profile_diff.md`.

Exit codes: 0 clean, 1 drift found (`diff`), 2 bad input.

## Notes

- **Distinct is exact up to `distinct_cap`** (default 100,000 per column). Past the cap the count
  shows as `N+`, the top values become approximate, and the column cannot be a key or FK candidate.
  Memory is bounded by the cap.
- **Quantiles** come from a seeded reservoir sample (`sample_size`). They are exact when the
  non-null count fits in the sample, and the output says which (`quantiles_exact`).
- **Values with leading zeros** still count as `int` here. To decide whether a column must stay a
  string, use `schema-contract infer`, which treats `00123` as `str`.
- **Null tokens** default to empty, `null`, `none`, `nan` and `n/a`. `NA` is deliberately not one,
  because it is a real code in several domains.
- **FK candidates** come from value containment only, with the same inferred type and at least
  `fk_min_distinct` values. Small fixtures produce coincidental matches, so treat each candidate as a
  hypothesis to confirm, not a constraint.
- **Database mode** has no pattern shapes or length histogram, because those would need a full
  value scan per column. Quantiles run only on numeric columns, and sqlite has no percentile
  function. Databricks uses `PERCENTILE_APPROX`, which is approximate.
- To get the catalog and classifications this module consumes, pair it with `Lineage/catalog-harvest`
  and `new stuff/column-classify`.

## Copied files

`_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry
bootstrap that finds `column-actions`, `data-classes` and `column-classify` by name.
