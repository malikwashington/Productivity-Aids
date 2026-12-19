# preflight-checks.ps1 - runs the checks in gates.json "preflight.checks" and exits 0 (all pass) or 2.
# Called by gate-preflight.ps1; also runnable by hand:
#   powershell -NoProfile -File preflight-checks.ps1 [-ConfigPath <gates.json>]
#
# Check types (relative paths resolve against the project root):
#   pathExists     { "path": "..." }
#   commandExists  { "command": "node" }
#   envVarSet      { "var": "NAME" }                  presence only; the value is never read out or printed
#   fileFreshness  { "path": "...", "maxAgeHours": 24 }
#   command        { "run": ["exe", "arg", ...] }      passes on exit code 0; output is suppressed

param([string] $ConfigPath = (Join-Path $PSScriptRoot 'gates.json'))

$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '..\common\_KitCommon.ps1')

$GATE = 'preflight'
$root = Get-KitProjectRoot -StartDir $PSScriptRoot
if (-not $root) { [Console]::Error.WriteLine("${GATE}: no directory above $PSScriptRoot contains a .claude folder."); exit 2 }
$cfg = Read-KitConfig -Path $ConfigPath -GateName $GATE
$checks = @(Get-KitProp (Get-KitProp $cfg 'preflight') 'checks' @())
if ($checks.Count -eq 0) { [Console]::Error.WriteLine("${GATE}: preflight.checks is empty; nothing was verified, so nothing passes."); exit 2 }

$failures = @()
$n = $checks.Count
for ($i = 0; $i -lt $n; $i++) {
    $c = $checks[$i]
    $name = [string] (Get-KitProp $c 'name' "check $($i + 1)")
    $type = [string] (Get-KitProp $c 'type' '')
    $ok = $false
    $why = ''
    try {
        switch ($type) {
            'pathExists' {
                $p = Resolve-KitPath -Base $root -Path ([string] (Get-KitProp $c 'path' ''))
                $ok = Test-Path -LiteralPath $p
                if (-not $ok) { $why = "not found: $p" }
            }
            'commandExists' {
                $cmd = [string] (Get-KitProp $c 'command' '')
                $ok = [bool] (Get-Command $cmd -ErrorAction SilentlyContinue)
                if (-not $ok) { $why = "'$cmd' is not on PATH" }
            }
            'envVarSet' {
                $var = [string] (Get-KitProp $c 'var' '')
                $ok = $var -and -not [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($var))
                if (-not $ok) { $why = "environment variable '$var' is not set" }
            }
            'fileFreshness' {
                $p = Resolve-KitPath -Base $root -Path ([string] (Get-KitProp $c 'path' ''))
                $max = [double] (Get-KitProp $c 'maxAgeHours' 24)
                if (-not (Test-Path -LiteralPath $p)) { $why = "not found: $p" }
                else {
                    $age = ((Get-Date) - (Get-Item -LiteralPath $p).LastWriteTime).TotalHours
                    $ok = $age -le $max
                    if (-not $ok) { $why = "$([int]$age)h old, over the ${max}h limit: $p" }
                }
            }
            'command' {
                $run = @(Get-KitProp $c 'run' @())
                if ($run.Count -eq 0) { $why = 'no command configured' }
                else {
                    Push-Location $root
                    try {
                        $exe = [string] $run[0]
                        $rest = @($run | Select-Object -Skip 1)
                        & $exe @rest *> $null
                        $ok = ($LASTEXITCODE -eq 0)
                        if (-not $ok) { $why = "exited $LASTEXITCODE" }
                    } finally { Pop-Location }
                }
            }
            default { $why = "unknown check type '$type'" }
        }
    } catch { $ok = $false; $why = $_.Exception.Message }

    Write-Host "[$($i + 1)/$n] $name ... $(if ($ok) { 'OK' } else { 'FAIL' })"
    if (-not $ok) { $failures += "${name}: $why" }
}

if ($failures.Count -gt 0) {
    [Console]::Error.WriteLine("${GATE}: $($failures.Count) of $n check(s) failed:`n  - $($failures -join "`n  - ")")
    exit 2
}
exit 0
