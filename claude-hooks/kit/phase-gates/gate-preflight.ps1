# gate-preflight.ps1 - PreToolUse gate: run preflight-checks.ps1 before a workflow starts and BLOCK it
# when a prerequisite is missing, so the gap surfaces up front instead of as failures mid-run.
#
# Wire (settings.json -> hooks.PreToolUse, matcher "Skill" - matchers are not globs):
#   powershell -NoProfile -ExecutionPolicy Bypass -File "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/phase-gates/gate-preflight.ps1"   (timeout 120)
# Config: gates.json "preflight": { "triggerSkills": [...], "cacheMinutes": 5, "checks": [...] }.
#
# WHY PreToolUse on Skill and not SubagentStart: SubagentStart cannot block (exit 2 becomes advisory
# text and the subagent runs anyway). The entry skill call is the first blockable tool use of a run.
# The gate self-limits: any skill not in triggerSkills exits 0 immediately.
# A PASS is cached per session for cacheMinutes so a burst of spawned agents does not re-pay for it.
# Fails CLOSED: missing config, missing checks script or any failed check blocks.

$ErrorActionPreference = 'Continue'
# An error in this script has to block: left alone, it could run on to exit 0.
trap {
    [Console]::Error.WriteLine("gate-preflight: BLOCKED. The check itself failed ($($_.Exception.Message)), so the call was not judged.")
    exit 2
}
. (Join-Path $PSScriptRoot '..\common\_KitCommon.ps1')

$GATE = 'gate-preflight'
$payloadObj = $null
if ([Console]::IsInputRedirected) { $payloadObj = Read-KitStdin -GateName $GATE }

$cfgPath = Join-Path $PSScriptRoot 'gates.json'
$cfg = Read-KitConfig -Path $cfgPath -GateName $GATE
$pcfg = Get-KitProp $cfg 'preflight'
$triggers = @(Get-KitProp $pcfg 'triggerSkills' @() | Where-Object { $_ -is [string] -and $_.Trim() })
$ttl = [double] (Get-KitProp $pcfg 'cacheMinutes' 5)

$sessionId = ''
if ($payloadObj) {
    $sessionId = [string] (Get-KitProp $payloadObj 'session_id' '')
    $skillName = ([string] (Get-KitProp (Get-KitProp $payloadObj 'tool_input') 'skill' '')).Trim()
    if (-not $skillName) {
        [Console]::Error.WriteLine("${GATE}: BLOCKED. Skill call with no readable tool_input.skill, so it cannot tell whether a run is starting.")
        exit 2
    }
    $armed = $false
    foreach ($t in $triggers) {
        if ([string]::Equals($t, $skillName, [System.StringComparison]::OrdinalIgnoreCase)) { $armed = $true; break }
    }
    if (-not $armed) { exit 0 }
}

$root = Get-KitProjectRoot -StartDir $PSScriptRoot
if (-not $root) { [Console]::Error.WriteLine("${GATE}: BLOCKED. No directory above $PSScriptRoot contains a .claude folder."); exit 2 }

$safeSession = if ($sessionId) { ($sessionId -replace '[^A-Za-z0-9_-]', '_') } else { '' }
$cacheFile = if ($safeSession) { Join-Path $root ".claude\preflight-cache\$safeSession.json" } else { $null }

if ($cacheFile -and (Test-Path -LiteralPath $cacheFile)) {
    try {
        $cached = Get-Content -LiteralPath $cacheFile -Raw | ConvertFrom-Json
        $parsed = [datetime]::MinValue
        if ([datetime]::TryParse([string] $cached.verifiedAt, [System.Globalization.CultureInfo]::InvariantCulture,
                [System.Globalization.DateTimeStyles]::AdjustToUniversal -bor [System.Globalization.DateTimeStyles]::AssumeUniversal, [ref] $parsed)) {
            $age = ((Get-Date).ToUniversalTime() - $parsed).TotalMinutes
            if ($age -ge 0 -and $age -lt $ttl) {
                Write-Host "${GATE}: PASSED (cached $([int]$age) min ago, TTL $ttl min)"
                exit 0
            }
        }
    } catch { }
    Remove-Item -LiteralPath $cacheFile -Force -ErrorAction SilentlyContinue
}

$checksScript = Join-Path $PSScriptRoot 'preflight-checks.ps1'
if (-not (Test-Path -LiteralPath $checksScript)) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. Preflight script not found: $checksScript")
    exit 2
}

$out = & powershell -NoProfile -ExecutionPolicy Bypass -File $checksScript -ConfigPath $cfgPath 2>&1
$code = $LASTEXITCODE
$text = ($out | ForEach-Object { "$_" }) -join "`n"
if ($code -ne 0) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. Preflight failed - fix these before starting the run:`n$text")
    exit 2
}
Write-Host $text
if ($cacheFile) {
    try {
        $dir = Split-Path $cacheFile -Parent
        if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        @{ verifiedAt = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') } | ConvertTo-Json | Set-Content -LiteralPath $cacheFile -Encoding utf8
    } catch { }
}
exit 0
