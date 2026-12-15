# guard-write.ps1 - PreToolUse gate for Write/Edit/MultiEdit/NotebookEdit. Exit 0 = allow, 2 = block.
#
# Wire (settings.json -> hooks.PreToolUse, matcher "Write|Edit|MultiEdit|NotebookEdit"):
#   powershell -NoProfile -ExecutionPolicy Bypass -File "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/guards/guard-write.ps1"   (timeout 10)
# Config: guards.json "write" section and "pipelineAgents" (see guards.example.json).
#
# Rules, in order:
#   1. agentAllowFiles  - an agent listed here may write ONLY those exact file names (allow-list:
#                         a similar name such as report-v2.html is refused too).
#   2. pipelineAgents   - may not write executable scripts (write.scriptExtensions).
#   3. agentDeniedFiles - no agent may write a file matching these wildcards (ledgers, computed
#                         values, run identity - artifacts a gate trusts because no agent wrote them).
#   4. agentConfine     - an agent listed here may write only under its roots, never protectedFiles.
#   5. Everyone else    - writes only under write.allowedRoots (project-relative; a root that
#                         resolves outside the project is ignored). The main session may not drop
#                         scripts into those output trees unless dev mode is on.
#   6. Dev mode (main session / non-pipeline agents): anywhere inside the project, plus
#      ~/.claude/projects and ~/.claude/plans for the main session. Never outside the project.
# The project root is found by walking up from this file, never from the payload, so a caller
# cannot move the boundary. Every failure to compute the boundary BLOCKS.

$ErrorActionPreference = 'Continue'
# An error in this script has to block: left alone, it could run on to exit 0.
trap {
    [Console]::Error.WriteLine("guard-write: BLOCKED. The check itself failed ($($_.Exception.Message)), so the call was not judged.")
    exit 2
}
. (Join-Path $PSScriptRoot '..\common\_KitCommon.ps1')
. (Join-Path $PSScriptRoot '..\common\_DevMode.ps1')

$GATE = 'guard-write'
$input_json = Read-KitStdin -GateName $GATE

$repo_root = Get-KitProjectRoot -StartDir $PSScriptRoot
if (-not $repo_root) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. No directory above $PSScriptRoot contains a .claude folder, so no boundary can be computed.")
    exit 2
}
$cfg = Read-KitConfig -Path (Join-Path $PSScriptRoot 'guards.json') -GateName $GATE
$wcfg = Get-KitProp $cfg 'write'
if (-not $wcfg) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. guards.json has no 'write' section, so nothing is writable.")
    exit 2
}
$pipelineAgents = @(Get-KitProp $cfg 'pipelineAgents' @() | Where-Object { $_ -is [string] -and -not $_.StartsWith('<') })
$scriptExtensions = @(Get-KitProp $wcfg 'scriptExtensions' @('.py', '.sh', '.ps1', '.js', '.mjs', '.cjs', '.bash', '.zsh')) | ForEach-Object { ([string] $_).ToLowerInvariant() }

$session_id = [string] (Get-KitProp $input_json 'session_id' '')
$agent_type = [string] (Get-KitProp $input_json 'agent_type' '')
$tool_input = Get-KitProp $input_json 'tool_input'

$file_path = $null
foreach ($field in @('file_path', 'path', 'notebook_path')) {
    $val = Get-KitProp $tool_input $field
    if ($val) { $file_path = [string] $val; break }
}
if (-not $file_path) {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. Missing file_path in tool_input.")
    exit 2
}

# The payload cwd is used ONLY to resolve a relative file_path; a wrong answer there can only block.
$base = [string] (Get-KitProp $input_json 'cwd' '')
if (-not $base) { $base = $repo_root }
try { $abs = Resolve-KitPath -Base $base -Path $file_path } catch {
    [Console]::Error.WriteLine("${GATE}: BLOCKED. Could not resolve path: $file_path")
    exit 2
}
$leaf = [System.IO.Path]::GetFileName($abs)
$extension = [System.IO.Path]::GetExtension($leaf).ToLowerInvariant()

function Block([string] $msg) { [Console]::Error.WriteLine("${GATE}: BLOCKED. $msg"); exit 2 }

# 0. The dev-mode marker and the preflight cache are written by hooks for the person. An agent that
#    wrote them could turn dev mode on, stretch its TTL, or skip preflight. guard-bash.sh protects them too.
$marker = Get-DevMarkerPath
$preflightCache = [System.IO.Path]::GetFullPath((Join-Path $repo_root '.claude/preflight-cache'))
if (($marker -and (Test-KitUnder -Path $abs -Prefix ([System.IO.Path]::GetFullPath($marker)))) -or (Test-KitUnder -Path $abs -Prefix $preflightCache)) {
    Block "This file is written by the dev-mode and preflight hooks, never by a tool call.`n  target: $abs`nType /dev to turn dev mode on."
}

