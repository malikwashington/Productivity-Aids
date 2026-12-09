# follow-up-on-stop.ps1 - SubagentStop hook: when an agent finishes, drop a pending marker on disk and
# hand the main session a "do this next" instruction (e.g. spawn the reviewer after the author).
# Advisory only - it never blocks; pair it with validate-output.ps1 when the work must also be checked.
#
# Wire (settings.json -> hooks.SubagentStop, matcher = the finishing agent's name exactly):
#   powershell -NoProfile -ExecutionPolicy Bypass -File "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/phase-gates/follow-up-on-stop.ps1"   (timeout 10)
# Config: gates.json "followUps".<agent-name>: { "message": "...", "markerDir": "out/state/pending" }.
# The marker records only agent type, session id and time - not the payload.

$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '..\common\_KitCommon.ps1')

$raw = [Console]::In.ReadToEnd()
$payload = $null
try { $payload = $raw | ConvertFrom-Json } catch { exit 0 }
$agent = [string] (Get-KitProp $payload 'agent_type' '')
if (-not $agent) { exit 0 }

$cfgPath = Join-Path $PSScriptRoot 'gates.json'
if (-not (Test-Path -LiteralPath $cfgPath)) { exit 0 }
try { $cfg = Get-Content -LiteralPath $cfgPath -Raw | ConvertFrom-Json } catch { exit 0 }
$follow = Get-KitProp $cfg 'followUps'
if (-not $follow -or ($follow.PSObject.Properties.Name -notcontains $agent)) { exit 0 }
$rule = $follow.$agent

$root = Get-KitProjectRoot -StartDir $PSScriptRoot
$markerDir = [string] (Get-KitProp $rule 'markerDir' '')
if ($root -and $markerDir) {
    try {
        $dir = Resolve-KitPath -Base $root -Path $markerDir
        if (Test-KitUnder -Path $dir -Prefix $root) {
            if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
            $ts = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ')
            @{ agentType = $agent; sessionId = [string] (Get-KitProp $payload 'session_id' ''); at = $ts } |
                ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $dir "followup-$agent-$ts.json") -Encoding utf8
        }
    } catch { }
}

$message = [string] (Get-KitProp $rule 'message' "$agent finished.")
@{
    hookSpecificOutput = @{
        hookEventName     = 'SubagentStop'
        additionalContext = $message
    }
} | ConvertTo-Json -Compress
exit 0
