-- sql-migrate history table, Snowflake. {table} is replaced with the configured history table.
-- success: 1 applied, 0 failed (blocks apply until repaired), 2 failed then cleared by repair.
CREATE TABLE IF NOT EXISTS {table} (
    installed_rank INTEGER        NOT NULL PRIMARY KEY,
    version        VARCHAR(50),
    description    VARCHAR(200)   NOT NULL,
    type           VARCHAR(20)    NOT NULL,
    script         VARCHAR(1000)  NOT NULL,
    checksum       VARCHAR(64),
    applied_by     VARCHAR(100)   NOT NULL,
    applied_at     TIMESTAMP_NTZ  NOT NULL,
    execution_ms   INTEGER,
    success        SMALLINT       NOT NULL,
    note           VARCHAR(2000)
);
