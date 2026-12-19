<#
wheelhouse.ps1 - build an offline, hash-verified wheelhouse from a fully pinned requirements file.

Answers "how do I carry Python dependencies across an air gap and prove they were not swapped?".
Every requirements line must be `name==version --hash=sha256:...` (pin_check.py --strict).

Usage:
  powershell -ExecutionPolicy Bypass -File wheelhouse.ps1 -Requirements requirements.txt [-Dest wheelhouse] [-PipArgs @('--platform','win_amd64')]
  Offline host:
  python -m pip install --no-index --find-links <Dest> --require-hashes -r requirements.txt

Index: honours PIP_INDEX_URL (internal mirror). Credentials live in pip's keyring, never here.
NOTE: written for this toolkit but NOT executed in the authoring environment (no network there).
#>
param(
  [Parameter(Mandatory = $true)][string]$Requirements,
  [string]$Dest = "wheelhouse",
  [string]$Python = "python",
  [string[]]$PipArgs = @()
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $Requirements -PathType Leaf)) { Write-Error "error: $Requirements not found"; exit 2 }
New-Item -ItemType Directory -Force -Path $Dest | Out-Null

& $Python -m pip download --require-hashes --only-binary ":all:" --no-deps --dest $Dest -r $Requirements @PipArgs
if ($LASTEXITCODE -ne 0) { Write-Error "pip download failed ($LASTEXITCODE)"; exit 1 }

$sums = Get-ChildItem -LiteralPath $Dest -File | Where-Object { $_.Name -ne "SHA256SUMS" } | Sort-Object Name |
  ForEach-Object { "{0}  {1}" -f (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash.ToLower(), $_.Name }
[System.IO.File]::WriteAllLines((Join-Path (Resolve-Path $Dest) "SHA256SUMS"), [string[]]$sums)
Copy-Item -LiteralPath $Requirements -Destination (Join-Path $Dest "requirements.lock.txt") -Force
Write-Host "wheelhouse ready: $Dest ($($sums.Count) files)"
