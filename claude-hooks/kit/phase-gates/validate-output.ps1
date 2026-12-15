# validate-output.ps1 - SubagentStop gate: check what a subagent produced before it is allowed to finish.
# Exit 2 keeps the subagent working with the failures as feedback; exit 0 lets it stop.
#
# Wire (settings.json -> hooks.SubagentStop, one entry per agent, matcher = the agent name exactly):
#   powershell -NoProfile -ExecutionPolicy Bypass -File "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/phase-gates/validate-output.ps1"   (timeout 30)
# Config: gates.json "validators".<agent-name> (see gates.example.json):
#   outputDir             fixed project-relative dir; may contain {session_id}
#   outputDirFromMessage  regex whose group 1 is the dir, read from the agent's final message
#                         (an explicit contract line such as "OUTPUT_DIR: out/reports/x" - never "newest by mtime")
#   allowedRoots          the resolved dir must sit inside one of these
#   renderCommand         run first (in the project root) with {dir} substituted - e.g. render HTML
#                         from a model the agent wrote, so the gate checks the rendered artifact
#   requiredFiles         [{ path, minBytes?, minChars? }]  (minChars counts non-whitespace)
#   forbiddenPatterns     [{ files: [glob], pattern, reason }]  e.g. active HTML content, DB hostnames
#   requiredPatterns      [{ files: [glob], pattern, reason }]
#   returnJson            { required: {field: string|number|boolean|array|object}, enums: {...}, ranges: {field: [min,max]} }
#                         checked against the final message parsed as JSON (or its first {...} block)
# After one block in a cycle the gate reports and steps aside instead of looping (see _HookPayload.ps1).

$ErrorActionPreference = 'Continue'
$GATE = 'validate-output'
trap {
    if (-not (Get-Command Deny-Subagent -ErrorAction SilentlyContinue)) {
        [Console]::Error.WriteLine("validate-output: BLOCKED. The check could not load ($($_.Exception.Message)).")
        exit 2
    }
    Deny-Subagent -GateName $GATE -Failures @("the check itself failed: $($_.Exception.Message)") -Remediation 'Report this to the main session; the hook or its gates.json needs fixing.'
}
. (Join-Path $PSScriptRoot '..\common\_HookPayload.ps1')
$payload = Read-SubagentPayload -GateName $GATE
$agent = $payload.AgentType

$root = Get-KitProjectRoot -StartDir $PSScriptRoot
if (-not $root) { Deny-Subagent -GateName $GATE -Failures @("no directory above $PSScriptRoot contains a .claude folder") -Remediation 'Fix the hook install location.' }
$cfg = Read-KitConfig -Path (Join-Path $PSScriptRoot 'gates.json') -GateName $GATE
$validators = Get-KitProp $cfg 'validators'
# The settings matcher picked this hook for this agent, so a missing rule is a registration error
# (a typo in gates.json, a renamed agent), not a pass.
if (-not $agent -or -not $validators -or ($validators.PSObject.Properties.Name -notcontains $agent)) {
    Deny-Subagent -GateName $GATE -Failures @("no validator for agent '$agent' in gates.json validators") -Remediation 'Report this to the main session: fix gates.json or the SubagentStop matcher. Your output was not checked.'
}
$rule = $validators.$agent
$failures = New-Object System.Collections.Generic.List[string]

# Output directory.
$dir = $null
$dirTemplate = [string] (Get-KitProp $rule 'outputDir' '')
$dirRegex = [string] (Get-KitProp $rule 'outputDirFromMessage' '')
$needsDir = @(Get-KitProp $rule 'requiredFiles' @()).Count -gt 0 -or @(Get-KitProp $rule 'forbiddenPatterns' @()).Count -gt 0 -or
            @(Get-KitProp $rule 'requiredPatterns' @()).Count -gt 0 -or (Get-KitProp $rule 'renderCommand')
if ($dirTemplate) {
    $dir = Resolve-KitPath -Base $root -Path ($dirTemplate -replace '\{session_id\}', ($payload.SessionId -replace '[^A-Za-z0-9_-]', '_'))
} elseif ($dirRegex) {
    $m = [regex]::Match($payload.Text, $dirRegex)
    if ($m.Success -and $m.Groups[1].Value.Trim()) {
        try { $dir = Resolve-KitPath -Base $root -Path $m.Groups[1].Value.Trim().Trim('`', '"', "'") } catch { $dir = $null }
    }
    if (-not $dir) { $failures.Add("your final message does not state the output directory in the required form (regex: $dirRegex)") }
}
if ($dir) {
    $roots = @(Get-KitProp $rule 'allowedRoots' @())
    if ($roots.Count -gt 0) {
        $inside = $false
        foreach ($r in $roots) { if (Test-KitUnder -Path $dir -Prefix (Resolve-KitPath -Base $root -Path ([string] $r))) { $inside = $true; break } }
        if (-not $inside) { $failures.Add("output directory $dir is outside the allowed roots ($($roots -join ', '))"); $dir = $null }
    }
}
if ($dir -and -not (Test-Path -LiteralPath $dir -PathType Container)) { $failures.Add("output directory does not exist: $dir"); $dir = $null }
if ($needsDir -and -not $dir -and -not $dirTemplate -and -not $dirRegex) { $failures.Add("validator for '$agent' checks files but configures neither outputDir nor outputDirFromMessage") }

