-- query-profile extract for Databricks SQL warehouses. NOT EXECUTED by the module's tests.
-- system.query.history must be enabled by an account admin, and you need SELECT on it.
-- Cost: SQL warehouses bill DBUs per hour of warehouse uptime, so --cost-per-hour is an allocation of
-- that spend by query time, not a bill. For exact spend use system.billing.usage.
select
    statement_text                  as query_text,
    total_duration_ms               as duration_ms,
    read_bytes                      as bytes_scanned,
    executed_by                     as `user`,
    compute.warehouse_id            as role,
    start_time                      as started_at
from system.query.history
where start_time >= current_timestamp() - interval 7 days
  and execution_status = 'FINISHED'
  and statement_type in ('SELECT', 'INSERT', 'MERGE', 'UPDATE', 'DELETE');
