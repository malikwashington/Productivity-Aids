# sql-lint: redshift pack

Enable with `--pack redshift` or `"packs": ["redshift"]` in the config. Rules are defined, with the reason each exists, in `rules.py`.

| Rule | Catches |
|---|---|
| `is-distinct-from` | IS DISTINCT FROM is unsupported in Redshift |
| `truncate-in-transaction` | TRUNCATE inside BEGIN...COMMIT (implicit commit) |

The rules are tested on SQL text only (`tests/test_sql_lint.py`); no statement is executed.
