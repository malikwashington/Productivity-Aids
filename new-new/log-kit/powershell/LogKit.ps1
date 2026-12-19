<#
.SYNOPSIS
  LogKit.ps1 - Write-JsonLog: one JSON line per event, per ../SCHEMA.md, for PowerShell 5.1+.

.DESCRIPTION
  Answers "how does a scheduled PowerShell job log in the same schema as the services it calls?".
  Dot-source it, set the service identity once, then log:

    . .\LogKit.ps1
    Initialize-JsonLog -Service 'nightly-export' -Version '1.0.0' -Env 'prod' [-ConfigPath ..\log-kit.example.json]
    $cid = Set-LogCorrelation                      # mint, or -Id <from caller>, or -Traceparent <header>
    Write-JsonLog info 'export started' @{ event = 'export.start'; rows = 1200 }
    try { ... } catch { Write-JsonLog error 'export failed' @{ event = 'export.fail' } -ErrorRecord $_ }
    Invoke-WebRequest $url -Headers (Get-LogHeaders) # propagate X-Correlation-ID + traceparent

  Deny-listed keys and secret-looking values become [REDACTED] (same rules and config as the
  Python and Node variants). Output goes to stdout by default, or appended to -Path.
#>
Set-StrictMode -Version 2

$script:LogKit = @{
  Service = 'unknown-service'; Version = '0.0.0'; Env = 'local'; Level = 20; Path = $null
  CorrelationId = $null; SpanId = $null; ParentSpanId = $null
  DenyKeys = @('password','passwd','pwd','secret','token','authorization','api_key','apikey','cookie','set-cookie',
               'private_key','client_secret','credential','session','ssn','x-api-key')
  AllowKeys = @('token_count','tokens','input_tokens','output_tokens','session_count')
  Patterns = @(
    '\bbearer\s+[a-z0-9._~+/=-]{8,}',
    '\b(proxy-)?authorization\s*[:=]\s*\S+(\s+[a-z0-9._~+/=-]{8,})?',
    '\beyJ[a-z0-9_-]{5,}\.[a-z0-9_-]{5,}\.[a-z0-9_-]{5,}',
    '\bAKIA[0-9A-Z]{16}\b',
    '\bgh[pousr]_[a-z0-9]{30,}',
    '\bxox[abprs]-[a-z0-9-]{10,}',
    '\bsk-[a-z0-9_-]{20,}',
    '-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)',
    '\b(password|passwd|pwd|secret|token|api[_-]?key)\s*[=:]\s*[^\s,;&"'']+',
    '\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^@\s/]+@'
  )
}
$script:LogLevels = @{ debug = 10; info = 20; warn = 30; error = 40; fatal = 50 }

function ConvertTo-NormKey([string]$Key) { return ($Key.ToLowerInvariant() -replace '[-_\s]', '') }

function Initialize-JsonLog {
  param([Parameter(Mandatory)][string]$Service, [string]$Version = '0.0.0', [string]$Env = 'local',
        [ValidateSet('debug','info','warn','error','fatal')][string]$Level = 'info', [string]$Path, [string]$ConfigPath)
  $script:LogKit.Service = $Service; $script:LogKit.Version = $Version; $script:LogKit.Env = $Env
  $script:LogKit.Level = $script:LogLevels[$Level]; $script:LogKit.Path = $Path
  if ($ConfigPath) {
    $cfg = Get-Content -Raw -LiteralPath $ConfigPath | ConvertFrom-Json
    $r = $cfg.redaction
    if ($r) {
      if ($r.PSObject.Properties['deny_keys']) { $script:LogKit.DenyKeys = @($r.deny_keys) }
      if ($r.PSObject.Properties['allow_keys']) { $script:LogKit.AllowKeys = @($r.allow_keys) }
      if ($r.PSObject.Properties['value_patterns']) { $script:LogKit.Patterns = @($r.value_patterns) }
    }
  }
}

function Test-DeniedKey([string]$Key) {
  $n = ConvertTo-NormKey $Key
  foreach ($a in $script:LogKit.AllowKeys) { if ((ConvertTo-NormKey $a) -eq $n) { return $false } }
  foreach ($d in $script:LogKit.DenyKeys) { $dn = ConvertTo-NormKey $d; if ($dn -and $n.Contains($dn)) { return $true } }
  return $false
}

