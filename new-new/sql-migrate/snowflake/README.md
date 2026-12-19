# sql-migrate / snowflake

- `history.sql`: history table DDL.
- `cli.json`: `snowsql` argv template; `{connection}` is a named connection in the snowsql config.

**Transactional DDL: no.** DDL auto-commits, so a migration that fails part-way leaves its earlier
statements applied. The runner records the failure; fix the file so a re-run is idempotent
(`IF NOT EXISTS`, `OR REPLACE`, `ADD COLUMN IF NOT EXISTS`), run `repair`, then `apply`. `verify
--dialect snowflake` warns on any unguarded `CREATE` or `DROP`.
