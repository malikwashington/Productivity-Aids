<#
.SYNOPSIS
  smoke.ps1 - PowerShell 5.1 port of `smoke_probe.py run` for HTTP and version probes.

.DESCRIPTION
  Answers "is the thing we just deployed up and answering correctly?" on a Windows host where
  Python is not allowed. Reads the same probes.json as smoke_probe.py. Probe types http and
  version are run; tcp and command probes are reported as SKIP (use Test-NetConnection or the
  Python tool for those).

  Supported per probe: method, url, headers, headers_env (header -> env var NAME), header_prefix,
  body / json_body, expect_status (int or list), asserts ({path, equals|exists|regex} and {regex}),
  max_ms, retries, backoff_s, timeout_s, follow_redirects. defaults.deadline_s bounds the whole run.
  Secret header values are read from the environment and never printed.

  TLS verification uses the Windows certificate store (PowerShell 5.1 cannot take a CA bundle
  file); import a private CA into the store instead. -Proxy sets an explicit proxy.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File smoke.ps1 -Config probes.json -Json out.json

.NOTES
  Exit codes: 0 all pass, 1 any probe failed, 2 bad input or config.
#>
[CmdletBinding()]
param(
    [string]$Config = "probes.json",
    [string[]]$Only = @(),
    [string]$Proxy = "",
    [string]$Json = ""
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

function Get-Setting($probe, $defaults, [string]$key, $fallback) {
    if ($probe.PSObject.Properties.Name -contains $key) { return $probe.$key }
    if ($defaults -and ($defaults.PSObject.Properties.Name -contains $key) -and $null -ne $defaults.$key) { return $defaults.$key }
    return $fallback
}

$Missing = New-Object Object

function Resolve-JsonPath($doc, [string]$path) {
    if (-not $path.StartsWith('$')) { throw "JSONPath must start with `$: $path" }
    $rest = $path.Substring(1)
    $cur = $doc
    $rx = [regex]'^(?:\.([A-Za-z_][\w\-]*)|\[(\d+)\]|\[[''"]([^''"]+)[''"]\])'
    while ($rest.Length -gt 0) {
        $m = $rx.Match($rest)
        if (-not $m.Success) { throw "unsupported JSONPath syntax at '$rest'" }
        if ($m.Groups[2].Success) {
            $i = [int]$m.Groups[2].Value
            if (-not ($cur -is [array]) -or $i -ge $cur.Count) { return $Missing }
            $cur = $cur[$i]
        } else {
            $k = if ($m.Groups[1].Success) { $m.Groups[1].Value } else { $m.Groups[3].Value }
            if ($null -eq $cur -or -not ($cur.PSObject.Properties.Name -contains $k)) { return $Missing }
            $cur = $cur.$k
        }
        $rest = $rest.Substring($m.Length)
    }
    return ,$cur
}

function Test-Asserts($asserts, [string]$body) {
    $fails = @()
    $parsed = $null; $parsedOk = $false
    foreach ($a in @($asserts)) {
        if ($null -eq $a) { continue }
        $names = $a.PSObject.Properties.Name
        if (-not ($names -contains 'path')) {
            if (($names -contains 'regex') -and -not ($body -match $a.regex)) { $fails += "body !~ /$($a.regex)/" }
            continue
        }
        if (-not $parsedOk) {
            try { $parsed = $body | ConvertFrom-Json; $parsedOk = $true } catch { $fails += "body is not JSON"; return $fails }
        }
        $val = Resolve-JsonPath $parsed $a.path
        $absent = [object]::ReferenceEquals($val, $Missing)
        if ($names -contains 'exists') {
            if ((-not $absent) -ne [bool]$a.exists) { $fails += "$($a.path) exists=$(-not $absent)" }
        } elseif ($absent) {
            $fails += "$($a.path) missing"
        } elseif (($names -contains 'equals') -and -not ($val -eq $a.equals -and "$val" -eq "$($a.equals)")) {
            $fails += "$($a.path) = $val (want $($a.equals))"
        } elseif (($names -contains 'regex') -and -not ("$val" -match $a.regex)) {
            $fails += "$($a.path) = $val !~ /$($a.regex)/"
        }
    }
    return $fails
}

function Invoke-HttpOnce($probe, $defaults) {
    $headers = @{}
    if ($probe.headers) { foreach ($p in $probe.headers.PSObject.Properties) { $headers[$p.Name] = [string]$p.Value } }
    if ($probe.headers_env) {
        foreach ($p in $probe.headers_env.PSObject.Properties) {
            $v = [Environment]::GetEnvironmentVariable([string]$p.Value)
            if ($null -eq $v) { return @{ ok = $false; ms = 0; detail = "env var not set: $($p.Value)" } }
            $prefix = ""
            if ($probe.header_prefix -and ($probe.header_prefix.PSObject.Properties.Name -contains $p.Name)) { $prefix = $probe.header_prefix.($p.Name) }
            $headers[$p.Name] = $prefix + $v
        }
    }
    $body = $null; $contentType = $null
    if ($probe.PSObject.Properties.Name -contains 'json_body') { $body = $probe.json_body | ConvertTo-Json -Depth 20 -Compress; $contentType = "application/json" }
    elseif ($probe.PSObject.Properties.Name -contains 'body') { $body = [string]$probe.body }
    $method = if ($probe.method) { $probe.method.ToUpper() } elseif ($body) { "POST" } else { "GET" }

    # HttpWebRequest rather than Invoke-WebRequest: on 5.1 it gives exact control over redirects,
    # returns non-2xx bodies, and always yields text (Invoke-WebRequest returns byte[] when the
    # server sends no Content-Type).
    $req = [System.Net.HttpWebRequest]::Create([string]$probe.url)
    $req.Method = $method
    $req.Timeout = [int](1000 * [double](Get-Setting $probe $defaults 'timeout_s' 10))
    $req.ReadWriteTimeout = $req.Timeout
    $req.AllowAutoRedirect = [bool](Get-Setting $probe $defaults 'follow_redirects' $true)
    $px = if ($Proxy) { $Proxy } else { Get-Setting $probe $defaults 'proxy' $null }
    if ($px) { $req.Proxy = New-Object System.Net.WebProxy($px, $true) }
    foreach ($h in $headers.Keys) {
        switch ($h.ToLower()) {
            'accept'       { $req.Accept = $headers[$h] }
            'content-type' { $contentType = $headers[$h] }
            'user-agent'   { $req.UserAgent = $headers[$h] }
            default        { $req.Headers[$h] = $headers[$h] }
        }
    }

    $sw = [Diagnostics.Stopwatch]::StartNew()
    $status = 0; $text = ""; $resp = $null
    try {
        if ($body) {
            if ($contentType) { $req.ContentType = $contentType }
            $bytes = [Text.Encoding]::UTF8.GetBytes($body)
            $req.ContentLength = $bytes.Length
            $s = $req.GetRequestStream(); $s.Write($bytes, 0, $bytes.Length); $s.Close()
        }
        $resp = $req.GetResponse()
    } catch [System.Net.WebException] {
        $resp = $_.Exception.Response
        if ($null -eq $resp) { $sw.Stop(); return @{ ok = $false; ms = $sw.Elapsed.TotalMilliseconds; detail = "$($_.Exception.Status)" } }
    } catch {
        $sw.Stop(); return @{ ok = $false; ms = $sw.Elapsed.TotalMilliseconds; detail = $_.Exception.GetType().Name }
    }
    try {
        $status = [int]$resp.StatusCode
        $rd = New-Object IO.StreamReader($resp.GetResponseStream(), [Text.Encoding]::UTF8)
        $text = $rd.ReadToEnd(); $rd.Close()
    } finally { $resp.Close() }
    $sw.Stop()
    $ms = $sw.Elapsed.TotalMilliseconds
    $fails = @()
    $want = if ($probe.PSObject.Properties.Name -contains 'expect_status') { @($probe.expect_status) } else { @(200) }
    if (-not ($want -contains $status)) { $fails += "status $status (want $($want -join ','))" }
    $asserts = @()
    if ($probe.asserts) { $asserts += @($probe.asserts) }
    if ($probe.type -eq 'version') {
        $expected = $probe.expect_digest
        if (-not $expected -and $probe.expect_digest_env) {
            $expected = [Environment]::GetEnvironmentVariable([string]$probe.expect_digest_env)
            if ($null -eq $expected) { $fails += "env var not set: $($probe.expect_digest_env)" }
        }
        $vpath = if ($probe.path) { $probe.path } else { '$.digest' }
        if ($expected) { $asserts += [pscustomobject]@{ path = $vpath; equals = $expected } }
    }
    if ($fails.Count -eq 0) { $fails += @(Test-Asserts $asserts $text) }
    $maxMs = [double](Get-Setting $probe $defaults 'max_ms' 2000)
    if ($ms -gt $maxMs) { $fails += ("{0:N0}ms > max_ms {1:N0}" -f $ms, $maxMs) }
    $detail = if ($fails.Count) { $fails -join '; ' } else { "status $status" }
    return @{ ok = ($fails.Count -eq 0); ms = $ms; detail = $detail }
}

# ---------------------------------------------------------------- main
try {
    if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) { throw "config not found: $Config" }
    $cfg = Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json
    if (-not $cfg.probes) { throw "config must have a 'probes' list" }
} catch {
    Write-Error "error: $($_.Exception.Message)" -ErrorAction Continue
    exit 2
}

