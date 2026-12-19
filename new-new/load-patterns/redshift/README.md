# load-patterns: redshift

`--dialect redshift`: stage → `BEGIN` → `DELETE FROM target USING stage` → `INSERT ... WHERE NOT EXISTS`
→ `COMMIT`. Full refresh is `DELETE` + `INSERT` in one transaction.

**Never TRUNCATE inside a transaction.** Redshift TRUNCATE commits implicitly: the transaction ends at
the TRUNCATE, and a failing INSERT afterwards leaves the table empty with nothing to roll back to.
DELETE rolls back. `swap` is refused for this dialect.

Redshift has no `IS DISTINCT FROM`; the change test is `(a <> b OR (a IS NULL) <> (b IS NULL))`.
PRIMARY KEY / UNIQUE are informational only, so key uniqueness comes from the de-duplicated stage.

**Not executed** by the tests.
