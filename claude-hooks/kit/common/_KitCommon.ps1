# _KitCommon.ps1 - shared helpers for every PowerShell hook in this kit. Dot-source it; it is not a hook.
#
# PROJECT ROOT is derived by walking UP from the hook's own location to the first directory that
# contains a `.claude` folder. It is deliberately NOT taken from the payload's cwd or from
# CLAUDE_PROJECT_DIR: a boundary composed from caller-controlled input can be moved by the caller.
#
# CONFIG is read from a JSON file beside the hook (e.g. guards/guards.json). A missing or unreadable
# config FAILS CLOSED: a guard that cannot say what it guards has checked nothing.

$ErrorActionPreference = 'Continue'

function Get-KitProjectRoot {
    param([Parameter(Mandatory)] [string] $StartDir)
    $dir = $StartDir
    while ($dir) {
        if (Test-Path -LiteralPath (Join-Path $dir '.claude') -PathType Container) { return $dir }
        $parent = Split-Path $dir -Parent
        if (-not $parent -or $parent -eq $dir) { break }
        $dir = $parent
    }
    return $null
}

function Read-KitConfig {
    param(
        [Parameter(Mandatory)] [string] $Path,
        [Parameter(Mandatory)] [string] $GateName
    )
    if (-not (Test-Path -LiteralPath $Path)) {
        [Console]::Error.WriteLine("${GateName}: BLOCKED. Config not found: $Path. Copy the matching *.example.json beside it and fill in your values.")
        exit 2
    }
    try {
        return (Get-Content -LiteralPath $Path -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop)
    } catch {
        [Console]::Error.WriteLine("${GateName}: BLOCKED. Config $Path is not valid JSON ($($_.Exception.Message)).")
        exit 2
    }
}

function Get-KitProp {
    param($Obj, [Parameter(Mandatory)] [string] $Name, $Default = $null)
    if ($null -ne $Obj -and $Obj.PSObject.Properties.Name -contains $Name) { return $Obj.$Name }
    return $Default
}

# Reads stdin as UTF-8 with a size ceiling. A PreToolUse hook that runs past its timeout is killed
# and the tool call PROCEEDS unless its settings entry has "onFailure": "block", so an oversized
# payload is refused rather than parsed.
function Read-KitStdin {
    param([Parameter(Mandatory)] [string] $GateName, [int] $MaxChars = 1000000)
    try {
        $reader = New-Object System.IO.StreamReader(
            [Console]::OpenStandardInput(),
            (New-Object System.Text.UTF8Encoding($false, $false)),
            $false)
        $raw = $reader.ReadToEnd()
    } catch {
        [Console]::Error.WriteLine("${GateName}: BLOCKED. Could not read stdin as UTF-8.")
        exit 2
    }
    if ([string]::IsNullOrWhiteSpace($raw)) {
        [Console]::Error.WriteLine("${GateName}: BLOCKED. No hook payload on stdin, so the call could not be judged.")
        exit 2
    }
    if ($raw.Length -gt $MaxChars) {
        [Console]::Error.WriteLine("${GateName}: BLOCKED. Payload is $($raw.Length) chars, over the $MaxChars ceiling; refused rather than parsed.")
        exit 2
    }
    try {
        return ($raw | ConvertFrom-Json -ErrorAction Stop)
    } catch {
        [Console]::Error.WriteLine("${GateName}: BLOCKED. Hook payload is not valid JSON, so the call could not be judged.")
        exit 2
    }
}

function Test-KitUnder {
    param([string] $Path, [string] $Prefix)
    if (-not $Path -or -not $Prefix) { return $false }
    $p = $Prefix.TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar
    return $Path.StartsWith($p, [System.StringComparison]::OrdinalIgnoreCase) -or
           [string]::Equals($Path.TrimEnd('\', '/'), $Prefix.TrimEnd('\', '/'), [System.StringComparison]::OrdinalIgnoreCase)
}

function Resolve-KitPath {
    param([Parameter(Mandatory)] [string] $Base, [Parameter(Mandatory)] [string] $Path)
    if ([System.IO.Path]::IsPathRooted($Path)) { return [System.IO.Path]::GetFullPath($Path) }
    return [System.IO.Path]::GetFullPath((Join-Path $Base $Path))
}
