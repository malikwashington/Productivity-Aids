<#
install.ps1 - point a repo's core.hooksPath at this module's hooks\ folder. Previews unless -Apply.
Usage: .\install.ps1 [-Repo <repo-dir>] [-Apply]
Undo:  git -C <repo-dir> config --unset core.hooksPath
Git for Windows runs the hooks with its bundled sh, so the same POSIX hooks work here.
#>
param([string]$Repo = '.', [switch]$Apply)
$ErrorActionPreference = 'Stop'
$hooks = (Resolve-Path (Join-Path $PSScriptRoot 'hooks')).Path
$top = (& git -C $Repo rev-parse --show-toplevel 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $top) { Write-Error "install.ps1: $Repo is not a git repo"; exit 2 }
$top = (Resolve-Path $top).Path
$hooksFwd = $hooks -replace '\\', '/'
$topFwd = ($top -replace '\\', '/').TrimEnd('/')
if ($hooksFwd.ToLower().StartsWith($topFwd.ToLower() + '/')) {
    $value = $hooksFwd.Substring($topFwd.Length + 1)   # inside the repo: relative, so every clone works
} else {
    $value = $hooksFwd
}
$current = (& git -C $top config --get core.hooksPath)
if (-not $current) { $current = '<unset>' }
Write-Output "repo:     $top"
Write-Output "current:  core.hooksPath=$current"
Write-Output "new:      core.hooksPath=$value"
if (-not $Apply) { Write-Output 'preview only; re-run with -Apply to set it'; exit 0 }
& git -C $top config core.hooksPath $value
if ($LASTEXITCODE -ne 0) { exit 2 }
Write-Output 'installed. CI should also run: python hook_runner.py --all-files'