# 1. Per-agent file allow-list.
$allowFiles = Get-KitProp $wcfg 'agentAllowFiles'
if ($agent_type -and $allowFiles -and ($allowFiles.PSObject.Properties.Name -contains $agent_type)) {
    $rule = $allowFiles.$agent_type
    $files = @(Get-KitProp $rule 'files' @())
    if ($files -notcontains $leaf) {
        Block "Agent '$agent_type' may only write $($files -join ', ').`n  target: $abs`n$(Get-KitProp $rule 'reason' '')`nThis is an allow-list: a name merely SIMILAR to a permitted one is a new artifact nobody reads, not a permitted one."
    }
}

# 2. Pipeline agents never write executable scripts.
if ($agent_type -and ($pipelineAgents -contains $agent_type) -and ($scriptExtensions -contains $extension)) {
    Block "Pipeline agents may not write executable script files.`n  agent: $agent_type`n  target: $abs`nPersist data as JSON/JSONL/text instead."
}

# 3. Files no agent may author.
if ($agent_type) {
    foreach ($d in @(Get-KitProp $wcfg 'agentDeniedFiles' @())) {
        $pattern = [string] (Get-KitProp $d 'pattern' '')
        if ($pattern -and ($leaf -like $pattern)) {
            Block "No agent may write '$leaf'.`n  agent: $agent_type`n  target: $abs`n$(Get-KitProp $d 'reason' '')"
        }
    }
}

# 4. Agents confined to their own tree.
$confine = Get-KitProp $wcfg 'agentConfine'
if ($agent_type -and $confine -and ($confine.PSObject.Properties.Name -contains $agent_type)) {
    $rule = $confine.$agent_type
    $inside = $false
    $roots = @()
    foreach ($r in @(Get-KitProp $rule 'roots' @())) {
        try { $prefix = Resolve-KitPath -Base $repo_root -Path ([string] $r) } catch { continue }
        if (-not (Test-KitUnder -Path $prefix -Prefix $repo_root)) { continue }
        $roots += $prefix
        if (Test-KitUnder -Path $abs -Prefix $prefix) { $inside = $true }
    }
    if (-not $inside) {
        Block "Agent '$agent_type' may only write inside: $(if ($roots) { $roots -join ', ' } else { '(no valid root configured)' }).`n  target: $abs`n$(Get-KitProp $rule 'reason' '')"
    }
    if (@(Get-KitProp $rule 'protectedFiles' @()) -contains $leaf) {
        Block "Agent '$agent_type' may not write '$leaf'; it is a protected file in its tree. Pick another name."
    }
    exit 0
}

# 5. Configured output roots.
$allowed = @()
foreach ($r in @(Get-KitProp $wcfg 'allowedRoots' @())) {
    try { $prefix = Resolve-KitPath -Base $repo_root -Path ([string] $r) } catch { continue }
    if (-not (Test-KitUnder -Path $prefix -Prefix $repo_root) -or
        [string]::Equals($prefix.TrimEnd('\', '/'), $repo_root.TrimEnd('\', '/'), [System.StringComparison]::OrdinalIgnoreCase)) {
        [Console]::Error.WriteLine("! ${GATE}: allowedRoots entry '$r' resolves to the project root or outside it - ignored.")
        continue
    }
    $allowed += $prefix
}

$devMode = Test-DevMode -SessionId $session_id -AgentType $agent_type
if ($allowed.Count -eq 0 -and -not $devMode) {
    Block "No output root is writable (write.allowedRoots is empty or invalid).`n  target: $abs"
}

$inOutputTree = $false
foreach ($a in $allowed) { if (Test-KitUnder -Path $abs -Prefix $a) { $inOutputTree = $true; break } }

if (-not $agent_type -and $inOutputTree -and ($scriptExtensions -contains $extension) -and -not $devMode) {
    Block "The main session may not write executable scripts into an output tree.`n  target: $abs`nPersist data as JSON/JSONL/text, or turn dev mode on for maintenance work."
}
if ($inOutputTree) { exit 0 }

# 6. Dev mode.
if (Test-DevMode -SessionId $session_id -AgentType $agent_type -OrchestratorOnly) {
    $profile_dir = [Environment]::GetFolderPath('UserProfile')
    if ($profile_dir) {
        foreach ($sub in @('projects', 'plans')) {
            $sub_prefix = [System.IO.Path]::GetFullPath((Join-Path $profile_dir ".claude/$sub"))
            if (Test-KitUnder -Path $abs -Prefix $sub_prefix) { exit 0 }
        }
    }
}
if ($devMode) {
    if (Test-KitUnder -Path $abs -Prefix $repo_root) { exit 0 }
    Block "This path is OUTSIDE the project, which stays read-only even in dev mode.`n  target: $abs`n  project: $repo_root"
}

Block "Writes are restricted to the configured output roots.`n  target:  $abs`n  allowed: $($allowed -join "`n           ")"