$defaults = $cfg.defaults
# -File passes "-Only a,b" as one string; accept both forms
$Only = @($Only | ForEach-Object { $_ -split ',' } | Where-Object { $_ })
$unknown = @($Only | Where-Object { @($cfg.probes.name) -notcontains $_ })
if ($unknown.Count) { Write-Error "error: unknown probe(s): $($unknown -join ', ')" -ErrorAction Continue; exit 2 }
$deadlineS = [double](Get-Setting ([pscustomobject]@{}) $defaults 'deadline_s' 60)
$deadline = (Get-Date).AddSeconds($deadlineS)
$results = @()

foreach ($probe in $cfg.probes) {
    if ($Only.Count -and -not ($Only -contains $probe.name)) { continue }
    $type = if ($probe.type) { $probe.type } elseif ($probe.url) { 'http' } else { 'other' }
    if ($type -ne 'http' -and $type -ne 'version') {
        Write-Output ("SKIP  {0,-28} {1,10}  type '{2}' runs in smoke_probe.py" -f $probe.name, "", $type)
        continue
    }
    $retries = [int](Get-Setting $probe $defaults 'retries' 2)
    $backoff = [double](Get-Setting $probe $defaults 'backoff_s' 0.5)
    $attempts = 0; $r = $null
    for ($i = 0; $i -le $retries; $i++) {
        if ($i -gt 0 -and (Get-Date) -ge $deadline) { $r.detail += " (overall deadline reached)"; break }
        $attempts++
        $r = Invoke-HttpOnce $probe $defaults
        if ($r.ok -or $i -eq $retries) { break }
        $wait = $backoff * [math]::Pow(2, $i)
        if ((Get-Date).AddSeconds($wait) -ge $deadline) { $r.detail += " (overall deadline reached)"; break }
        Start-Sleep -Milliseconds ([int]($wait * 1000))
    }
    $tag = if ($r.ok) { "PASS" } else { "FAIL" }
    $suffix = if ($attempts -gt 1) { " after $attempts attempts" } else { "" }
    Write-Output ("{0}  {1,-28} {2,8:N1}ms  {3}{4}" -f $tag, $probe.name, $r.ms, $r.detail, $suffix)
    $results += [pscustomobject]@{ name = $probe.name; type = $type; ok = [bool]$r.ok; ms = [math]::Round($r.ms, 1); attempts = $attempts; detail = $r.detail }
}

$failed = @($results | Where-Object { -not $_.ok }).Count
Write-Output ""
Write-Output ("{0}/{1} probes passed" -f ($results.Count - $failed), $results.Count)
if ($Json) {
    [pscustomobject]@{ tool = "smoke-probe.ps1"; at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ"); ok = ($failed -eq 0); results = $results } |
        ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $Json -Encoding UTF8
}
if ($failed) { exit 1 } else { exit 0 }
