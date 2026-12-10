# guard-sql.ps1 - PreToolUse gate: read-only SQL for Postgres / Redshift MCP query tools. Exit 0 = allow, 2 = block.
#
# Wire (settings.json -> hooks.PreToolUse, matcher = your SQL tool names exactly, e.g.
#   "mcp__<pg-server>__query|mcp__<redshift-server>__query"):
#   powershell -NoProfile -ExecutionPolicy Bypass -File "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/guards/guard-sql.ps1"   (timeout 10)
# Do NOT match list_schemas/describe_table-style tools: they carry no SQL and this gate would fail closed on them.
# Config: guards.json "sql" section (optional; defaults shown in guards.example.json).
#
# Rules:
#   1. One statement per call (a chained second statement is how UNLOAD / REFRESH slip past a
#      first-keyword check). Comments and string literals are stripped in ONE leftmost-wins pass,
#      so a comment cannot hide a chained statement from the multi-statement rule.
#   2. Leading keyword must be SELECT / WITH / EXPLAIN / SHOW.
#   3. Deny-listed tokens anywhere outside literals (DML, DDL, GRANT, COPY, UNLOAD, SELECT INTO,
#      row locks, admin/file/sleep/dblink functions, sequence mutators).
#   4. Dialect traps that return silently-wrong answers (Postgres pg_matviews.last_refresh,
#      Redshift stv_mv_info JOINs and un-TRIMmed name/schema compares, svv_table_info grants).
#   5. Unbounded scans: a SELECT with FROM needs a LIMIT/TOP/FETCH, an aggregate, GROUP BY, or a
#      non-vacuous WHERE (WHERE 1=1 / TRUE do not count). Catalog queries are exempt.
# Fails CLOSED on an unreadable payload or when no SQL field is found.

$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '..\common\_KitCommon.ps1')

$GATE = 'guard-sql'
$input_json = Read-KitStdin -GateName $GATE

$scfg = $null
$cfgPath = Join-Path $PSScriptRoot 'guards.json'
if (Test-Path -LiteralPath $cfgPath) { $scfg = Get-KitProp (Read-KitConfig -Path $cfgPath -GateName $GATE) 'sql' }
$sqlFields       = @(Get-KitProp $scfg 'sqlFields' @('sql', 'query', 'statement'))
$redshiftPattern = [string] (Get-KitProp $scfg 'redshiftToolPattern' 'redshift')
$postgresPattern = [string] (Get-KitProp $scfg 'postgresToolPattern' 'postgres')
$explainPattern  = [string] (Get-KitProp $scfg 'explainToolPattern' '__explain$')
$requireBounded  = [bool] (Get-KitProp $scfg 'requireBoundedScan' $true)

$tool_input = Get-KitProp $input_json 'tool_input'
$sql = $null
foreach ($field in $sqlFields) {
    $val = Get-KitProp $tool_input ([string] $field)
    if ($val) { $sql = [string] $val; break }
}
if (-not $sql) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. Could not extract SQL from tool_input (looked in: $($sqlFields -join ', ')).")
    exit 2
}

$norm = $sql -replace "(?s)('(?:[^']|'')*')|/\*.*?\*/|--[^\r\n]*", '$1 ' -replace '\s+', ' '
$norm = $norm.Trim()
$first = ($norm -split '\s+')[0].ToUpper()
$noLiterals = $norm -replace "'(?:[^']|'')*'", "''"

if ($noLiterals -match ';\s*\S') {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. More than one SQL statement in a single call. Issue each statement as its own tool call; a trailing semicolon on one statement is fine.")
    exit 2
}

if ($first -notin @('SELECT', 'WITH', 'EXPLAIN', 'SHOW')) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. Only SELECT/WITH/EXPLAIN/SHOW allowed. Got: $first")
    exit 2
}

