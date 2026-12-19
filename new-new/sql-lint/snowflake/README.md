# sql-lint: snowflake pack

Enable with `--pack snowflake` or `"packs": ["snowflake"]` in the config. Rules are defined, with the reason each exists, in `rules.py`.

| Rule | Catches |
|---|---|
| `create-or-replace-table` | CREATE OR REPLACE TABLE / VIEW without COPY GRANTS |
| `copy-on-error-continue` | COPY INTO with ON_ERROR = CONTINUE / SKIP_FILE |
| `ddl-in-transaction` | DDL inside BEGIN...COMMIT (implicit commit) |

The rules are tested on SQL text only (`tests/test_sql_lint.py`); no statement is executed.
