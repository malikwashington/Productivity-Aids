-- query-profile extract for Redshift. NOT EXECUTED by the module's tests: review, then run with your
-- approved client (psql/rsql) and export the result as CSV for `query_profile.py profile --in`.
-- Output columns match query_profile.py's defaults: query_text, duration_ms, bytes_scanned, user, role, started_at.

-- Serverless and provisioned (newer patch levels): SYS_QUERY_HISTORY. elapsed_time is in MICROseconds.
-- query_text there is truncated at 4000 chars, which is enough to fingerprint.
select
    query_text,
    elapsed_time / 1000.0              as duration_ms,
    returned_bytes                     as bytes_scanned,   -- no scanned-bytes column here; see SYS_QUERY_DETAIL for per-step bytes
    user_id::varchar                   as "user",           -- join pg_user on usesysid for names if you are allowed to
    query_type                         as role,
    start_time                         as started_at
from sys_query_history
where start_time >= dateadd(day, -7, getdate())
  and status = 'success'
  and query_type in ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'CTAS', 'UNLOAD');

-- Provisioned clusters, older pattern: STL_QUERY + STL_QUERYTEXT (text is split into 200-char rows).
-- STL tables keep only ~2-5 days. LISTAGG has a 64K limit; long statements are cut, which is fine for a fingerprint.
-- with txt as (
--     select query, listagg(text) within group (order by sequence) as query_text
--     from stl_querytext group by query
-- )
-- select t.query_text,
--        datediff(ms, q.starttime, q.endtime) as duration_ms,
--        coalesce(s.bytes, 0)                 as bytes_scanned,
--        u.usename                            as "user",
--        q.label                              as role,
--        q.starttime                          as started_at
-- from stl_query q
-- join txt t on t.query = q.query
-- left join (select query, sum(bytes) as bytes from stl_scan group by query) s on s.query = q.query
-- left join pg_user u on u.usesysid = q.userid
-- where q.starttime >= dateadd(day, -2, getdate()) and q.aborted = 0;
