# sql-lint: databricks pack

Enable with `--pack databricks` or `"packs": ["databricks"]` in the config. Rules are defined, with the reason each exists, in `rules.py`.

| Rule | Catches |
|---|---|
| `insert-overwrite-all` | INSERT OVERWRITE without PARTITION / REPLACE WHERE |
| `vacuum-short-retention` | VACUUM RETAIN under 168 hours |
| `transaction-statement` | BEGIN/COMMIT/ROLLBACK (not supported) |
| `missing-by-source-arm` | a top-level MERGE with no WHEN NOT MATCHED BY SOURCE arm |
| `merge-authority-without-by-source` | the same, when a comment in the statement says "full refresh", "mirror", "replace", "authoritative" or "source of truth" as whole words; reported instead of `missing-by-source-arm`, and suppressed under its own id |
| `overwrite-without-column-list` | INSERT OVERWRITE [TABLE] target (or OVERWRITE INTO target) with no column list; one PARTITION (...) clause may come first |

The last three came from static-scan's `merge_lint` (folds Task 31). They read code tokens for the statement and comment tokens for the authority claim (`Stmt.comments`), so a keyword in a comment, literal or quoted identifier never counts. A file with no statements is clean, as for every other rule; `merge_lint` refused empty input.

The rules are tested on SQL text only (`tests/test_sql_lint.py` and `tests/test_databricks_merge_rules.py`); no statement is executed.