function Protect-LogText([string]$Text) {
  $out = $Text
  foreach ($p in $script:LogKit.Patterns) {
    $out = [regex]::Replace($out, $p, '[REDACTED]', [Text.RegularExpressions.RegexOptions]::IgnoreCase)
  }
  return $out
}

function Protect-LogValue($Value, [int]$Depth = 0) {
  if ($Depth -gt 8) { return '[TRUNCATED]' }
  if ($null -eq $Value) { return $null }
  if ($Value -is [string]) { return (Protect-LogText $Value) }
  if ($Value -is [bool] -or $Value -is [int] -or $Value -is [long] -or $Value -is [double] -or $Value -is [decimal]) { return $Value }
  if ($Value -is [System.Collections.IDictionary]) {
    $o = [ordered]@{}
    foreach ($k in $Value.Keys) { $o["$k"] = if (Test-DeniedKey "$k") { '[REDACTED]' } else { Protect-LogValue $Value[$k] ($Depth + 1) } }
    return $o
  }
  if ($Value -is [System.Collections.IEnumerable]) { return ,@($Value | ForEach-Object { Protect-LogValue $_ ($Depth + 1) }) }
  return (Protect-LogText "$Value")
}

function Set-LogCorrelation {
  param([string]$Id, [string]$Traceparent)
  $script:LogKit.ParentSpanId = $null
  if ($Id -and $Id -match '^[A-Za-z0-9._:-]{1,128}$') { $cid = $Id }
  elseif ($Traceparent -and $Traceparent.Trim().ToLower() -match '^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$' -and $Matches[1] -ne ('0' * 32)) {
    $cid = $Matches[1]; $script:LogKit.ParentSpanId = $Matches[2]
  } else { $cid = [Guid]::NewGuid().ToString('N') }
  $script:LogKit.CorrelationId = $cid
  $script:LogKit.SpanId = [Guid]::NewGuid().ToString('N').Substring(0, 16)
  return $cid
}

function Get-LogHeaders([hashtable]$Extra = @{}) {
  if (-not $script:LogKit.CorrelationId) { [void](Set-LogCorrelation) }
  $cid = $script:LogKit.CorrelationId
  if ($cid -match '^[0-9a-f]{32}$') { $trace = $cid } else {
    $sha = [Security.Cryptography.SHA256]::Create()
    $trace = (-join ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($cid)) | ForEach-Object { $_.ToString('x2') })).Substring(0, 32)
  }
  $h = @{} + $Extra
  $h['X-Correlation-ID'] = $cid
  $h['traceparent'] = "00-$trace-$($script:LogKit.SpanId)-01"
  return $h
}

function Write-JsonLog {
  [CmdletBinding()]
  param([Parameter(Mandatory, Position = 0)][ValidateSet('debug','info','warn','error','fatal')][string]$Level,
        [Parameter(Mandatory, Position = 1)][string]$Message,
        [Parameter(Position = 2)][hashtable]$Fields = @{},
        [System.Management.Automation.ErrorRecord]$ErrorRecord)
  if ($script:LogLevels[$Level] -lt $script:LogKit.Level) { return }
  $rec = [ordered]@{
    ts = [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'"); level = $Level; msg = (Protect-LogText $Message)
    service = $script:LogKit.Service; version = $script:LogKit.Version; env = $script:LogKit.Env
  }
  if ($script:LogKit.CorrelationId) {
    $rec.correlation_id = $script:LogKit.CorrelationId; $rec.span_id = $script:LogKit.SpanId
    if ($script:LogKit.ParentSpanId) { $rec.parent_span_id = $script:LogKit.ParentSpanId }
  }
  foreach ($k in $Fields.Keys) {
    if (@('ts','level','msg','service','version','env') -contains $k) { continue }
    $rec["$k"] = if (Test-DeniedKey "$k") { '[REDACTED]' } else { Protect-LogValue $Fields[$k] }
  }
  if ($ErrorRecord) {
    $rec['err.type'] = $ErrorRecord.Exception.GetType().Name
    $rec['err.msg'] = Protect-LogText $ErrorRecord.Exception.Message
    $rec['err.stack'] = Protect-LogText "$($ErrorRecord.ScriptStackTrace)"
  }
  $line = $rec | ConvertTo-Json -Compress -Depth 10
  if ($script:LogKit.Path) { [IO.File]::AppendAllText($script:LogKit.Path, $line + "`n", [Text.UTF8Encoding]::new($false)) }
  else { [Console]::Out.WriteLine($line) }
}
