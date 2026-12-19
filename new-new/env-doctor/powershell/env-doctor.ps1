# env-doctor.ps1 - the Windows-only subset of env_doctor.py, for machines where Python is not installed yet.
# Answers "will TLS and long paths work on this Windows box, and can I hand Python/Node/git a CA bundle?"
#
#   powershell -NoProfile -File env-doctor.ps1                              # report only (read-only)
#   powershell -NoProfile -File env-doctor.ps1 -ExportCaBundle .\ca-bundle.pem [-Subject '<issuer-fragment>']
#   powershell -NoProfile -File env-doctor.ps1 -Json
#
# Checks:  LongPathsEnabled (registry, read-only), git core.longpaths / core.autocrlf, CA bundle env vars.
# Export:  writes the certificates in Cert:\LocalMachine\Root and Cert:\CurrentUser\Root (optionally only
#          those whose Subject matches -Subject) to one PEM file. Public certificates only - no private
#          keys are read. The file is written only where you point -ExportCaBundle; nothing else changes.
# Exit codes: 0 no blockers, 1 at least one blocker, 2 bad input.
# Windows PowerShell 5.1 compatible.

param(
    [string] $ExportCaBundle = '',
    [string] $Subject = '',
    [switch] $Json
)

$ErrorActionPreference = 'Stop'
$findings = New-Object System.Collections.Generic.List[object]

function Add-Finding([string] $Id, [string] $Status, [string] $Detail, [string] $Fix = '') {
    if ($Status -eq 'ok' -or $Status -eq 'skip') { $Fix = '' }
    $findings.Add([pscustomobject]@{ id = $Id; status = $Status; detail = $Detail; fix = $Fix })
}

function ConvertTo-Pem([byte[]] $Der) {
    $b64 = [Convert]::ToBase64String($Der)
    $sb = New-Object System.Text.StringBuilder
    [void] $sb.AppendLine('-----BEGIN CERTIFICATE-----')
    for ($i = 0; $i -lt $b64.Length; $i += 64) {
        [void] $sb.AppendLine($b64.Substring($i, [Math]::Min(64, $b64.Length - $i)))
    }
    [void] $sb.AppendLine('-----END CERTIFICATE-----')
    $sb.ToString()
}

# --- long paths (read-only registry query)
try {
    $v = (Get-ItemProperty -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' -Name LongPathsEnabled -ErrorAction Stop).LongPathsEnabled
} catch { $v = 0 }
if ([int] $v -eq 1) { Add-Finding 'windows:long-paths' 'ok' 'LongPathsEnabled=1' }
else {
    Add-Finding 'windows:long-paths' 'warn' 'LongPathsEnabled is not 1 (paths over 260 chars fail)' `
        'admin: Set-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem LongPathsEnabled 1'
}

# --- git settings
if (Get-Command git -ErrorAction SilentlyContinue) {
    $lp = (& git config --get core.longpaths) 2>$null
    if ($lp -eq 'true') { Add-Finding 'git:longpaths' 'ok' 'core.longpaths=true' }
    else { Add-Finding 'git:longpaths' 'warn' "core.longpaths=$(if ($lp) { $lp } else { 'unset' })" 'git config --global core.longpaths true' }
    $crlf = (& git config --get core.autocrlf) 2>$null
    Add-Finding 'git:autocrlf' 'ok' "core.autocrlf=$(if ($crlf) { $crlf } else { 'unset' }) (compare with the project's .gitattributes)"
} else {
    Add-Finding 'git:present' 'blocker' 'git is not on PATH' 'install Git for Windows (from your approved software catalogue)'
}

# --- CA bundle variables (presence and file existence only; values are not printed)
foreach ($var in 'REQUESTS_CA_BUNDLE', 'SSL_CERT_FILE', 'NODE_EXTRA_CA_CERTS', 'PIP_CERT') {
    $val = [Environment]::GetEnvironmentVariable($var)
    if ([string]::IsNullOrWhiteSpace($val)) { Add-Finding "ca:$var" 'skip' "$var not set" }
    elseif (Test-Path -LiteralPath $val -PathType Leaf) { Add-Finding "ca:$var" 'ok' "$var points to an existing file" }
    else { Add-Finding "ca:$var" 'blocker' "$var points to a file that does not exist" "re-run with -ExportCaBundle and point $var at the PEM" }
}

# --- optional export of the trusted roots to PEM
if ($ExportCaBundle) {
    $certs = @()
    foreach ($store in 'Cert:\LocalMachine\Root', 'Cert:\CurrentUser\Root') {
        $certs += @(Get-ChildItem -LiteralPath $store -ErrorAction SilentlyContinue)
    }
    $now = Get-Date
    $certs = @($certs | Where-Object { $_.NotAfter -gt $now } | Sort-Object Thumbprint -Unique)
    if ($Subject) { $certs = @($certs | Where-Object { $_.Subject -like "*$Subject*" }) }
    if ($certs.Count -eq 0) {
        [Console]::Error.WriteLine('env-doctor: no unexpired root certificates matched; nothing written.')
        exit 2
    }
    $pem = ($certs | ForEach-Object { "# $($_.Subject)`n" + (ConvertTo-Pem $_.RawData) }) -join ''
    $dir = Split-Path -Parent ([IO.Path]::GetFullPath($ExportCaBundle))
    if (-not (Test-Path -LiteralPath $dir)) { [Console]::Error.WriteLine("env-doctor: folder does not exist: $dir"); exit 2 }
    [IO.File]::WriteAllText([IO.Path]::GetFullPath($ExportCaBundle), $pem.Replace("`r`n", "`n"), (New-Object System.Text.UTF8Encoding($false)))
    Add-Finding 'ca:export' 'ok' "wrote $($certs.Count) root certificate(s) to $ExportCaBundle"
}

$blockers = @($findings | Where-Object { $_.status -eq 'blocker' }).Count
if ($Json) {
    [pscustomobject]@{ findings = $findings } | ConvertTo-Json -Depth 4
} else {
    foreach ($f in $findings) {
        '{0,-8} {1,-26} {2}' -f $f.status.ToUpper(), $f.id, $f.detail
        if ($f.fix) { '{0,-8} {1,-26} fix: {2}' -f '', '', $f.fix }
    }
}
if ($blockers -gt 0) { exit 1 } else { exit 0 }
