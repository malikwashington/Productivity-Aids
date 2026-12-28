# sql-lint: databricks pack

Enable with `--pack databricks` or `"packs": ["databricks"]` in the config. Rules are defined, with the reason each exists, in `rules.py`.

| Rule | Catches |
|---|---|
| `insert-overwrite-all` | INSERT OVERWRITE without PARTITION / REPLACE WHERE (a `[LOCAL] DIRECTORY` export is not flagged) |
| `vacuum-short-retention` | VACUUM RETAIN under 168 hours |
| `transaction-statement` | BEGIN/COMMIT/ROLLBACK (not supported) |
| `missing-by-source-arm` | **opt-in** (`--enable missing-by-source-arm`, or `"enable"` in the config): a top-level MERGE with no WHEN NOT MATCHED BY SOURCE arm. Off by default because a correct upsert has no such arm and would fail every time; turn it on for a job that must mirror its source |
| `merge-authority-without-by-source` | the same, when a comment in the statement says "full refresh", "mirror", "replace", "authoritative" or "source of truth" as whole words; on by default; reported instead of `missing-by-source-arm` when both are on, and suppressed under its own id. The claim comment must be before or inside the statement itself (or on the line of the previous `;` for that previous statement); it never reaches another statement |
| `overwrite-without-column-list` | INSERT OVERWRITE [TABLE] target (or OVERWRITE INTO target) with no column list; one PARTITION (...) clause may come first. `INSERT OVERWRITE [LOCAL] DIRECTORY` is a file export and is not checked |

The last three came from static-scan's `merge_lint` (folds Task 31). They read code tokens for the statement and comment tokens for the authority claim (`Stmt.comments`), so a keyword in a comment, literal or quoted identifier never counts. A file with no statements is clean, as for every other rule; `merge_lint` refused empty input.

The rules are tested on SQL text only (`tests/test_sql_lint.py` and `tests/test_databricks_merge_rules.py`); no statement is executed.
