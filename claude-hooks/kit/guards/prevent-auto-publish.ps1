# prevent-auto-publish.ps1 - PreToolUse gate: the MAIN session may not publish (attach/comment to a
# tracker, post an issue comment) on its own. Exit 0 = allow, 2 = block.
#
# Wire (settings.json -> hooks.PreToolUse, matcher "Bash", alongside guard-bash.sh; either can block):
#   powershell -NoProfile -ExecutionPolicy Bypass -File "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/guards/prevent-auto-publish.ps1"   (timeout 10)
# Config: guards.json "publish": { "patterns": [regex...], "guidance": "..." }.
#
# Direction is deliberate: a SUBAGENT running the publish script is doing what a human told it to
# after review; a publish the main loop issues mid-flow is one nobody asked for. The patterns match the
# whole command text, quoted spans included, so a command that merely mentions one is refused too.
# Fails CLOSED on an unreadable payload or config: a publish cannot be withdrawn once it exists.

$ErrorActionPreference = 'Continue'
# An error in this script has to block: left alone, it could run on to exit 0.
trap {
    [Console]::Error.WriteLine("prevent-auto-publish: BLOCKED. The check itself failed ($($_.Exception.Message)), so the call was not judged.")
    exit 2
}
. (Join-Path $PSScriptRoot '..\common\_KitCommon.ps1')

$GATE = 'prevent-auto-publish'
$input_json = Read-KitStdin -GateName $GATE
$cfg = Read-KitConfig -Path (Join-Path $PSScriptRoot 'guards.json') -GateName $GATE
$pcfg = Get-KitProp $cfg 'publish'
$patterns = @(Get-KitProp $pcfg 'patterns' @() | Where-Object { $_ -is [string] -and $_.Trim() })
if ($patterns.Count -eq 0) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. guards.json publish.patterns is empty, so this gate cannot tell a publish from anything else.")
    exit 2
}
$guidance = [string] (Get-KitProp $pcfg 'guidance' 'Publishing needs a human to run the sanctioned command after review.')

$bash_command = [string] (Get-KitProp (Get-KitProp $input_json 'tool_input') 'command' '')
if (-not $bash_command) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. The payload has no tool_input.command, so the call could not be judged.")
    exit 2
}

# agent_type is present only for SUBAGENT tool calls; absent for the main session.
$agent_type = [string] (Get-KitProp $input_json 'agent_type' '')
if (-not [string]::IsNullOrWhiteSpace($agent_type)) { exit 0 }

foreach ($p in $patterns) {
    try { $m = [regex]::Match($bash_command, $p, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase) } catch {
        [Console]::Error.WriteLine("${GATE}: BLOCKED. publish pattern does not compile: $p")
        exit 2
    }
    if ($m.Success) {
        [Console]::Error.WriteLine("${GATE}: BLOCKED. The command matches '$($m.Value)', which publishes outside this session.`n$guidance`nAuto-publishing bypasses human approval and is refused.")
        exit 2
    }
}
exit 0
