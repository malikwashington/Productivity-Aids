# _DevMode.ps1 - session-scoped "dev mode" marker shared by guard-write.ps1, guard-bash.sh (via
# guard_context.js) and dev-mode.ps1. Dot-source it; it is not a hook.
#
# Dev mode relaxes the guards for MAINTENANCE work by the main session only. It is:
#   - bound to ONE session id (another session never inherits it),
#   - time-limited (ttlMinutes, default 480),
#   - never granted to agents listed in guards.json "pipelineAgents".
# Settings come from ../guards/guards.json:  "devMode": { "markerPath": ..., "ttlMinutes": ... }
# Every failure to read the marker answers "off" - the safe direction.

$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '_KitCommon.ps1')

$script:DevDefaultTtlMinutes = 480
$script:DevDefaultMarkerRel = '.claude/guard-dev-mode.json'
$script:DevProjectRoot = Get-KitProjectRoot -StartDir $PSScriptRoot
$script:DevPipelineAgents = @()
$script:DevMarkerRel = $script:DevDefaultMarkerRel
$script:DevTtlMinutes = $script:DevDefaultTtlMinutes

try {
    $cfgPath = Join-Path $PSScriptRoot '..\guards\guards.json'
    if (Test-Path -LiteralPath $cfgPath) {
        $cfg = Get-Content -LiteralPath $cfgPath -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
        $agents = @(Get-KitProp $cfg 'pipelineAgents' @())
        # <placeholder> entries left from guards.example.json are not agents; guard-write.ps1 and
        # guard_context.js drop them too, so a half-filled config still counts as "no list".
        $script:DevPipelineAgents = [string[]] @($agents | Where-Object { $_ -is [string] -and $_.Trim() -and -not $_.StartsWith('<') })
        $dm = Get-KitProp $cfg 'devMode'
        $rel = [string] (Get-KitProp $dm 'markerPath' '')
        if ($rel) { $script:DevMarkerRel = $rel }
        $ttl = Get-KitProp $dm 'ttlMinutes'
        if ($ttl -and [int] $ttl -gt 0) { $script:DevTtlMinutes = [int] $ttl }
    }
} catch { }

function Get-DevMarkerPath {
    if ($env:GUARD_DEV_MARKER_PATH) { return $env:GUARD_DEV_MARKER_PATH }
    if (-not $script:DevProjectRoot) { return $null }
    return (Join-Path $script:DevProjectRoot $script:DevMarkerRel)
}

function Set-DevMode {
    param([AllowEmptyString()] [string] $SessionId)
    if (-not $SessionId) { return $null }
    $path = Get-DevMarkerPath
    if (-not $path) { return $null }
    try {
        $dir = Split-Path $path -Parent
        if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force -ErrorAction Stop | Out-Null }
        [pscustomobject] @{
            enabledAt  = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
            sessionId  = [string] $SessionId
            ttlMinutes = $script:DevTtlMinutes
        } | ConvertTo-Json | Set-Content -LiteralPath $path -Encoding utf8 -ErrorAction Stop
        return $path
    } catch { return $null }
}

function Clear-DevMode {
    $path = Get-DevMarkerPath
    if (-not $path -or -not (Test-Path $path)) { return $false }
    try { Remove-Item -LiteralPath $path -Force -ErrorAction Stop; return $true } catch { return $false }
}

function Get-DevModeState {
    param([AllowEmptyString()] [string] $SessionId)
    $result = @{ Present = $false; Active = $false; Reason = 'no marker'; ExpiresAt = $null; MinutesLeft = 0 }
    $path = Get-DevMarkerPath
    if (-not $path) { $result.Reason = 'no project root'; return $result }
    if (-not (Test-Path $path)) { return $result }
    $result.Present = $true
    $marker = $null
    try { $marker = Get-Content -LiteralPath $path -Raw -ErrorAction Stop | ConvertFrom-Json } catch {
        $result.Reason = 'marker unreadable'; return $result
    }
    $enabledRaw = [string] (Get-KitProp $marker 'enabledAt' '')
    if (-not $enabledRaw) { $result.Reason = 'marker has no enabledAt'; return $result }
    $enabledAt = [datetime]::MinValue
    if (-not [datetime]::TryParse($enabledRaw, [ref] $enabledAt)) { $result.Reason = 'enabledAt is not a date'; return $result }
    $ttlRaw = Get-KitProp $marker 'ttlMinutes'
    $ttl = if ($ttlRaw -and [int] $ttlRaw -gt 0) { [int] $ttlRaw } else { $script:DevTtlMinutes }
    $expires = $enabledAt.ToUniversalTime().AddMinutes($ttl)
    $now = (Get-Date).ToUniversalTime()
    $result.ExpiresAt = $expires.ToString('yyyy-MM-ddTHH:mm:ssZ')
    $result.MinutesLeft = [math]::Max(0, [int] ($expires - $now).TotalMinutes)
    if ($now -gt $expires) { $result.Reason = 'expired'; return $result }
    $markerSession = [string] (Get-KitProp $marker 'sessionId' '')
    if (-not $markerSession) { $result.Reason = 'marker has no session id'; return $result }
    if (-not $SessionId) { $result.Reason = 'call has no session id'; return $result }
    if ($markerSession -ne $SessionId) { $result.Reason = 'different session'; return $result }
    $result.Active = $true
    $result.Reason = 'active'
    return $result
}

# Pipeline agents never get dev mode. If no pipeline list is configured, NO subagent gets it either
# (an empty list cannot tell a pipeline agent from a maintenance one, so it answers the safe way).
function Test-DevMode {
    param(
        [AllowEmptyString()] [string] $SessionId,
        [AllowEmptyString()] [string] $AgentType,
        [switch] $OrchestratorOnly
    )
    if ($OrchestratorOnly -and $AgentType) { return $false }
    if ($AgentType -and ($script:DevPipelineAgents -contains $AgentType)) { return $false }
    if ($AgentType -and @($script:DevPipelineAgents).Count -eq 0) { return $false }
    return (Get-DevModeState -SessionId $SessionId).Active
}
