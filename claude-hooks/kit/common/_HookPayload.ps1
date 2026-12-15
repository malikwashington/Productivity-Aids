# _HookPayload.ps1 - shared stdin reader and verdict helpers for SubagentStop gates. Dot-source it.
#
# WHY: one wrong field name disables a SubagentStop gate silently - reading an absent field yields
# $null, and a gate that exits 0 on an empty read passes everything. Centralising the read makes the
# fail-closed behaviour impossible to forget in a new gate.
#
# Fields measured on a real SubagentStop payload (read defensively anyway; this is an observation,
# not a contract): agent_id, agent_transcript_path, agent_type, cwd, hook_event_name,
# last_assistant_message, permission_mode, session_id, stop_hook_active, transcript_path.
# There is no `output`, `tool_calls` or `stop_reason`.
#
# FAIL CLOSED: an unparseable payload or a missing last_assistant_message exits 2 with a reason.
# STDERR: on exit 2 the harness feeds STDERR back to the blocked subagent; stdout is discarded.
#
# Usage in a gate:
#   . (Join-Path $PSScriptRoot '..\common\_HookPayload.ps1')
#   $p = Read-SubagentPayload -GateName 'my-gate'
#   if (<bad>) { Deny-Subagent -GateName 'my-gate' -Failures @('...') -Remediation 'Do X next.' }
#   Approve-Subagent -GateName 'my-gate'

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '_KitCommon.ps1')

function Read-SubagentPayload {
    param([Parameter(Mandatory)] [string] $GateName)

    $stdinReader = New-Object System.IO.StreamReader(
        [Console]::OpenStandardInput(),
        (New-Object System.Text.UTF8Encoding($false, $false)),
        $false)
    $raw = $stdinReader.ReadToEnd()
    $maxChars = 1000000

    if ([string]::IsNullOrWhiteSpace($raw)) {
        [Console]::Error.WriteLine("${GateName}: BLOCKED - no hook payload on stdin. This gate grades a subagent's output and received nothing to grade; it fails closed. Check that it is registered on SubagentStop.")
        exit 2
    }

    # Same ceiling as Read-KitStdin: a SubagentStop hook that times out lets the agent stop unchecked.
    if ($raw.Length -gt $maxChars) {
        [Console]::Error.WriteLine("${GateName}: BLOCKED - hook payload is $($raw.Length) chars, over the $maxChars ceiling; refused rather than parsed. Shorten your final message.")
        exit 2
    }

    $payload = $null
    try {
        $payload = $raw | ConvertFrom-Json -ErrorAction Stop
    } catch {
        [Console]::Error.WriteLine("${GateName}: BLOCKED - hook payload is not valid JSON ($($_.Exception.Message)). A gate that cannot read the payload cannot certify the work.")
        exit 2
    }

    $notes = @()
    # A WRONG event is a registration error and is refused; an ABSENT field is tolerated and noted.
    if ($payload.PSObject.Properties.Name -contains 'hook_event_name') {
        $event_name = [string] $payload.hook_event_name
        if ($event_name -and $event_name -ne 'SubagentStop') {
            [Console]::Error.WriteLine("${GateName}: BLOCKED - wrong hook event (received '$event_name', expected 'SubagentStop'). This gate reads last_assistant_message, which only SubagentStop carries. Fix the registration in .claude/settings.json.")
            exit 2
        }
    } else {
        $notes += "hook_event_name absent from the payload; the event was not verified"
    }

    $text = $null
    if ($payload.PSObject.Properties.Name -contains 'last_assistant_message') {
        $text = $payload.last_assistant_message
    }
    if ([string]::IsNullOrWhiteSpace($text)) {
        $fields = ($payload.PSObject.Properties.Name | Sort-Object) -join ', '
        [Console]::Error.WriteLine("${GateName}: BLOCKED - payload carried no 'last_assistant_message', so there is nothing to validate. Fields present: $fields")
        exit 2
    }

    $prop = { param($name)
        if ($payload.PSObject.Properties.Name -contains $name) { [string] $payload.$name } else { '' }
    }

    $script:KitStopHookActive = [string]::Equals((& $prop 'stop_hook_active'), 'true', [System.StringComparison]::OrdinalIgnoreCase)
    $script:KitAgentType = & $prop 'agent_type'
    $script:KitSessionId = & $prop 'session_id'

    return @{
        Text           = [string] $text
        AgentType      = & $prop 'agent_type'
        AgentId        = & $prop 'agent_id'
        TranscriptPath = & $prop 'transcript_path'
        SessionId      = & $prop 'session_id'
        Cwd            = & $prop 'cwd'
        # Set when a stop hook already blocked in this cycle; lets a gate report once and get out of
        # the way instead of holding the agent in a loop it has no move against.
        StopHookActive = [bool] $script:KitStopHookActive
        Notes          = $notes
        Raw            = $payload
    }
}

# Exit 2 on SubagentStop keeps the subagent working with $Remediation as feedback (it keeps its
# context; it is not a respawn), so write $Remediation as an instruction to the agent.
function Deny-Subagent {
    param(
        [Parameter(Mandatory)] [string]   $GateName,
        [Parameter(Mandatory)] [string[]] $Failures,
        [Parameter(Mandatory)] [string]   $Remediation,
        [switch] $AlreadyBlocked
    )

    if (-not (Test-Path variable:script:KitStopHookActive)) { $script:KitStopHookActive = $false }
    if (-not (Test-Path variable:script:KitAgentType)) { $script:KitAgentType = '' }
    if (-not (Test-Path variable:script:KitSessionId)) { $script:KitSessionId = '' }
    if (-not $AlreadyBlocked -and $script:KitStopHookActive) { $AlreadyBlocked = $true }

    $numbered = ($Failures | ForEach-Object -Begin { $i = 0 } -Process { $i++; "  $i. $_" }) -join "`n"

    # A second refusal in the same cycle either loops or lapses to advisory silently. Print the
    # failures to stderr, record the lapse on disk so it is distinguishable from a pass, and exit 0.
    if ($AlreadyBlocked) {
        [Console]::Error.WriteLine("! ${GateName}: $($Failures.Count) issue(s) remain and this gate already blocked once in this cycle. NOT blocking again. THIS WORK IS UNVERIFIED.`n$numbered")
        try {
            $root = Get-KitProjectRoot -StartDir $PSScriptRoot
            if ($root) {
                $lapsePath = Join-Path $root '.claude\gate-lapses.jsonl'
                $marker = [ordered] @{
                    at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
                    gate = $GateName; agentType = $script:KitAgentType; sessionId = $script:KitSessionId
                    failures = @($Failures)
                } | ConvertTo-Json -Compress
                [System.IO.File]::AppendAllText($lapsePath, ($marker + "`n"), (New-Object System.Text.UTF8Encoding($false)))
            }
        } catch { }
        exit 0
    }

    [Console]::Error.WriteLine("${GateName}: BLOCKED - $($Failures.Count) issue(s) must be fixed before you finish.`n`n$numbered`n`n$Remediation")
    exit 2
}

function Approve-Subagent {
    param([Parameter(Mandatory)] [string] $GateName, [string[]] $Notes = @())
    Write-Host "[PASS] $GateName"
    foreach ($n in $Notes) { Write-Host "  - $n" }
    exit 0
}
