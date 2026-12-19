# sql-migrate / postgres

- `history.sql`: history table DDL (`CREATE TABLE IF NOT EXISTS`, so it is safe to run on every apply).
- `cli.json`: `psql` argv template for `adapter: cli`. Connection comes from the standard `PG*`
  environment variables or a service file, never from argv.

**Transactional DDL: yes.** A failed migration rolls back completely, history row included; the
failure is then recorded on its own. Statements that refuse to run in a transaction (`CREATE INDEX
CONCURRENTLY`, `VACUUM`, `CREATE DATABASE`) need their own migration and a target without
`--single-transaction`.
