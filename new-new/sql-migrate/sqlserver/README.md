# sql-migrate / sqlserver

- `history.sql`: history table DDL guarded by `IF OBJECT_ID(...) IS NULL`.
- `cli.json`: `sqlcmd` argv template plus a `wrap` (`SET XACT_ABORT ON; BEGIN TRANSACTION` ...
  `COMMIT TRANSACTION`) so a migration and its history row commit together.

**Transactional DDL: yes**, except `ALTER DATABASE`, full-text index DDL and backups. `GO` separators
are supported in both the CLI and the DB-API adapter. Put `GO` before any `CREATE PROCEDURE / VIEW /
FUNCTION / TRIGGER`, which must start a batch.
