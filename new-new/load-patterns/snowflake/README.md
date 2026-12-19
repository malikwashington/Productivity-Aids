# load-patterns: snowflake

`--dialect snowflake`: `MERGE` for merge / incremental / CDC / SCD2-close, `ALTER TABLE ... SWAP WITH`
for full refresh (an atomic metadata swap). DDL commits implicitly in Snowflake, so stage tables are
created before `BEGIN TRANSACTION`, and only DML runs inside it.

**Streams.** `source` may be a stream. The offset advances only when committed DML reads the stream;
a SELECT or a preview does not consume it. Check how the CTAS stage consumes it in your account; to
make it explicit, stage with `INSERT INTO <transient>` inside the MERGE's transaction. For the CDC
pattern, map `METADATA$ACTION` / `METADATA$ISUPDATE` onto `op` (an update arrives as a DELETE+INSERT
pair; keep the INSERT side as `U`), and use a monotonically increasing column as `seq`.

**Not executed** by the tests.
