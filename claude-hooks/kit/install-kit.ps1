# install-kit.ps1 - copy this gates-and-hooks kit into a project and seed its config files.
#
#   powershell -NoProfile -File install-kit.ps1 -ProjectDir <path-to-project>
#
# 1. Copies common/, guards/, phase-gates/, sql-and-write-gates/, secrets-scan/ to
#    <project>/.claude/hooks/kit/ (the hooks find the project root by walking up to the folder
#    that contains .claude, so this location is required).
# 2. Creates each <name>.json from its <name>.example.json when it does not exist yet (never overwrites).
# 3. Next, by hand: replace every <placeholder> in the new .json files, then merge the entries you
#    want from settings.example.json into <project>/.claude/settings.json. Each script's header says
#    what it blocks and how to wire it.
#    Keep "onFailure": "block" on every guard. Without it, a hook that times out or cannot start
#    lets the call through.
# Requirements: Claude Code 2.1.295+ (older versions do not support onFailure), PowerShell 5+, node (guard-bash), bash (Git Bash on Windows), python 3 (+ sqlglot for sql_guardrail.py).

param([Parameter(Mandatory)] [string] $ProjectDir)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath $ProjectDir).Path
$dest = Join-Path $project '.claude\hooks\kit'
New-Item -ItemType Directory -Path $dest -Force | Out-Null

foreach ($dir in @('common', 'guards', 'phase-gates', 'sql-and-write-gates', 'secrets-scan')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $dir) -Destination $dest -Recurse -Force
}

Get-ChildItem -LiteralPath $dest -Recurse -Filter '*.example.json' | ForEach-Object {
    $target = Join-Path $_.DirectoryName ($_.Name -replace '\.example\.json$', '.json')
    if (-not (Test-Path -LiteralPath $target)) {
        Copy-Item -LiteralPath $_.FullName -Destination $target
        Write-Host "created $target"
    }
}
Write-Host "Kit installed at $dest. Fill in the <placeholders>, then merge settings.example.json into .claude/settings.json."