$deny_pattern = '\b(INSERT|UPDATE|DELETE|MERGE|UPSERT|TRUNCATE|DROP|ALTER|CREATE|GRANT|REVOKE|VACUUM|REINDEX|CLUSTER|COPY|CALL|DO|LOCK|INTO|REFRESH\s+MATERIALIZED|FOR\s+(?:NO\s+KEY\s+)?UPDATE|FOR\s+(?:KEY\s+)?SHARE|pg_cancel_backend|pg_terminate_backend|pg_reload_conf|pg_advisory_lock|lo_export|lo_import|pg_read_file|pg_read_binary_file|pg_ls_dir|pg_stat_file|nextval|setval|pg_sleep[a-z_]*|dblink[a-z_]*)\b|\bUNLOAD\s*\('
if ($noLiterals -imatch $deny_pattern) {
    $hit = [regex]::Match($noLiterals, $deny_pattern, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase).Value
    [Console]::Error.WriteLine("${GATE}: BLOCKED. Denylisted token detected: $hit")
    exit 2
}

$tool_name       = [string] (Get-KitProp $input_json 'tool_name' '')
$is_redshift     = $tool_name -imatch $redshiftPattern
$is_postgres     = $tool_name -imatch $postgresPattern
$is_explain_tool = $tool_name -imatch $explainPattern

if ($is_postgres -and ($norm -imatch '\bpg_matviews\b') -and ($norm -imatch '\blast_refresh\b')) {
    [Console]::Error.WriteLine(@"
${GATE}: BLOCKED. pg_matviews has NO last_refresh column (columns: schemaname, matviewname, matviewowner,
tablespace, hasindexes, ispopulated, definition). Postgres exposes no per-MV refresh timestamp, so
freshness cannot come from the catalog. Instead compare SELECT MAX(<load_ts_col>) on the MV against
its base table(s), or read the refresh time from the orchestration side (job run history).
"@)
    exit 2
}

if ($is_redshift -and ($norm -imatch '\bstv_mv_info\b') -and ($norm -imatch '\bJOIN\b')) {
    [Console]::Error.WriteLine(@"
${GATE}: BLOCKED. stv_mv_info is LEADER-NODE-ONLY and cannot be joined to pg_class or any table.
Run two queries and correlate yourself:
  1) SELECT TRIM(schema) AS schema, TRIM(name) AS name, state, is_stale FROM stv_mv_info WHERE TRIM(schema) = '<schema>';
  2) SELECT n.nspname, c.relname, c.relkind, has_table_privilege(c.oid,'SELECT') AS can_select
     FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = '<schema>' AND c.relname = '<obj>';
"@)
    exit 2
}

