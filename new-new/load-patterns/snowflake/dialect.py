"""Snowflake dialect for load_patterns.py: MERGE, SWAP WITH for full refresh.

Loaded by load_patterns.py (`--dialect snowflake`). Rendered SQL is NOT executed by the tests.

Snowflake DDL (CREATE TABLE, CREATE TEMPORARY TABLE, ALTER) commits the open transaction implicitly,
so every stage table is created BEFORE `BEGIN TRANSACTION`, and only DML runs inside it.

Streams: `source` may be a stream (e.g. `stg.orders_stream`). A stream's offset advances only when
the stream is read by DML that commits; a plain SELECT (or rendering this script) does not consume
it. Check in your account how the CTAS stage consumes it; to make consumption explicit, stage with
INSERT INTO a transient table inside the same transaction as the MERGE. METADATA$ACTION /
METADATA$ISUPDATE map onto the cdc pattern's op column (DELETE+INSERT pair = update).
"""


def build(Ansi, Sqlite, lit, bare, sibling, FULL_TABLE_OK=None):
    class Snowflake(Ansi):
        name = "snowflake"
        text_type, key_type, ts_type, int_type = "VARCHAR", "VARCHAR(200)", "TIMESTAMP_NTZ", "NUMBER(38,0)"
        full_refresh_default = "swap"
        notes = ("DDL commits implicitly in Snowflake: stage tables are created before BEGIN TRANSACTION.",
                 "a stream used as source is consumed only by committed DML; see snowflake/README.md.")

        def begin(self):
            return ["BEGIN TRANSACTION;"]

        def ts_lit(self, v):
            return f"CAST({lit(v)} AS TIMESTAMP_NTZ)"

        def ts_minus(self, e, secs):
            return f"DATEADD(second, -{int(secs)}, CAST({e} AS TIMESTAMP_NTZ))"

        def create_stage(self, name, select):
            return [f"CREATE OR REPLACE TEMPORARY TABLE {name} AS\n{select};"]

        def swap(self, tgt, select, audit):
            new = sibling(tgt, "__new")
            return ([f"{FULL_TABLE_OK('create-or-replace-table')}\nCREATE OR REPLACE TABLE {new} AS\n{select};", f"CREATE TABLE IF NOT EXISTS {tgt} LIKE {new};"]
                    + audit(new) + [f"ALTER TABLE {tgt} SWAP WITH {new};  -- atomic metadata swap",
                                    f"DROP TABLE IF EXISTS {new};"])

    return Snowflake
