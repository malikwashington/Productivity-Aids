# dev-mode.ps1 - UserPromptSubmit hook that toggles session-scoped dev mode for the guards.
#
# Type in the prompt:  /dev        turn on for this session (expires after devMode.ttlMinutes)
#                      /dev off    turn off
#                      /dev status show state
# Any other prompt returns after one regex with no disk I/O.
#
# Wire (settings.json -> hooks.UserPromptSubmit, no matcher):
#   powershell -NoProfile -ExecutionPolicy Bypass -File "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/guards/dev-mode.ps1"

$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '..\common\_DevMode.ps1')

$stdinReader = New-Object System.IO.StreamReader(
    [Console]::OpenStandardInput(),
    (New-Object System.Text.UTF8Encoding($false, $false)),
    $false)
$raw = $stdinReader.ReadToEnd()
$prompt = $null
$sessionId = $null
if ($raw) {
    try {
        $payload = $raw | ConvertFrom-Json
        $prompt = [string] (Get-KitProp $payload 'prompt' '')
        $sessionId = [string] (Get-KitProp $payload 'session_id' '')
    } catch { $prompt = $null }
}
if (-not $prompt) { exit 0 }

$m = [regex]::Match($prompt, '(?m)^\s*/dev\b[ \t]*(?<arg>[a-z]*)')
if (-not $m.Success) { exit 0 }

switch ($m.Groups['arg'].Value.ToLowerInvariant()) {
    'off' {
        $null = Clear-DevMode
        Write-Host "GUARD_DEV_MODE=off"
        exit 0
    }
    'status' {
        $state = Get-DevModeState -SessionId $sessionId
        Write-Host "GUARD_DEV_MODE=$(if ($state.Active) { 'on' } else { 'off' })"
        Write-Host "i $($state.Reason)$(if ($state.Active) { ", $($state.MinutesLeft) min left" })"
        exit 0
    }
    default {
        $path = Set-DevMode -SessionId $sessionId
        if (-not $path) { Write-Host "GUARD_DEV_MODE=off (marker not written)"; exit 0 }
        Write-Host "GUARD_DEV_MODE=on"
        exit 0
    }
}
