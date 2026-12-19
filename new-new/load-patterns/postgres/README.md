# load-patterns: postgres

`--dialect postgres`: `INSERT ... ON CONFLICT (keys) DO UPDATE ... WHERE <changed>`, SCD2 close with
`UPDATE ... FROM`, full refresh as `TRUNCATE` + `INSERT` inside one transaction (PostgreSQL TRUNCATE is
transactional but takes an ACCESS EXCLUSIVE lock). Needs a UNIQUE index or PRIMARY KEY on the keys.
`swap` is available but avoided by default: views follow the renamed table's OID.

**Not executed** by the tests (the sqlite rendering, same ON CONFLICT shape, is).
