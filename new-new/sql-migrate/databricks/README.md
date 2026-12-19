# sql-migrate / databricks

- `history.sql`: Delta history table, `CREATE TABLE IF NOT EXISTS`.
- `cli.json`: `dbsqlcli -e <file>` argv template; connection from `DBSQLCLI_*` environment variables.

**Transactional DDL: no, and no multi-statement transactions at all.** Every statement commits on
its own, so a migration must be safe to run twice: `IF NOT EXISTS`, `CREATE OR REPLACE`,
`DROP ... IF EXISTS`. `ALTER TABLE ... ADD COLUMNS` cannot be guarded, so give each one its own
migration. After a failure: make the file idempotent, `repair --by ... --reason ...`, `apply`.
