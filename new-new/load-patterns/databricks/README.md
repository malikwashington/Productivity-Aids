# load-patterns: databricks

`--dialect databricks`: Delta `MERGE` (null-safe change test `NOT (a <=> b)`), stage as a temporary
view, full refresh as `INSERT OVERWRITE` (atomic, keeps Delta history), and SCD2 as **one** MERGE: the
stage is unioned with a copy whose merge key is NULL, so the real key closes the current version and
the NULL-key copy inserts the new one, atomically. There is no multi-statement transaction; the
audit row is written before the MERGE (`status = 'pre-apply'`), and the watermark comes from the
target, so a half-finished run self-heals.

**Change data feed.** Enable `delta.enableChangeDataFeed = true` upstream and use
`table_changes('<table>', <start_version>)` as the CDC source: `insert` / `update_postimage` → `I`/`U`,
`delete` → `D`, drop `update_preimage`, and use `_commit_version` as the seq column.

**Not executed** by the tests.
