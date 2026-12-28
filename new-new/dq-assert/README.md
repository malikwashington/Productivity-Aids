# DQ Assert

Data quality checks declared in JSON and compiled to plain, read-only SQL. You can compile them offline, run them through any DB-API driver, or export them to dbt or Glue DQDL.

**Technology:** Python 3.9+ (standard library; optional DB-API driver; sqlglot optional for the parse-tree read-only check)

## Why

Answers *"does this data meet the rules we agreed, and which rows break them?"*. Every check compiles to **one SELECT that returns the failing rows**, and the runner wraps it in a `COUNT(*)`. That is all that ever reaches the database. A reviewer can read exactly what will run, and a check passes when the count is 0.

The modes cover different levels of trust:

- `compile` writes the `.sql` files and executes nothing. When no tool may touch the database, hand the folder to a DBA.
- `run` executes the checks itself. Every statement first passes a read-only check. That check is the sql-and-write-gates module's `sql_guardrail.py` when sqlglot is available. Without sqlglot, a built-in check runs: one statement, starting with SELECT or WITH, with no DML or DDL keywords outside literals. The built-in check always runs as well.
- `bootstrap` builds a starter suite from a catalog in a few seconds, so the first suite takes minutes rather than a day.

## Usage

```bash
# starter suite from a catalog harvest (plus key export and column-classify output if you have them)
python dq_assert.py bootstrap --columns out/postgres_dev_catalog/columns.csv \
    --constraints constraints.csv --classified column_classes.csv --out dq/suite.json

# offline: SQL for a DBA
python dq_assert.py compile --suite dq/suite.json --dialect snowflake --out dq/compiled

# run: sqlite reference, or any DB-API driver with connect() kwargs held in an env var
python dq_assert.py run --suite dq/suite.json --sqlite local.db --out dq/results \
    --classified column_classes.csv
python dq_assert.py run --suite dq/suite.json --dialect postgres --connect pg8000.dbapi --connect-env DQ_CONN_JSON --out dq/results

# the same suite in other frameworks
python dbt/export_dbt.py --suite dq/suite.json --out models/schema.yml
python aws/export_dqdl.py --suite dq/suite.json --out dq/dqdl
```

### Inputs

The suite is a JSON file; copy `dq-assert.example.json` to start. Every check has a `type`, a `table` (except `custom_sql`), an optional `name`, a `severity` (`error` | `warn`), an optional `where` filter and a `sample` (the number of failing rows to keep).

| type | fields | fails when |
|---|---|---|
| `row_count` | `min`, `max` | count is outside the bounds |
| `not_null` | `columns` | any listed column is NULL |
| `unique` | `columns` (one or a composite) | a key appears more than once (NULL keys ignored) |
| `accepted_values` | `column`, `values` | a non-NULL value is not in the list |
| `referential` | `column`, `ref_table`, `ref_column` | a non-NULL value has no parent row |
| `range` | `column`, `min` and/or `max` | the value is outside the range |
| `regex` | `column`, `pattern` | a non-NULL value does not match |
| `freshness` | `column`, `max_age_hours` | `MAX(column)` is NULL or older than now minus the age |
| `custom_sql` | `sql` | the SELECT returns any rows |

| Flag | Meaning |
|---|---|
| `--dialect` | `sqlite` (built in), or `postgres` / `snowflake` / `databricks` / `redshift`. Each of those is read from `<dialect>/dialect.json`, which sets identifier quoting, the regex function, now-minus-hours, LIMIT, and the driver hint. |
| `--sqlite` | the reference adapter. A `REGEXP` function is registered for it. |
| `--connect` / `--connect-env` | a DB-API module, imported lazily, and the **name** of an env var holding the `connect()` kwargs as JSON. The value is never printed. |
| `--constraints` | `table_schema, table_name, constraint_type, column_name, ref_table_schema, ref_table_name, ref_column_name`. This is `information_schema.key_column_usage` joined to its constraints. |
| `--classified` | `column_classes.csv` from `new stuff/column-classify/column_classify.py`, read through its `load_classes` (a file in the old shape exits 2). For `bootstrap`, a classified column's checks become `error` and gain a format check; the classes of every object naming the same table and column are unioned. Classes only steer severity here, so no policy is read and the policy's optional `unclassified` rule does not apply. For `run`, see the sample modes below. |
| `--raw-samples` | `run` only: write failing sample rows as read. Not allowed with `--classified`. |

### Sample modes (`run`)

A failing check's sample rows come from `SELECT *`, so they can hold any column of the table. `results.json` records them in one of three ways. It fails closed:

- **Default** (neither flag): `failing_count` and `sample_columns` (the column names) only. `sample` is empty and `sample_values` is `"withheld"`.
- **`--classified column_classes.csv`**: the rows are written, but each value in a column the file classifies is replaced by `sha256:` and 16 hex digits, so equal values still look equal. Columns are matched to the file's rows through column-classify's `rows_for`: case and quoting are ignored, and a table check matches on the last part of its table name. `sample_values` is `"classified columns tagged"`. A column with no row in the file, or a row with no class, stays raw.
- **`--raw-samples`**: the rows exactly as read. Use it only where `results.json` stays as private as the data.

## Output

- **compile**: `<nn>_<check>.sql`, holding the count query and a sampled failing-rows query, plus `manifest.json`.
- **run**:
  - `results.json`: per check, the status (`pass` | `fail` | `error`), `failing_count`, the sample (see the sample modes above) and the SQL.
  - `junit.xml`, for CI test reporting.
  - `results.md`.
- **bootstrap**: a suite JSON.
  - PK not-null and unique checks, plus FK referential checks, when the constraints file is given. Without it, a first NOT NULL `id` / `*_id` column becomes a candidate key at `warn`.
  - `not_null` (warn) for every NOT NULL column.
  - Classified columns get stricter treatment: their checks are raised to `error`, and format checks are added (an email pattern, for example).

Exit codes:

- 0: clean.
- 1: an `error`-severity check failed, or could not run. A check that errors is never counted as a pass.
- 2: bad suite or input.

## Notes

- Identifiers must match `[A-Za-z_][A-Za-z0-9_$]*` per dotted part, and they are quoted for the dialect. Literals are escaped. `where` and `custom_sql` are raw SQL from the suite author, which is why the whole statement passes the read-only check, not just the generated parts.
- Snowflake folds unquoted names to upper case. Because the compiled SQL quotes identifiers, write Snowflake table and column names in upper case.
- The dbt export needs the `dbt_utils` and `dbt_expectations` packages for range, regex, row_count, freshness and composite-unique checks. Custom checks are listed for you to write as singular tests.
- The DQDL export writes `warn` checks to a separate `<table>.warn.dqdl` ruleset, because DQDL has no severity. Checks with a `where` filter become `CustomSql` rules. A referential rule needs the parent dataset registered in the Glue job under the table's short name.
- The vendor `dialect.json` files are compiled in the tests, but they have not been run against a live engine.

- Read-only keyword scanning comes from the `sql-text` lib (`depends_on`); the comment and literal blanking is no longer a local copy.
- `bootstrap --classified` reads classes through the `column-classify` module (`depends_on`, with the `data-classes` and `column-actions` modules it needs), loaded only when `--classified` is given.

## Copied files

`_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry
bootstrap that finds `sql-text`, `column-classify` and the optional `sql-and-write-gates` by name.
