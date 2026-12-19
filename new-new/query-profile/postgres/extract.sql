-- query-profile extract for PostgreSQL. NOT EXECUTED by the module's tests.
-- Needs the pg_stat_statements extension (shared_preload_libraries + CREATE EXTENSION) and the
-- pg_read_all_stats role to see other users' query text.
-- pg_stat_statements is ALREADY aggregated and its text is already normalised ($1, $2 ...). Each row is
-- `calls` executions, so export the total time as duration_ms together with `calls`: query_profile.py
-- weights the percentiles by calls. Its p50/p95 are therefore percentiles of per-statement means,
-- not of individual executions.
-- Columns are total_exec_time/mean_exec_time on PG13+; on PG12 and older use total_time.
-- Bytes: shared_blks_read * block size (8192 by default) approximates bytes read from outside the buffer cache.
select
    s.query                                         as query_text,
    s.total_exec_time                               as duration_ms,
    s.calls                                         as calls,
    (s.shared_blks_read + s.shared_blks_hit) * current_setting('block_size')::bigint as bytes_scanned,
    r.rolname                                       as "user",
    d.datname                                       as role,
    null::timestamptz                               as started_at   -- not tracked; see pg_stat_statements_info.stats_reset
from pg_stat_statements s
join pg_roles r on r.oid = s.userid
join pg_database d on d.oid = s.dbid
where d.datname = current_database()
order by s.total_exec_time desc
limit 5000;
