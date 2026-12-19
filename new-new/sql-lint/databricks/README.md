# sql-lint: databricks pack

Enable with `--pack databricks` or `"packs": ["databricks"]` in the config. Rules are defined, with the reason each exists, in `rules.py`.

| Rule | Catches |
|---|---|
| `insert-overwrite-all` | INSERT OVERWRITE without PARTITION / REPLACE WHERE |
| `vacuum-short-retention` | VACUUM RETAIN under 168 hours |
| `transaction-statement` | BEGIN/COMMIT/ROLLBACK (not supported) |

The rules are tested on SQL text only (`tests/test_sql_lint.py`); no statement is executed.
