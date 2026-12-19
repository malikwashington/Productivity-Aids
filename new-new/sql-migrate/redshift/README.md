# sql-migrate / redshift

- `history.sql`: history table DDL (Postgres-compatible types).
- `cli.json`: `psql` argv template; Redshift speaks the Postgres wire protocol.

**Transactional DDL: mostly.** Ordinary `CREATE`/`ALTER`/`DROP` roll back with the history row.
External tables and schemas (Spectrum), `VACUUM` and some column type changes cannot run in a
transaction block. Isolate them in their own migration and guard them with `IF NOT EXISTS` /
`IF EXISTS` so a re-run after a partial failure is safe.
