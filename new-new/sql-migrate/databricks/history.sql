-- sql-migrate history table, Databricks (Delta). {table} is replaced with the configured history table,
-- normally <catalog>.<schema>.schema_history.
-- success: 1 applied, 0 failed (blocks apply until repaired), 2 failed then cleared by repair.
CREATE TABLE IF NOT EXISTS {table} (
    installed_rank INT     NOT NULL,
    version        STRING,
    description    STRING  NOT NULL,
    type           STRING  NOT NULL,
    script         STRING  NOT NULL,
    checksum       STRING,
    applied_by     STRING  NOT NULL,
    applied_at     TIMESTAMP NOT NULL,
    execution_ms   INT,
    success        INT     NOT NULL,
    note           STRING
) USING DELTA;
