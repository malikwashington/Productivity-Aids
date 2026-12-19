-- query-profile extract for Snowflake. NOT EXECUTED by the module's tests.
-- ACCOUNT_USAGE.QUERY_HISTORY lags up to ~45 minutes and needs a role granted IMPORTED PRIVILEGES on the
-- SNOWFLAKE database (or a governed view over it). For the last 7 days with no lag and less privilege, use
-- the INFORMATION_SCHEMA.QUERY_HISTORY() table function instead.
-- Cost: Snowflake bills warehouse time, not bytes, so profile with --cost-per-hour <credit price x credits/hour of the size>.
select
    query_text,
    total_elapsed_time      as duration_ms,      -- already milliseconds
    bytes_scanned,
    user_name               as "user",
    role_name               as role,
    start_time              as started_at,
    warehouse_name,
    query_tag
from snowflake.account_usage.query_history
where start_time >= dateadd(day, -7, current_timestamp())
  and execution_status = 'SUCCESS'
  and warehouse_name is not null;               -- metadata-only queries use no warehouse
