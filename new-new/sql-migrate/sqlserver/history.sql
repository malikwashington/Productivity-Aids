-- sql-migrate history table, SQL Server / Azure SQL. {table} is replaced with the configured history table.
-- success: 1 applied, 0 failed (blocks apply until repaired), 2 failed then cleared by repair.
IF OBJECT_ID(N'{table}', N'U') IS NULL
CREATE TABLE {table} (
    installed_rank INT            NOT NULL PRIMARY KEY,
    version        NVARCHAR(50)   NULL,
    description    NVARCHAR(200)  NOT NULL,
    type           NVARCHAR(20)   NOT NULL,
    script         NVARCHAR(1000) NOT NULL,
    checksum       NVARCHAR(64)   NULL,
    applied_by     NVARCHAR(100)  NOT NULL,
    applied_at     DATETIME2      NOT NULL,
    execution_ms   INT            NULL,
    success        TINYINT        NOT NULL,
    note           NVARCHAR(2000) NULL
);
