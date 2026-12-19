<#
.SYNOPSIS
  service.ps1 - the service-skeleton operational contract on System.Net.HttpListener.

.DESCRIPTION
  Answers "can I put a health-checked endpoint in front of a Windows-only job or agent with nothing
  but in-box PowerShell 5.1?". Serves only the three contract endpoints:

    GET /healthz   200 {"status":"ok"}
    GET /readyz    200|503 {"status":"ready|not_ready","checks":[{"name","ok","ms","detail"}]}
    GET /version   {"name","version","commit","build_time"}

  JSON-lines logs on stdout, correlation id from X-Correlation-ID / traceparent / minted and echoed.
  Readiness checks are scriptblocks returning $true/$false or @($ok, "detail").
  Ctrl+C or a stop file (-StopFile) flips /readyz to not_ready, waits -DrainDelayS, then stops.

.PARAMETER Port            Port to listen on (default 8080). Prefix is http://localhost:<port>/.
.PARAMETER Prefix          Full HttpListener prefix; overrides -Port (http://+:<port>/ needs a urlacl).
.PARAMETER StopFile        When this file appears the service shuts down gracefully (useful under a
                           service wrapper that cannot deliver Ctrl+C).
.PARAMETER MaxRequests     Stop after N requests (tests). 0 = unlimited.

.NOTES
  Exit codes: 0 clean shutdown, 2 invalid parameters or the prefix could not be bound.
  Env overrides: SERVICE_NAME SERVICE_VERSION SERVICE_COMMIT SERVICE_BUILD_TIME SERVICE_ENV.
#>
[CmdletBinding()]
param(
  [int]$Port = 8080,
  [string]$Prefix = "",
  [string]$Name = "example-service",
  [string]$Version = "0.0.0",
  [string]$Commit = "unknown",
  [string]$BuildTime = "unknown",
  [string]$EnvName = "local",
  [double]$DrainDelayS = 0,
  [string]$StopFile = "",
  [int]$MaxRequests = 0
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

foreach ($pair in @(@('SERVICE_NAME','Name'), @('SERVICE_VERSION','Version'), @('SERVICE_COMMIT','Commit'),
                    @('SERVICE_BUILD_TIME','BuildTime'), @('SERVICE_ENV','EnvName'))) {
  $v = [Environment]::GetEnvironmentVariable($pair[0])
  if ($v) { Set-Variable -Name $pair[1] -Value $v }
}
$errors = @()
if ($Name -notmatch '^[a-z][a-z0-9-]{0,62}$') { $errors += "name: lowercase letters, digits and '-'" }
if ($Port -lt 1 -or $Port -gt 65535) { $errors += "port: must be 1..65535" }
foreach ($k in 'Version','Commit','BuildTime','EnvName') {
  if (-not (Get-Variable -Name $k -ValueOnly)) { $errors += "${k}: must be non-empty" }
}
if ($errors.Count) { $errors | ForEach-Object { [Console]::Error.WriteLine("config error: $_") }; exit 2 }
if (-not $Prefix) { $Prefix = "http://localhost:$Port/" }

$script:Draining = $false
# Replace with real dependency checks. Each returns $true/$false or @($ok, "detail").
$ReadyChecks = [ordered]@{
  config_loaded = { $true }
}

function Write-Log([string]$Level, [string]$Msg, [hashtable]$Fields = @{}) {
  $rec = [ordered]@{
    ts = [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'"); level = $Level; msg = $Msg
    service = $Name; version = $Version; env = $EnvName
  }
  foreach ($k in $Fields.Keys) { if ($null -ne $Fields[$k]) { $rec[$k] = $Fields[$k] } }
  [Console]::Out.WriteLine(($rec | ConvertTo-Json -Compress -Depth 5))
}

function Get-CorrelationId($Request) {
  $cid = "$($Request.Headers['X-Correlation-ID'])".Trim()
  if ($cid -match '^[A-Za-z0-9._:-]{1,128}$') { return $cid }
  $tp = "$($Request.Headers['traceparent'])".Trim().ToLower()
  if ($tp -match '^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$' -and $Matches[1] -ne ('0' * 32)) { return $Matches[1] }
  return [Guid]::NewGuid().ToString('N')
}

function Invoke-ReadyChecks {
  $out = @()
  if ($script:Draining) { $out += [ordered]@{ name = 'shutdown'; ok = $false; ms = 0; detail = 'draining' } }
  foreach ($n in $ReadyChecks.Keys) {
    $sw = [Diagnostics.Stopwatch]::StartNew(); $ok = $false; $detail = ''
    try {
      $r = & $ReadyChecks[$n]
      if ($r -is [array]) { $ok = [bool]$r[0]; $detail = "$($r[1])" } else { $ok = [bool]$r }
    } catch { $ok = $false; $detail = "$($_.Exception.GetType().Name): $($_.Exception.Message)" }
    $out += [ordered]@{ name = $n; ok = $ok; ms = [Math]::Round($sw.Elapsed.TotalMilliseconds, 2); detail = $detail }
  }
  return ,$out
}

function Send-Json($Context, [int]$Status, $Body, [string]$Cid) {
  $json = $Body | ConvertTo-Json -Compress -Depth 6
  $bytes = [Text.Encoding]::UTF8.GetBytes($json)
  $resp = $Context.Response
  $resp.StatusCode = $Status
  $resp.ContentType = 'application/json'
  $resp.Headers['X-Correlation-ID'] = $Cid
  $resp.Headers['Cache-Control'] = 'no-store'
  if ($script:Draining) { $resp.KeepAlive = $false }
  $resp.ContentLength64 = $bytes.Length
  $resp.OutputStream.Write($bytes, 0, $bytes.Length)
  $resp.OutputStream.Close()
}

$listener = New-Object System.Net.HttpListener
$listener.Prefixes.Add($Prefix)
try { $listener.Start() } catch {
  [Console]::Error.WriteLine("cannot bind ${Prefix}: $($_.Exception.Message) (a non-localhost prefix needs: netsh http add urlacl)")
  exit 2
}
Write-Log 'info' "listening on $Prefix" @{ event = 'startup' }
try { [Console]::TreatControlCAsInput = $false } catch { }  # no console under a service wrapper
$served = 0
try {
  while ($listener.IsListening) {
    $async = $listener.BeginGetContext($null, $null)
    while (-not $async.AsyncWaitHandle.WaitOne(250)) {
      if ($StopFile -and (Test-Path -LiteralPath $StopFile)) { $script:Draining = $true; break }
    }
    if ($script:Draining -and -not $async.IsCompleted) { break }
    $ctx = $listener.EndGetContext($async)
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $req = $ctx.Request
    $cid = Get-CorrelationId $req
    $path = $req.Url.AbsolutePath
    $status = 500
    try {
      if (@('/healthz', '/readyz', '/version') -notcontains $path) { $status = 404; Send-Json $ctx 404 @{ error = 'not found' } $cid }
      elseif ($req.HttpMethod -ne 'GET') { $ctx.Response.Headers['Allow'] = 'GET'; $status = 405; Send-Json $ctx 405 @{ error = 'method not allowed' } $cid }
      elseif ($path -eq '/healthz') { $status = 200; Send-Json $ctx 200 ([ordered]@{ status = 'ok' }) $cid }
      elseif ($path -eq '/version') {
        $status = 200
        Send-Json $ctx 200 ([ordered]@{ name = $Name; version = $Version; commit = $Commit; build_time = $BuildTime }) $cid
      } else {
        $checks = Invoke-ReadyChecks
        $ok = @($checks | Where-Object { -not $_.ok }).Count -eq 0
        $status = if ($ok) { 200 } else { 503 }
        Send-Json $ctx $status ([ordered]@{ status = $(if ($ok) { 'ready' } else { 'not_ready' }); checks = $checks }) $cid
      }
    } catch {
      Write-Log 'error' "handler failed" @{ 'err.type' = $_.Exception.GetType().Name; 'err.msg' = $_.Exception.Message; correlation_id = $cid }
      try { Send-Json $ctx 500 @{ error = 'internal error' } $cid } catch { }
    }
    $level = if ($status -ge 500) { 'error' } elseif ($status -ge 400) { 'warn' } else { 'info' }
    Write-Log $level "$($req.HttpMethod) $path $status" @{ event = 'http.request'; correlation_id = $cid; method = $req.HttpMethod; path = $path; status = $status; duration_ms = [Math]::Round($sw.Elapsed.TotalMilliseconds, 2) }
    $served++
    if ($MaxRequests -gt 0 -and $served -ge $MaxRequests) { break }
  }
} finally {
  $script:Draining = $true
  Write-Log 'info' 'shutdown: readiness off' @{ event = 'shutdown.begin' }
  Start-Sleep -Milliseconds ([int]($DrainDelayS * 1000))
  $listener.Stop(); $listener.Close()
  Write-Log 'info' 'shutdown: complete' @{ event = 'shutdown.end'; served = $served }
}
exit 0
