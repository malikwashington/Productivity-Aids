# gate-phase-handoff.ps1 - PreToolUse gate: a workflow phase may not be launched with its prerequisite
# arguments absent or empty. Exit 0 = allow, 2 = block.
#
# Wire (settings.json -> hooks.PreToolUse, matcher "Workflow"):
#   powershell -NoProfile -ExecutionPolicy Bypass -File "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/phase-gates/gate-phase-handoff.ps1"   (timeout 10)
# Config: gates.json "phaseHandoff" (see gates.example.json):
#   phases.<leaf>.required          args that must be present and non-empty
#   phases.<leaf>.anyOf             groups: at least one arg in each group must be present and non-empty
#   phases.<leaf>.structured        args that must be an object/array with a non-empty member (a scalar is absence)
#   phases.<leaf>.refuseValues      arg -> values that pass emptiness tests but name nothing (placeholders)
#   phases.<leaf>.insideOutputRoot  path args that must resolve inside outputRoot (never "." or "..")
#   permittedOther                  other workflow files that may be launched freely
#   phaseOwnedArgs                  args only a phase consumes; an INLINE launch carrying one is a hand-assembled phase
#
# The subject is FILE IDENTITY, not the path text: a phase file copied under another name is matched
# by length + SHA256; NTFS '::' stream suffixes and 8.3 short names are refused outright; and any file
# under a directory named "workflows" that is neither a gated phase nor in permittedOther is refused
# until someone adds it. Paths resolve against the project root (found from this file), never the
# payload cwd. KNOWN LIMIT: checks presence and non-emptiness, not that a value matches what the
# previous phase produced. Fails CLOSED on unreadable or oddly shaped payloads.

$ErrorActionPreference = 'Continue'
# An error in this script has to block: left alone, it could run on to exit 0.
trap {
    [Console]::Error.WriteLine("gate-phase-handoff: BLOCKED. The check itself failed ($($_.Exception.Message)), so the call was not judged.")
    exit 2
}
. (Join-Path $PSScriptRoot '..\common\_KitCommon.ps1')

$GATE = 'gate-phase-handoff'
$payload = Read-KitStdin -GateName $GATE
function Block([string] $msg) { [Console]::Error.WriteLine("${GATE}: BLOCKED. $msg"); exit 2 }

$REPO_ROOT = Get-KitProjectRoot -StartDir $PSScriptRoot
if (-not $REPO_ROOT) { Block "No directory above $PSScriptRoot contains a .claude folder." }
$cfg = Get-KitProp (Read-KitConfig -Path (Join-Path $PSScriptRoot 'gates.json') -GateName $GATE) 'phaseHandoff'
if (-not $cfg) { Block "gates.json has no phaseHandoff section." }

$workflowsDir   = [string] (Get-KitProp $cfg 'workflowsDir' '.claude/workflows')
$outputRoot     = [string] (Get-KitProp $cfg 'outputRoot' 'out')
$phases         = Get-KitProp $cfg 'phases'
$permittedOther = @(Get-KitProp $cfg 'permittedOther' @())
$phaseOwned     = @(Get-KitProp $cfg 'phaseOwnedArgs' @())

# Properties are read through PSObject.Properties, not a function return: PowerShell unrolls a
# one-element array on return, which would hide exactly the wrapped-value shapes refused below.
function Get-Raw($obj, [string] $name) { $p = $obj.PSObject.Properties[$name]; if ($p) { ,$p.Value } else { $null } }
$toolInput = Get-Raw $payload 'tool_input'
if ($null -eq $toolInput) { Block "The payload has no tool_input, so this launch cannot be judged." }
if ($toolInput -isnot [System.Management.Automation.PSCustomObject]) { Block "tool_input was a $($toolInput.GetType().Name), not an object." }

$rawScriptPath = Get-Raw $toolInput 'scriptPath'
if ($null -ne $rawScriptPath -and $rawScriptPath -isnot [string]) {
    Block "scriptPath was a $($rawScriptPath.GetType().Name), not a string (a one-element array wrapping the path is the usual cause). Send the path string itself."
}
$scriptPath = if ([string]::IsNullOrWhiteSpace($rawScriptPath)) { '' } else { [string] $rawScriptPath }
$rawBody = Get-Raw $toolInput 'script'
$inlineBody = if ($rawBody -is [string] -and -not [string]::IsNullOrWhiteSpace($rawBody)) { $rawBody } else { '' }

$toolArgs = Get-Raw $toolInput 'args'
if ($null -ne $toolArgs -and $toolArgs -isnot [System.Management.Automation.PSCustomObject]) {
    Block "args was a $($toolArgs.GetType().Name), not an object (a one-element array wrapping the args is the usual cause). Pass the args OBJECT itself."
}

function Test-Meaningful($v) {
    if ($null -eq $v) { return $false }
    if ($v -is [string]) { return -not [string]::IsNullOrWhiteSpace($v) }
    if ($v -is [System.Management.Automation.PSCustomObject]) {
        foreach ($p in $v.PSObject.Properties) { if (Test-Meaningful $p.Value) { return $true } }
        return $false
    }
    if ($v -is [System.Collections.IEnumerable]) {
        foreach ($item in $v) { if (Test-Meaningful $item) { return $true } }
        return $false
    }
    return $true
}

function Test-Structured($v) {
    if ($v -is [string] -or $v -is [ValueType] -or $null -eq $v) { return $false }
    return (Test-Meaningful $v)
}

if ($scriptPath -and $inlineBody) { Block "This launch carried BOTH a scriptPath and an inline script body; send exactly one." }

