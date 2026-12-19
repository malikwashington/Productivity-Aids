# sql-lint: postgres pack

Enable with `--pack postgres` or `"packs": ["postgres"]` in the config. Rules are defined, with the reason each exists, in `rules.py`.

| Rule | Catches |
|---|---|
| `create-index-blocking` | CREATE INDEX without CONCURRENTLY |
| `alter-column-type` | ALTER COLUMN ... TYPE (table rewrite) |

The rules are tested on SQL text only (`tests/test_sql_lint.py`); no statement is executed.
