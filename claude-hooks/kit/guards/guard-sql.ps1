# guard-sql.ps1 - PreToolUse gate: read-only SQL for Postgres / Redshift MCP query tools. Exit 0 = allow, 2 = block.
#
# Wire (settings.json -> hooks.PreToolUse, matcher = your SQL tool names exactly, e.g.
#   "mcp__<pg-server>__query|mcp__<redshift-server>__query"):
#   powershell -NoProfile -ExecutionPolicy Bypass -File "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/guards/guard-sql.ps1"   (timeout 10)
# Do NOT match list_schemas/describe_table-style tools: they carry no SQL and this gate would fail closed on them.
# Config: guards.json "sql" section (optional; defaults shown in guards.example.json).
#
# Rules:
#   0. SQL this script and the server could read differently is refused: a backslash before a quote,
#      $$ strings, nested comments, U&"..." names, anything left unclosed. Any of these can hide a
#      second statement. SQL over 100,000 characters is refused too: a hook that times out is
#      killed and the call goes through.
#   1. One statement per call (a chained second statement is how UNLOAD / REFRESH slip past a
#      first-keyword check). Strings, quoted names and comments are read in ONE leftmost-wins pass,
#      so none of them can hide a chained statement from the multi-statement rule.
#   2. Leading keyword must be SELECT / WITH / EXPLAIN / SHOW.
#   3. Deny-listed tokens anywhere outside literals (DML, DDL, GRANT, COPY, UNLOAD, SELECT INTO,
#      row locks, admin/file/sleep/dblink functions, sequence mutators, functions that run SQL
#      passed to them as a string).
#   4. Dialect traps that return silently-wrong answers (Postgres pg_matviews.last_refresh,
#      Redshift stv_mv_info JOINs and un-TRIMmed name/schema compares, svv_table_info grants).
#   5. Unbounded scans: a SELECT with FROM needs a LIMIT/TOP/FETCH, an aggregate, GROUP BY, or a
#      non-vacuous WHERE (WHERE 1=1 / TRUE do not count). Catalog queries are exempt.
# Fails CLOSED on an unreadable payload or when no SQL field is found.
#
# This reads text; it does not enforce anything on the server. A function with an ordinary name can
# still write. Give the MCP server a read-only role as well.

$ErrorActionPreference = 'Continue'
# Any exit code but 2 lets the call through, so an error in this script has to block.
trap {
    [Console]::Error.WriteLine("guard-sql: BLOCKED. The check itself failed ($($_.Exception.Message)), so the SQL was not judged.")
    exit 2
}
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

if ($sql.Length -gt 100000) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. The SQL is $($sql.Length) characters, over the 100000 ceiling; refused rather than checked.")
    exit 2
}