if (-not $scriptPath) {
    if (-not $inlineBody) { Block "This launch carried neither a usable scriptPath nor a script body, so there is nothing to identify." }
    $owned = @()
    if ($toolArgs) { foreach ($a in $phaseOwned) { if ($toolArgs.PSObject.Properties.Name -contains $a) { $owned += $a } } }
    if ($owned.Count -gt 0) {
        Block "An INLINE launch carries phase-owned args ($($owned -join ', ')): that is a hand-assembled phase. Launch the phase by path with the previous phase's outputs passed through unchanged."
    }
    exit 0
}

if ($scriptPath -match '::') { Block "scriptPath carries a '::' data-stream suffix, which names the same bytes under a name no gate matches. Spell the file path plainly." }

try { $resolvedFull = Resolve-KitPath -Base $REPO_ROOT -Path $scriptPath } catch { $resolvedFull = $null }
if ($resolvedFull -and (Test-KitUnder -Path $resolvedFull -Prefix $REPO_ROOT)) {
    $rel = $resolvedFull.Substring($REPO_ROOT.TrimEnd('\', '/').Length).TrimStart('\', '/')
    foreach ($seg in ($rel -split '[\\/]')) {
        if ($seg -match '~\d') { Block "scriptPath has an 8.3 short-name component ('$seg'), which opens a file under a different name. Spell the path in full." }
    }
}

function Get-FileFacts([string] $p) {
    if (-not $p -or -not (Test-Path -LiteralPath $p -PathType Leaf)) { return $null }
    try {
        $item = Get-Item -LiteralPath $p
        $hash = (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash
        return @{ Path = $item.FullName; Length = $item.Length; Hash = $hash }
    } catch { return $null }
}

$wfRoot = Resolve-KitPath -Base $REPO_ROOT -Path $workflowsDir
$candidate = Get-FileFacts $resolvedFull
$inWorkflows = $false
if ($resolvedFull) { $inWorkflows = @($resolvedFull -split '[\\/]' | Where-Object { $_ -ieq 'workflows' }).Count -gt 0 }

$phaseName = $null
if ($phases -and $candidate) {
    foreach ($leaf in $phases.PSObject.Properties.Name) {
        $ref = Get-FileFacts (Join-Path $wfRoot $leaf)
        if (-not $ref) { continue }
        if ([string]::Equals($ref.Path, $candidate.Path, [System.StringComparison]::OrdinalIgnoreCase) -or
            ($ref.Length -eq $candidate.Length -and $ref.Hash -eq $candidate.Hash)) { $phaseName = $leaf; break }
    }
}

if (-not $phaseName) {
    if (-not $inWorkflows) { exit 0 }
    if (-not $candidate) { Block "Could not establish which file this workflows-directory path names (missing or unreadable): $scriptPath" }
    foreach ($leaf in $permittedOther) {
        $ref = Get-FileFacts (Join-Path $wfRoot ([string] $leaf))
        if ($ref -and [string]::Equals($ref.Path, $candidate.Path, [System.StringComparison]::OrdinalIgnoreCase)) { exit 0 }
    }
    Block "'$scriptPath' is under a workflows directory but is neither a gated phase nor in phaseHandoff.permittedOther. Add it to the list deliberately, or launch the real phase file."
}

$rule = $phases.$phaseName
$failures = @()
$getArg = { param($name) if ($toolArgs) { Get-Raw $toolArgs $name } else { $null } }

foreach ($a in @(Get-KitProp $rule 'required' @())) {
    if (-not (Test-Meaningful (& $getArg $a))) { $failures += "args.$a is absent or empty" }
}
foreach ($group in @(Get-KitProp $rule 'anyOf' @())) {
    $names = @($group)
    $any = $false
    foreach ($a in $names) { if (Test-Meaningful (& $getArg $a)) { $any = $true; break } }
    if (-not $any) { $failures += "none of args.$($names -join ' / args.') carries a value" }
}
foreach ($a in @(Get-KitProp $rule 'structured' @())) {
    $v = & $getArg $a
    if ($null -ne $v -and -not (Test-Structured $v)) { $failures += "args.$a must be an object or array with at least one non-empty member; a scalar is absence to the phase" }
}
$refuse = Get-KitProp $rule 'refuseValues'
if ($refuse) {
    foreach ($a in $refuse.PSObject.Properties.Name) {
        $v = & $getArg $a
        if ($v -is [string] -and (@($refuse.$a) -contains $v.Trim())) { $failures += "args.$a is a placeholder value ('$($v.Trim())'), not a real input" }
    }
}
$outPrefix = Resolve-KitPath -Base $REPO_ROOT -Path $outputRoot
foreach ($a in @(Get-KitProp $rule 'insideOutputRoot' @())) {
    $v = & $getArg $a
    if ($v -isnot [string] -or [string]::IsNullOrWhiteSpace($v)) { continue }
    if ($v.Trim() -in @('.', '..')) { $failures += "args.$a is '$($v.Trim())', which names nothing a phase writes to"; continue }
    try { $p = Resolve-KitPath -Base $REPO_ROOT -Path $v.Trim() } catch { $failures += "args.$a could not be resolved"; continue }
    if (-not (Test-KitUnder -Path $p -Prefix $outPrefix) -or
        [string]::Equals($p.TrimEnd('\', '/'), $outPrefix.TrimEnd('\', '/'), [System.StringComparison]::OrdinalIgnoreCase)) {
        $failures += "args.$a resolves outside $outputRoot/ ($p)"
    }
}

if ($failures.Count -gt 0) {
    Block "Phase '$phaseName' launched without its prerequisites:`n  - $($failures -join "`n  - ")`nPass the previous phase's outputs through unchanged; do not hand-assemble args."
}
exit 0