# Render step.
$render = @(Get-KitProp $rule 'renderCommand' @())
if ($dir -and $render.Count -gt 0) {
    $exe = [string] $render[0]
    $rest = @($render | Select-Object -Skip 1 | ForEach-Object { ([string] $_) -replace '\{dir\}', $dir })
    Push-Location $root
    try {
        $out = (& $exe @rest 2>&1 | ForEach-Object { "$_" }) -join ' '
        if ($LASTEXITCODE -ne 0) { $failures.Add("render step failed (exit $LASTEXITCODE): $($out.Substring(0, [Math]::Min(600, $out.Length)))") }
    } catch { $failures.Add("render step could not start: $($_.Exception.Message)") }
    finally { Pop-Location }
}

function Get-TargetFiles([string] $base, $globs) {
    $files = @()
    foreach ($g in @($globs)) {
        $files += @(Get-ChildItem -LiteralPath $base -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -like [string] $g })
    }
    return $files | Sort-Object FullName -Unique
}

if ($dir) {
    foreach ($rf in @(Get-KitProp $rule 'requiredFiles' @())) {
        $p = Join-Path $dir ([string] (Get-KitProp $rf 'path' ''))
        if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { $failures.Add("required file missing: $p"); continue }
        $minBytes = [long] (Get-KitProp $rf 'minBytes' 0)
        $len = (Get-Item -LiteralPath $p).Length
        if ($minBytes -gt 0 -and $len -lt $minBytes) { $failures.Add("$p is $len bytes, under the $minBytes-byte minimum") }
        $minChars = [int] (Get-KitProp $rf 'minChars' 0)
        if ($minChars -gt 0) {
            $chars = ((Get-Content -LiteralPath $p -Raw -ErrorAction SilentlyContinue) -replace '\s', '').Length
            if ($chars -lt $minChars) { $failures.Add("$p has $chars non-whitespace characters, under the $minChars minimum") }
        }
    }
    foreach ($fp in @(Get-KitProp $rule 'forbiddenPatterns' @())) {
        foreach ($f in (Get-TargetFiles $dir (Get-KitProp $fp 'files' @('*')))) {
            $text = Get-Content -LiteralPath $f.FullName -Raw -ErrorAction SilentlyContinue
            if ($text -and [regex]::IsMatch($text, [string] $fp.pattern)) {
                $failures.Add("$($f.Name): forbidden content - $(Get-KitProp $fp 'reason' $fp.pattern)")
            }
        }
    }
    foreach ($rp in @(Get-KitProp $rule 'requiredPatterns' @())) {
        foreach ($f in (Get-TargetFiles $dir (Get-KitProp $rp 'files' @('*')))) {
            $text = Get-Content -LiteralPath $f.FullName -Raw -ErrorAction SilentlyContinue
            if (-not $text -or -not [regex]::IsMatch($text, [string] $rp.pattern)) {
                $failures.Add("$($f.Name): required content missing - $(Get-KitProp $rp 'reason' $rp.pattern)")
            }
        }
    }
}

# Structured return.
$rj = Get-KitProp $rule 'returnJson'
if ($rj) {
    $result = $null
    try { $result = $payload.Text | ConvertFrom-Json -ErrorAction Stop } catch {
        $m = [regex]::Match($payload.Text, '(?s)\{.*\}')
        if ($m.Success) { try { $result = $m.Value | ConvertFrom-Json -ErrorAction Stop } catch { } }
    }
    if ($result -isnot [System.Management.Automation.PSCustomObject]) {
        $failures.Add('your final message must be a JSON object (or contain one)')
    } else {
        $req = Get-KitProp $rj 'required'
        if ($req) {
            foreach ($field in $req.PSObject.Properties.Name) {
                $want = [string] $req.$field
                $prop = $result.PSObject.Properties[$field]
                if (-not $prop) { $failures.Add("return field '$field' is missing"); continue }
                $v = $prop.Value
                $ok = switch ($want) {
                    'string'  { $v -is [string] -and -not [string]::IsNullOrWhiteSpace($v) }
                    'number'  { $v -is [int] -or $v -is [long] -or $v -is [double] -or $v -is [decimal] }
                    'boolean' { $v -is [bool] }
                    'array'   { $v -is [System.Array] }
                    'object'  { $v -is [System.Management.Automation.PSCustomObject] }
                    default   { $true }
                }
                if (-not $ok) { $failures.Add("return field '$field' must be a $want") }
            }
        }
        $enums = Get-KitProp $rj 'enums'
        if ($enums) {
            foreach ($field in $enums.PSObject.Properties.Name) {
                $prop = $result.PSObject.Properties[$field]
                if ($prop -and (@($enums.$field) -notcontains [string] $prop.Value)) { $failures.Add("return field '$field' must be one of: $(@($enums.$field) -join ', ')") }
            }
        }
        $ranges = Get-KitProp $rj 'ranges'
        if ($ranges) {
            foreach ($field in $ranges.PSObject.Properties.Name) {
                $prop = $result.PSObject.Properties[$field]
                $lim = @($ranges.$field)
                if ($prop -and $lim.Count -eq 2) {
                    $num = 0.0
                    if (-not [double]::TryParse([string] $prop.Value, [ref] $num) -or $num -lt [double] $lim[0] -or $num -gt [double] $lim[1]) {
                        $failures.Add("return field '$field' must be between $($lim[0]) and $($lim[1])")
                    }
                }
            }
        }
    }
}

if ($failures.Count -gt 0) {
    Deny-Subagent -GateName $GATE -Failures $failures.ToArray() -Remediation "Fix each item above in the output directory$(if ($dir) { " ($dir)" }), then finish again with the same final-message format."
}
Approve-Subagent -GateName $GATE -Notes $payload.Notes