# One pass over every construct that can contain a quote, a semicolon or a comment marker. The
# alternatives are tried at each position, so whichever construct opens first wins.
$tokenPattern = @'
(?<str>(?>'(?:[^']|'')*)(?<strEnd>'?))|(?<uid>(?<![\w$])[Uu]&")|(?<name>"[^"]*(?<nameEnd>"?))|(?<line>--[^\r\n]*)|(?<block>(?s:/\*.*?(?:(?<blockEnd>\*/)|\z)))|(?<dollar>\$(?:[^\s$'"\d][^\s$'"]*)?\$)
'@
$unsure   = $null
$literals = New-Object 'System.Collections.Generic.Dictionary[string,int]' ([System.StringComparer]::Ordinal)
$normSb   = New-Object System.Text.StringBuilder   # comments removed, strings kept
$codeSb   = New-Object System.Text.StringBuilder   # strings emptied, quoted names kept
$shapeSb  = New-Object System.Text.StringBuilder   # strings and quoted names replaced by 'L1', "L2"
$pos = 0
foreach ($m in [regex]::Matches($sql, $tokenPattern.Trim())) {
    $between = $sql.Substring($pos, $m.Index - $pos)
    [void] $normSb.Append($between); [void] $codeSb.Append($between); [void] $shapeSb.Append($between)
    $pos = $m.Index + $m.Length
    $text = $m.Value

    if ($m.Groups['line'].Success -or $m.Groups['block'].Success) {
        if ($m.Groups['block'].Success) {
            if (-not $m.Groups['blockEnd'].Success) { $unsure = 'a comment that is never closed'; break }
            if ($text.IndexOf('/*', 2, [System.StringComparison]::Ordinal) -ge 0) { $unsure = 'a comment inside a comment'; break }
        }
        [void] $normSb.Append(' '); [void] $codeSb.Append(' '); [void] $shapeSb.Append(' ')
        continue
    }
    if ($m.Groups['dollar'].Success) { $unsure = 'a dollar-quoted string'; break }
    if ($m.Groups['uid'].Success) { $unsure = 'a U&"..." name, which can spell any name in escapes'; break }

    if (-not $literals.ContainsKey($text)) { $literals[$text] = $literals.Count + 1 }
    $label = "L$($literals[$text])"
    [void] $normSb.Append($text)
    if ($m.Groups['str'].Success) {
        # Redshift and E'' strings read \' as a quote character; a standard Postgres string ends there.
        if ($text -match "(?<!\\)(?:\\\\)*\\'") { $unsure = 'a backslash before a quote in a string (use chr(92) for the backslash, or another ESCAPE character)'; break }
        if ($m.Groups['strEnd'].Length -eq 0) { $unsure = 'a string that is never closed'; break }
        [void] $codeSb.Append("''"); [void] $shapeSb.Append("'$label'")
    } else {
        if ($m.Groups['nameEnd'].Length -eq 0) { $unsure = 'a quoted name that is never closed'; break }
        [void] $codeSb.Append($text); [void] $shapeSb.Append("`"$label`"")
    }
}
if ($unsure) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. The SQL contains $unsure. The server may read it differently from this check, which could hide a second statement. Rewrite it without that.")
    exit 2
}
$tail = $sql.Substring($pos)
[void] $normSb.Append($tail); [void] $codeSb.Append($tail); [void] $shapeSb.Append($tail)

$norm       = ($normSb.ToString() -replace '\s+', ' ').Trim()
$noLiterals = ($codeSb.ToString() -replace '\s+', ' ').Trim()
$shape      = ($shapeSb.ToString() -replace '\s+', ' ').Trim()
$first = ($noLiterals -split '\s+')[0].ToUpper()

if ($noLiterals -match ';\s*\S') {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. More than one SQL statement in a single call. Issue each statement as its own tool call; a trailing semicolon on one statement is fine.")
    exit 2
}

if ($first -notin @('SELECT', 'WITH', 'EXPLAIN', 'SHOW')) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. Only SELECT/WITH/EXPLAIN/SHOW allowed. Got: $first")
    exit 2
}

$deny_pattern = '\b(INSERT|UPDATE|DELETE|MERGE|UPSERT|TRUNCATE|DROP|ALTER|CREATE|GRANT|REVOKE|VACUUM|REINDEX|CLUSTER|COPY|CALL|DO|LOCK|INTO|REFRESH\s+MATERIALIZED|FOR\s+(?:NO\s+KEY\s+)?UPDATE|FOR\s+(?:KEY\s+)?SHARE|pg_cancel_backend|pg_terminate_backend|pg_reload_conf|pg_advisory_lock|lo_export|lo_import|pg_read_file|pg_read_binary_file|pg_ls_dir|pg_stat_file|nextval|setval|pg_sleep[a-z_]*|dblink[a-z_]*)\b|\bUNLOAD\s*\(' +
    '|\b(?:set_config|pg_notify|pg_switch_wal|pg_rotate_logfile|pg_(?:try_)?advisory_[a-z_]+|lo_[a-z_]+|lowrite|ts_stat|ts_rewrite|query_to_xml[a-z_]*|crosstab[a-z0-9_]*|connectby|xpath_table)"?\s*\('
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
    if ($scratch -imatch '\b(?:name|schema)\b"?\s*(?:=|<>|!=|\bIN\b)') {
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
    $has_from  = $shape -imatch '\bFROM\b'
    $has_cap   = $shape -imatch '\b(?:LIMIT\b|TOP\s+\d+|FETCH\s+FIRST\b)'
    $has_agg   = $shape -imatch '\b(?:COUNT|SUM|AVG|MIN|MAX)\s*\('
    $has_group = $shape -imatch '\bGROUP\s+BY\b'
    $has_where = $false
    $where_parts = [regex]::Split($shape, '(?i)\bWHERE\b')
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
        $residue = $residue -replace '(?<![\d.])((?>\d+(?:\.\d+)?))\s*(?:=|<=|>=)\s*\1\b', ' '
        $residue = $residue -replace '\b(?:AND|OR|NOT)\b', ' '
        if ($residue.Trim() -ne '') { $has_where = $true; break }
    }
    $is_metadata = $shape -imatch '\b(?:FROM|JOIN)\s+(?:information_schema|pg_catalog|pg_[a-z_]+|st[vl]_[a-z_]+|sv[vl]_[a-z_]+)\b'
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
