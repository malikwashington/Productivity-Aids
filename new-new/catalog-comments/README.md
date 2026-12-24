# Catalog Comments

Measure how much of a catalog is documented, then generate the COMMENT DDL (or dbt descriptions)
that puts the business dictionary into the database.

**Technology:** Python 3.9+ (standard library only). The SQL it emits targets PostgreSQL, Redshift,
Snowflake, Databricks and dbt.

## Why

Answers *"how much of this catalog is actually documented, and what exact DDL fixes it?"*

Definitions usually live in a spreadsheet. The catalog that people and agents actually query has no
comments, so the spreadsheet and the database drift apart. This tool:

1. reads a `Lineage/catalog-harvest` `columns.csv` (plus an optional `tables.csv`) and reports the
   share of columns and tables documented, per schema and per table, with a CI gate;
2. turns a business dictionary CSV into `COMMENT` statements for the target dialect. Quotes and
   backslashes are escaped the way that dialect expects, which is where hand-written comment
   scripts break;
3. skips entries whose comment already matches. Re-running it is therefore a no-op, and the
   generated file shows only the real change.

## Usage

```bash
# coverage, gated: exit 1 below 80% of columns documented
python catalog_comments.py coverage --columns out/columns.csv --tables out/tables.csv --min-coverage 80

# what coverage will be once the dictionary is applied (gate on that in the PR that adds it)
python catalog_comments.py coverage --columns out/columns.csv --dictionary dict.csv --gate projected --min-coverage 95

# generate DDL, skipping comments that are already correct
python catalog_comments.py generate --dictionary dict.csv --dialect redshift --columns out/columns.csv --out comments.sql

# dbt descriptions instead of DDL
python catalog_comments.py generate --dictionary dict.csv --dialect dbt --dbt-kind sources --out schema.yml

# try it
python catalog_comments.py coverage --columns example/columns.csv --tables example/tables.csv --dictionary example/dictionary.csv
```

### Inputs

| Flag | Meaning |
|---|---|
| `--columns` | `columns.csv` in the catalog-harvest layout (`table_schema, table_name, column_name, ...`). The comment is read from the first column present out of `comment`, `column_comment`, `description`, `remarks` and `business_definition`. The harvest scripts do not export comments, but the `<vendor>/extract_comments.sql` files here produce the same layout with one. |
| `--tables` | optional `tables.csv` (`table_schema, table_name`, plus an optional `comment` / `table_comment` / `remarks`) |
| `--dictionary` | `object, column, description[, kb_id]`. `object` is `schema.table` or `catalog.schema.table`. A blank `column` means a table comment. `kb_id` is what `new stuff/kb-id/kb_id.py assign` produces. |
| `--min-coverage` | percentage of columns that must be documented (default 0, report only) |
| `--gate` | `current` (default) or `projected` (catalog plus dictionary) |
| `--format` | `text`, `md` or `json` for coverage |
| `--list-missing` | list every undocumented column |
| `--dialect` | `postgres`, `redshift`, `snowflake`, `databricks` or `dbt` |
| `--include-kb-id` | append ` [KB-...]` to each comment so the database points back to the definition |
| `--databricks-style` | `alter` (default, `ALTER TABLE .. ALTER COLUMN .. COMMENT`) or `comment-on` (`COMMENT ON COLUMN`) |
| `--dbt-kind` | `models` (default) or `sources` |
| `--strict` | exit 1 if a dictionary entry names an object or column that is not in `--columns` |

Copy `catalog-comments.example.json` to record the paths and gate a project uses.

## Output

`coverage` prints one line per table, one per schema, and a total:

```
TOTAL columns 4/8 (50.0%); tables commented 1/3 (33.3%); tables fully documented 1/3
PROJECTED with dictionary: columns 8/8 (100.0%)
```

`generate` writes one statement per entry:

| Dialect | Column | Table | Literal escaping |
|---|---|---|---|
| postgres, redshift | `COMMENT ON COLUMN s.t.c IS '..';` | `COMMENT ON TABLE` | `'` becomes `''`. Wrapped in `BEGIN; .. COMMIT;`. |
| snowflake | `ALTER TABLE s.t ALTER COLUMN c COMMENT '..';` | `ALTER TABLE s.t SET COMMENT = '..';` | `'` becomes `''`, `\` becomes `\\` |
| databricks | `ALTER TABLE .. ALTER COLUMN .. COMMENT` or `COMMENT ON COLUMN` | `COMMENT ON TABLE` | `'` becomes `\'`, `\` becomes `\\` |
| dbt | `schema.yml` `models:` or `sources:` with `description` and `meta.kb_id` | `description` | YAML double-quoted scalar |

Exit codes: 0 ok; 1 coverage below the gate, or an unknown target with `--strict`; 2 bad input (including a `coverage` input with no comment column; a comment column that is all empty is a real 0%)
(missing file or column, two different descriptions for the same column, a malformed object name).

## Notes

- Placeholder comments (`TBD`, `todo`, `n/a`, `-`, `none`, ...) count as **undocumented**. A
  placeholder only pretends to be documentation.
- In Databricks `''` is not an escaped quote: Spark joins adjacent literals, so `'it''s'` becomes
  `its`. That is why that dialect uses backslash escaping.
- Identifiers are left bare when they are simple, and double-quoted (backticks on Databricks)
  otherwise. In postgres and redshift an upper-case name is quoted, because a bare name folds to
  lower case. In Snowflake simple names stay bare so they resolve case-insensitively. Reserved
  words used as names are not detected.
- Nothing runs against a database. Review the file, then run it with your approved client
  (`psql -f`, `snowsql -f`, a SQL warehouse). Snowflake and Databricks DDL autocommits, so their
  output is not wrapped in a transaction.
- The vendor `extract_comments.sql` files were written against the documented catalogs but **not
  executed** here.