if ($is_redshift -and ($norm -imatch '\bsvv_table_info\b')) {
    [Console]::Error.WriteLine(@"
${GATE}: BLOCKED. svv_table_info is usually permission-denied for a read-only role (a missing GRANT,
not a missing table). For EXISTENCE use pg_catalog.pg_class + has_table_privilege (0 rows = absent;
1 row + can_select false = exists, data denied). Do NOT use information_schema for existence: it is
privilege-filtered and returns ZERO ROWS WITH NO ERROR for objects you cannot read.
For row counts use SELECT COUNT(*) FROM <schema>.<obj>;
"@)
    exit 2
}

if ($is_redshift -and ($norm -imatch '\bstv_mv_info\b')) {
    $scratch = $norm -ireplace '\b[BR]?TRIM\s*\(\s*(?:[A-Za-z_][\w$]*\.)?"?(?:name|schema)"?\s*\)|\bTRIM\s*\(\s*(?:TRAILING|BOTH)\s+(?:'' +''\s+)?FROM\s+(?:[A-Za-z_][\w$]*\.)?"?(?:name|schema)"?\s*\)', 'TRIMMED_COL'
    $scratch = $scratch -ireplace '\b(?:L?TRIM)\s*\(\s*(?:(?:LEADING|TRAILING|BOTH)\s+(?:''[^'']*''\s+)?FROM\s+)?((?:[A-Za-z_][\w$]*\.)?"?(?:name|schema)"?)\s*\)', '$1'
    if ($scratch -imatch '(?:[A-Za-z_][\w$]*\.)?"?\b(?:name|schema)\b"?\s*(?:=|<>|!=|\bIN\b)') {
        [Console]::Error.WriteLine(@"
${GATE}: BLOCKED. stv_mv_info.name and .schema are space-padded CHAR columns: an equality/IN compare
against a trimmed literal matches NOTHING, silently - a false "does not exist".
Wrap the column in TRIM(): ... WHERE TRIM(name) = '<mv_name>'  (and TRIM() them in the SELECT list too).
"@)
        exit 2
    }
}

# EXPLAIN ANALYZE executes the statement it plans, so the bounded-scan rule judges its inner statement.
$explain_analyze = $false
$explain_inner_first = $first
if ($first -eq 'EXPLAIN') {
    $m = [regex]::Match($norm,
        '^EXPLAIN\b(.*?)\b(SELECT|WITH|INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE|COPY|UNLOAD|REFRESH)\b',
        [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    if ($m.Success -and $m.Groups[1].Value -imatch '\bANALY[SZ]E\b') {
        $explain_analyze = $true
        $explain_inner_first = $m.Groups[2].Value.ToUpper()
    }
}
$rule5_first = if ($explain_analyze) { $explain_inner_first } else { $first }

if ($requireBounded -and ($rule5_first -in @('SELECT', 'WITH')) -and -not $is_explain_tool) {
    $has_from  = $norm -imatch '\bFROM\b'
    $has_cap   = $norm -imatch '\b(?:LIMIT\b|TOP\s+\d+|FETCH\s+FIRST\b)'
    $has_agg   = $norm -imatch '\b(?:COUNT|SUM|AVG|MIN|MAX)\s*\('
    $has_group = $norm -imatch '\bGROUP\s+BY\b'
    $has_where = $false
    $where_parts = [regex]::Split($norm, '(?i)\bWHERE\b')
    for ($i = 1; $i -lt $where_parts.Count; $i++) {
        $residue = ($where_parts[$i] -split '(?i)\b(?:GROUP\s+BY|ORDER\s+BY|HAVING|WINDOW|LIMIT|OFFSET|FETCH\s+FIRST|UNION|INTERSECT|EXCEPT)\b')[0]
        $depth = 0
        for ($c = 0; $c -lt $residue.Length; $c++) {
            if ($residue[$c] -eq '(') { $depth++ }
            elseif ($residue[$c] -eq ')') {
                if ($depth -eq 0) { $residue = $residue.Substring(0, $c); break }
                $depth--
            }
        }
        $residue = $residue -replace '[()]', ' '
        $residue = $residue -replace '\bTRUE\b', ' '
        $residue = $residue -replace "('(?:[^']|'')*')\s*(?:=|<=|>=)\s*\1", ' '
        $residue = $residue -replace '(\d+(?:\.\d+)?)\s*(?:=|<=|>=)\s*\1\b', ' '
        $residue = $residue -replace '\b(?:AND|OR|NOT)\b', ' '
        if ($residue.Trim() -ne '') { $has_where = $true; break }
    }
    $is_metadata = $norm -imatch '\b(?:FROM|JOIN)\s+(?:information_schema|pg_catalog|pg_[a-z_]+|st[vl]_[a-z_]+|sv[vl]_[a-z_]+)\b'
    if ($has_from -and -not ($has_cap -or $has_agg -or $has_group -or $has_where -or $is_metadata)) {
        [Console]::Error.WriteLine(@"
${GATE}: BLOCKED. Unbounded scan - no LIMIT, no aggregate and no WHERE that bounds anything
(WHERE 1=1 / TRUE do not count). Add a real bound:
  ... LIMIT 1000
  ... WHERE <date_col> BETWEEN '<start>' AND '<end>'
  or ask for the summary: SELECT COUNT(*) / MAX(<date_col>) / <key>, COUNT(*) ... GROUP BY <key> LIMIT 50
Catalog queries (information_schema, pg_catalog, pg_*, stv_*, svv_*, stl_*, svl_*) are exempt.
"@)
        exit 2
    }
}

exit 0
