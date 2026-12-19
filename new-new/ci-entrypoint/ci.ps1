<#
ci.ps1 - thin PowerShell shim: find a working Python 3.9+ and hand every argument to ci.py.
Usage: .\ci.ps1 --event pull_request     (same flags as ci.py)
Override the interpreter with $env:CI_PYTHON. Works on Windows PowerShell 5.1 and PowerShell 7.
#>
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$candidates = @()
if ($env:CI_PYTHON) { $candidates += $env:CI_PYTHON }
$candidates += @('python', 'python3', 'py')
foreach ($c in $candidates) {
    $cmd = Get-Command $c -ErrorAction SilentlyContinue
    if (-not $cmd) { continue }
    $pre = @()
    if ($c -eq 'py') { $pre = @('-3') }
    & $cmd.Source @pre -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>$null
    if ($LASTEXITCODE -eq 0) {
        & $cmd.Source @pre (Join-Path $here 'ci.py') @args
        exit $LASTEXITCODE
    }
}
Write-Error 'ci.ps1: no Python 3.9+ found (set CI_PYTHON)'
exit 2
