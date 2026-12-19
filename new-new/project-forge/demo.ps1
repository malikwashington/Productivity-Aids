# demo.ps1 - the 60-second proof: generate, run the generated CI, probe the generated service, verify.
# Usage: .\demo.ps1 [--all] [--recipe NAME] [--keep]      (offline; everything happens in a temp folder)
$ErrorActionPreference = "Stop"
$py = if ($env:FORGE_PYTHON) { $env:FORGE_PYTHON } else { "python" }
$env:PYTHONDONTWRITEBYTECODE = "1"
$sw = [System.Diagnostics.Stopwatch]::StartNew()
& $py (Join-Path $PSScriptRoot "demo.py") @args
$rc = $LASTEXITCODE
Write-Output ("demo: wall clock {0:N1}s" -f $sw.Elapsed.TotalSeconds)
exit $rc
