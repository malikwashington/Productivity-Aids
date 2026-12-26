#!/usr/bin/env python3
"""env_doctor.py - day-one machine readiness report, with the fix for every finding.

Answers "can this machine build and ship the stack on day one, and if not, what exactly do I do?":
interpreters and versions, proxy variables, corporate CA trust, package index reachability, Windows
long paths, write access, git line endings, free disk and clock skew. Each finding carries its
status (ok / warn / blocker / skip) and the concrete fix, so the report is also the to-do list.

Offline by default: nothing touches the network unless --online is given. The network code paths
(TLS verify against an internal URL, package index HEAD, HTTPS Date header for clock skew) are real
and are exercised in tests through an injected opener.

Usage:
    python env_doctor.py --config env-doctor.json --stack python [--stack node ...]
                         [--target-dir DIR] [--json] [--offline | --online]
                         [--emit-preflight gates.json] [--preflight gates.json] [--root DIR]

Inputs:
    --config          env-doctor JSON (copy env-doctor.example.json). Declares the tools for each
                      stack, the minimum versions, thresholds, and optional internal URLs.
    --stack           which stack(s) to check; repeatable. "base" tools are always checked.
    --target-dir      folder that must be writable (default: config target_dir, else cwd)
    --online          allow network checks (CA verify, package index, clock skew)
    --preflight       also run the checks in a preflight JSON ({"preflight": {"checks": [...]}},
                      the shape of the claude-hooks module's phase-gates/preflight-checks.ps1). Failed
                      checks are blockers.
    --root            base for relative paths in --preflight checks (default: cwd)
    --emit-preflight  write the stack's checks as preflight JSON so the PowerShell gate can re-run
                      them without Python

Outputs:
    a text report (or --json: {"summary": {...}, "findings": [...]}) - one line per finding with its
    fix. Values of environment variables are never printed; proxy URLs are shown with credentials
    removed.

Exit codes: 0 no blockers (warnings allowed), 1 at least one blocker, 2 bad input or config.
"""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional

OK, WARN, BLOCKER, SKIP = "ok", "warn", "blocker", "skip"
VERSION_RE = re.compile(r"(\d+(?:\.\d+)+)")
CA_ENV_VARS = ["REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS", "PIP_CERT"]
PREFLIGHT_TYPES = {"pathExists", "commandExists", "envVarSet", "fileFreshness", "command"}


class ConfigError(Exception):
    pass


def finding(fid: str, status: str, detail: str, fix: str = "") -> Dict[str, str]:
    return {"id": fid, "status": status, "detail": detail, "fix": fix if status in (WARN, BLOCKER) else ""}


def default_runner(argv: List[str], timeout: int = 15) -> subprocess.CompletedProcess:
    """Run argv (no shell). The single seam tests replace."""
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)


def parse_version(text: str) -> Optional[tuple]:
    m = VERSION_RE.search(text or "")
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def version_ok(found: tuple, minimum: str) -> bool:
    want = tuple(int(p) for p in minimum.split("."))
    n = max(len(found), len(want))
    return found + (0,) * (n - len(found)) >= want + (0,) * (n - len(want))


def env_get(env: Dict[str, str], name: str) -> str:
    """Case-insensitive lookup; proxies are honoured in either case by most clients."""
    if name in env:
        return env[name]
    low = name.lower()
    for k, v in env.items():
        if k.lower() == low:
            return v
    return ""


def redact_url(url: str) -> str:
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return "<unparseable>"
    host = p.hostname or ""
    if p.port:
        host += ":%d" % p.port
    return "%s://%s%s" % (p.scheme or "?", ("<credentials>@" if p.username or p.password else ""), host)


# ----------------------------------------------------------------------------------------- checks
def check_tools(tools: List[dict], runner: Callable, which: Callable) -> List[dict]:
    out = []
    for t in tools:
        name = t["name"]
        sev = t.get("severity", BLOCKER)
        alternatives = [name] + list(t.get("alternatives", []))
        exe = next((a for a in alternatives if which(a)), None)
        if not exe:
            out.append(finding("tool:" + name, sev, "%s not found on PATH" % " / ".join(alternatives),
                               t.get("fix", "install %s and make sure it is on PATH" % name)))
            continue
        # run the resolved path: on Windows "npm" is npm.cmd, which CreateProcess will not find by bare name
        resolved = which(exe) or exe
        argv = [resolved if os.path.isabs(str(resolved)) else exe] + list(t.get("version_args", ["--version"]))
        try:
            cp = runner(argv)
            text = (cp.stdout or "") + (cp.stderr or "")
        except (OSError, subprocess.SubprocessError) as e:
            out.append(finding("tool:" + name, sev, "%s found but did not run: %s" % (exe, type(e).__name__),
                               "check the install of %s (a broken shim or a blocked binary)" % exe))
            continue
        ver = parse_version(text)
        minimum = t.get("min")
        if minimum and ver is None:
            out.append(finding("tool:" + name, WARN, "%s ran but printed no version" % exe,
                               "run `%s` by hand and confirm it is the expected tool" % " ".join(argv)))
        elif minimum and not version_ok(ver, minimum):
            out.append(finding("tool:" + name, sev, "%s %s is older than %s" % (exe, ".".join(map(str, ver)), minimum),
                               t.get("fix", "upgrade %s to %s or later" % (name, minimum))))
        else:
            out.append(finding("tool:" + name, OK, "%s %s" % (exe, ".".join(map(str, ver)) if ver else "present")))
    return out


def check_proxy(env: Dict[str, str]) -> List[dict]:
    out = []
    https, http, no = env_get(env, "HTTPS_PROXY"), env_get(env, "HTTP_PROXY"), env_get(env, "NO_PROXY")
    if not https and not http:
        return [finding("proxy", OK, "no HTTP(S)_PROXY set (direct connection assumed)")]
    for name, val in (("HTTPS_PROXY", https), ("HTTP_PROXY", http)):
        if not val:
            continue
        p = urllib.parse.urlsplit(val)
        if p.username or p.password:
            out.append(finding("proxy:" + name.lower(), WARN, "%s embeds credentials (%s)" % (name, redact_url(val)),
                               "remove credentials from the proxy URL; use the OS credential store or NTLM-aware proxy auth"))
        elif not p.scheme or not p.hostname:
            out.append(finding("proxy:" + name.lower(), BLOCKER, "%s is not a URL" % name,
                               "set %s=http://<proxy-host>:<port>" % name))
        else:
            out.append(finding("proxy:" + name.lower(), OK, "%s -> %s" % (name, redact_url(val))))
    if https and not http:
        out.append(finding("proxy:http_proxy", WARN, "HTTPS_PROXY set but HTTP_PROXY is not",
                           "set HTTP_PROXY to the same proxy; some tools only read one of them"))
    if not no:
        out.append(finding("proxy:no_proxy", WARN, "a proxy is set but NO_PROXY is empty",
                           "set NO_PROXY=localhost,127.0.0.1,.<internal-domain> so internal hosts bypass the proxy"))
    else:
        missing = [h for h in ("localhost", "127.0.0.1") if h not in [x.strip() for x in no.split(",")]]
        out.append(finding("proxy:no_proxy", WARN if missing else OK,
                           "NO_PROXY lacks %s" % ", ".join(missing) if missing else "NO_PROXY set (%d entries)" % len(no.split(",")),
                           "add %s to NO_PROXY" % ",".join(missing)))
    return out


def check_ca_vars(env: Dict[str, str], runner: Callable, which: Callable, required: bool) -> List[dict]:
    out = []
    any_set = False
    for var in CA_ENV_VARS:
        val = env_get(env, var)
        if not val:
            out.append(finding("ca:" + var, SKIP, "%s not set" % var))
            continue
        any_set = True
        if Path(val).is_file():
            out.append(finding("ca:" + var, OK, "%s points to an existing file" % var))
        else:
            out.append(finding("ca:" + var, BLOCKER, "%s points to a file that does not exist" % var,
                               "export the corporate root CA to PEM (powershell/env-doctor.ps1 -ExportCaBundle) and point %s at it" % var))
    if which("git"):
        try:
            cp = runner(["git", "config", "--get", "http.sslCAInfo"])
            val = (cp.stdout or "").strip()
        except (OSError, subprocess.SubprocessError):
            val = ""
        if val:
            any_set = True
            ok = Path(os.path.expanduser(val)).is_file()
            out.append(finding("ca:git-http.sslCAInfo", OK if ok else BLOCKER,
                               "git http.sslCAInfo %s" % ("points to an existing file" if ok else "points to a missing file"),
                               "git config --global http.sslCAInfo <path-to-ca-bundle.pem>"))
        else:
            out.append(finding("ca:git-http.sslCAInfo", SKIP, "git http.sslCAInfo not set"))
    if required and not any_set:
        out.append(finding("ca:any", WARN, "corporate CA trust required but no CA bundle variable is set",
                           "see REMEDIATIONS.md#corporate-ca: export the root CA to PEM, then set REQUESTS_CA_BUNDLE, "
                           "SSL_CERT_FILE, NODE_EXTRA_CA_CERTS, PIP_CERT and git http.sslCAInfo"))
    return out


def tls_context(env: Dict[str, str]) -> ssl.SSLContext:
    bundle = env_get(env, "SSL_CERT_FILE") or env_get(env, "REQUESTS_CA_BUNDLE")
    if bundle and Path(bundle).is_file():
        return ssl.create_default_context(cafile=bundle)
    return ssl.create_default_context()


def default_opener(url: str, context: ssl.SSLContext, timeout: int = 10):
    """HEAD the URL; return (status, headers dict). The seam tests replace."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "env-doctor"})
    with urllib.request.urlopen(req, context=context, timeout=timeout) as r:  # noqa: S310 - https from config only
        return r.status, dict(r.headers.items())


def check_ca_verify(url: str, env: Dict[str, str], online: bool, opener: Callable) -> dict:
    if not url:
        return finding("ca:verify", SKIP, "no internal_https_url configured")
    if not online:
        return finding("ca:verify", SKIP, "offline: would verify TLS to %s" % redact_url(url))
    try:
        opener(url, tls_context(env))
        return finding("ca:verify", OK, "Python ssl verified %s" % redact_url(url))
    except ssl.SSLCertVerificationError as e:
        return finding("ca:verify", BLOCKER, "certificate verify failed for %s (%s)" % (redact_url(url), e.verify_message),
                       "the corporate root CA is not trusted by Python: see REMEDIATIONS.md#corporate-ca")
    except Exception as e:  # network errors are not a trust problem
        if isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
            return finding("ca:verify", BLOCKER, "certificate verify failed for %s" % redact_url(url),
                           "the corporate root CA is not trusted by Python: see REMEDIATIONS.md#corporate-ca")
        return finding("ca:verify", WARN, "could not reach %s (%s)" % (redact_url(url), type(e).__name__),
                       "check proxy settings and that the URL is reachable from this network")


def check_indexes(urls: List[str], env: Dict[str, str], online: bool, opener: Callable) -> List[dict]:
    out = []
    for u in urls:
        sp = urllib.parse.urlsplit(u)
        fid = "index:" + (sp.hostname or u) + sp.path.rstrip("/")
        if not online:
            out.append(finding(fid, SKIP, "offline: would HEAD %s" % redact_url(u)))
            continue
        try:
            status, _ = opener(u, tls_context(env))
            ok = 200 <= int(status) < 400
            out.append(finding(fid, OK if ok else WARN, "%s answered %s" % (redact_url(u), status),
                               "check the mirror URL and your access to it"))
        except Exception as e:
            out.append(finding(fid, BLOCKER, "%s unreachable (%s)" % (redact_url(u), type(e).__name__),
                               "configure the internal mirror (pip.ini index-url / .npmrc registry) and proxy: "
                               "see REMEDIATIONS.md#package-index"))
    return out


def check_clock(url: str, online: bool, opener: Callable, max_skew: float, now: Callable = time.time) -> dict:
    if not url:
        return finding("clock", SKIP, "no clock_url configured")
    if not online:
        return finding("clock", SKIP, "offline: would compare the Date header of %s" % redact_url(url))
    try:
        _, headers = opener(url, ssl.create_default_context())
        date = next((v for k, v in headers.items() if k.lower() == "date"), None)
        if not date:
            return finding("clock", WARN, "no Date header from %s" % redact_url(url), "use a different clock_url")
        server = email.utils.parsedate_to_datetime(date).timestamp()
    except Exception as e:
        return finding("clock", WARN, "clock check failed (%s)" % type(e).__name__, "check clock_url and network")
    skew = now() - server
    if abs(skew) > max_skew:
        return finding("clock", BLOCKER, "local clock is %+.0fs off the server" % skew,
                       "resync time (Windows: w32tm /resync; Linux: chronyc makestep). Skew breaks TLS, SSO and signed URLs")
    return finding("clock", OK, "skew %+.1fs (limit %ss)" % (skew, max_skew))


def check_long_paths(platform: str = sys.platform, reader: Optional[Callable] = None) -> dict:
    if not platform.startswith("win"):
        return finding("windows:long-paths", SKIP, "not Windows")
    try:
        if reader is None:
            import winreg  # only on Windows

            def reader():
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
                    return winreg.QueryValueEx(k, "LongPathsEnabled")[0]
        val = reader()
    except OSError:
        val = 0
    if int(val or 0) == 1:
        return finding("windows:long-paths", OK, "LongPathsEnabled=1")
    return finding("windows:long-paths", WARN, "LongPathsEnabled is not 1 (paths over 260 chars fail)",
                   "admin: Set-ItemProperty HKLM:\\SYSTEM\\CurrentControlSet\\Control\\FileSystem LongPathsEnabled 1; "
                   "and git config --global core.longpaths true")


def check_write(target: Path) -> dict:
    if not target.is_dir():
        return finding("write:target", BLOCKER, "target folder does not exist: %s" % target, "create it or pass --target-dir")
    try:
        fd, p = tempfile.mkstemp(prefix=".env-doctor-", dir=str(target))
        os.close(fd)
        os.remove(p)
        return finding("write:target", OK, "can write to %s" % target)
    except OSError as e:
        return finding("write:target", BLOCKER, "cannot write to %s (%s)" % (target, type(e).__name__),
                       "pick a folder you own (not a synced or read-only share), or fix its ACL")


def check_autocrlf(expected: str, runner: Callable, which: Callable) -> dict:
    if not which("git"):
        return finding("git:autocrlf", SKIP, "git not on PATH")
    try:
        val = (runner(["git", "config", "--get", "core.autocrlf"]).stdout or "").strip().lower() or "unset"
    except (OSError, subprocess.SubprocessError):
        val = "unset"
    if not expected or val == expected.lower():
        return finding("git:autocrlf", OK, "core.autocrlf=%s" % val)
    return finding("git:autocrlf", WARN, "core.autocrlf=%s, expected %s" % (val, expected),
                   "git config --global core.autocrlf %s (and commit a .gitattributes: * text=auto eol=lf)" % expected)


def check_disk(target: Path, min_free_gb: float, usage: Callable = shutil.disk_usage) -> dict:
    try:
        free = usage(str(target if target.exists() else Path.cwd())).free / 1024 ** 3
    except OSError as e:
        return finding("disk:free", WARN, "could not read disk usage (%s)" % type(e).__name__, "check the volume")
    if free < min_free_gb:
        return finding("disk:free", BLOCKER, "%.1f GB free, need %s GB" % (free, min_free_gb),
                       "free space (package caches: pip cache purge, npm cache clean --force, docker system prune)")
    return finding("disk:free", OK, "%.1f GB free" % free)


# -------------------------------------------------------------------------------------- preflight
def to_preflight(tools: List[dict], cfg: dict, target: Path) -> dict:
    checks = []
    for t in tools:
        checks.append({"name": "%s on PATH" % t["name"], "type": "commandExists", "command": t["name"]})
    for var in cfg.get("required_env", []):
        checks.append({"name": "%s set" % var, "type": "envVarSet", "var": var})
    checks.append({"name": "target folder present", "type": "pathExists", "path": str(target)})
    return {"preflight": {"checks": checks}}


def run_preflight(doc: dict, root: Path, env: Dict[str, str], runner: Callable, which: Callable,
                  now: Callable = time.time) -> List[dict]:
    checks = (doc.get("preflight") or {}).get("checks")
    if not isinstance(checks, list) or not checks:
        raise ConfigError("preflight.checks is empty or missing; nothing would be verified")
    out = []
    for i, c in enumerate(checks, 1):
        name = c.get("name", "check %d" % i)
        typ = c.get("type", "")
        fid = "preflight:" + name
        ok, why = False, ""
        if typ not in PREFLIGHT_TYPES:
            why = "unknown check type '%s'" % typ
        elif typ == "pathExists":
            p = root / c.get("path", "")
            ok, why = p.exists(), "not found: %s" % p
        elif typ == "commandExists":
            ok, why = bool(which(c.get("command", ""))), "'%s' is not on PATH" % c.get("command", "")
        elif typ == "envVarSet":
            ok, why = bool(env_get(env, c.get("var", "")).strip()), "environment variable '%s' is not set" % c.get("var", "")
        elif typ == "fileFreshness":
            p = root / c.get("path", "")
            if not p.exists():
                why = "not found: %s" % p
            else:
                age = (now() - p.stat().st_mtime) / 3600
                ok, why = age <= float(c.get("maxAgeHours", 24)), "%dh old, over the %sh limit" % (age, c.get("maxAgeHours", 24))
        elif typ == "command":
            run = c.get("run") or []
            if not run:
                why = "no command configured"
            else:
                try:
                    rc = runner([str(a) for a in run]).returncode
                    ok, why = rc == 0, "exited %s" % rc
                except (OSError, subprocess.SubprocessError) as e:
                    why = type(e).__name__
        out.append(finding(fid, OK if ok else BLOCKER, name if ok else why, "see the preflight check '%s'" % name))
    return out


# ------------------------------------------------------------------------------------------ main
def load_config(path: Path) -> dict:
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError("cannot read config %s: %s" % (path, e))
    if not isinstance(cfg.get("stacks"), dict):
        raise ConfigError("config needs a 'stacks' object")
    for sname, tools in cfg["stacks"].items():
        for t in tools:
            if "name" not in t:
                raise ConfigError("stack '%s' has a tool without a name" % sname)
            if t.get("min") and not re.fullmatch(r"\d+(\.\d+)*", str(t["min"])):
                raise ConfigError("tool '%s' min '%s' is not a dotted version" % (t["name"], t["min"]))
            if t.get("severity", BLOCKER) not in (WARN, BLOCKER):
                raise ConfigError("tool '%s' severity must be warn or blocker" % t["name"])
    return cfg


def diagnose(cfg: dict, stacks: List[str], target: Path, online: bool, env: Dict[str, str],
             runner: Callable = default_runner, which: Callable = shutil.which, opener: Callable = default_opener,
             platform: str = sys.platform) -> List[dict]:
    unknown = [s for s in stacks if s not in cfg["stacks"]]
    if unknown:
        raise ConfigError("unknown stack(s): %s (have: %s)" % (", ".join(unknown), ", ".join(sorted(cfg["stacks"]))))
    tools, seen = [], set()
    for s in ["base"] * ("base" in cfg["stacks"]) + stacks:
        for t in cfg["stacks"][s]:
            if t["name"] not in seen:
                seen.add(t["name"])
                tools.append(t)
    f = check_tools(tools, runner, which)
    f += check_proxy(env)
    f += check_ca_vars(env, runner, which, bool(cfg.get("corporate_ca_required", False)))
    f.append(check_ca_verify(cfg.get("internal_https_url", ""), env, online, opener))
    f += check_indexes(cfg.get("package_index_urls", []), env, online, opener)
    f.append(check_long_paths(platform))
    f.append(check_write(target))
    f.append(check_autocrlf(cfg.get("expected_autocrlf", ""), runner, which))
    f.append(check_disk(target, float(cfg.get("min_free_gb", 5))))
    f.append(check_clock(cfg.get("clock_url", ""), online, opener, float(cfg.get("max_clock_skew_seconds", 120))))
    return f


def render_text(findings: List[dict]) -> str:
    lines = []
    for x in findings:
        lines.append("%-8s %-28s %s" % (x["status"].upper(), x["id"], x["detail"]))
        if x["fix"]:
            lines.append("%-8s %-28s fix: %s" % ("", "", x["fix"]))
    s = summarize(findings)
    lines.append("")
    lines.append("%d ok, %d warn, %d blocker, %d skip" % (s[OK], s[WARN], s[BLOCKER], s[SKIP]))
    return "\n".join(lines)


def summarize(findings: List[dict]) -> Dict[str, int]:
    s = {OK: 0, WARN: 0, BLOCKER: 0, SKIP: 0}
    for x in findings:
        s[x["status"]] += 1
    return s


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Day-one machine readiness report.")
    ap.add_argument("--config", required=True)
    ap.add_argument("--stack", action="append", default=[])
    ap.add_argument("--target-dir")
    ap.add_argument("--json", action="store_true")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--offline", dest="online", action="store_false")
    g.add_argument("--online", dest="online", action="store_true")
    ap.set_defaults(online=False)
    ap.add_argument("--preflight")
    ap.add_argument("--root")
    ap.add_argument("--emit-preflight")
    a = ap.parse_args(argv)
    try:
        cfg = load_config(Path(a.config))
        target = Path(a.target_dir or cfg.get("target_dir") or ".").expanduser()
        env = dict(os.environ)
        findings = diagnose(cfg, a.stack, target, a.online, env)
        if a.preflight:
            try:
                doc = json.loads(Path(a.preflight).read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise ConfigError("cannot read preflight %s: %s" % (a.preflight, e))
            findings += run_preflight(doc, Path(a.root or "."), env, default_runner, shutil.which)
        if a.emit_preflight:
            tools = [t for s in ["base"] * ("base" in cfg["stacks"]) + a.stack for t in cfg["stacks"][s]]
            Path(a.emit_preflight).write_text(json.dumps(to_preflight(tools, cfg, target), indent=2) + "\n", encoding="utf-8")
    except ConfigError as e:
        print("env-doctor: %s" % e, file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps({"summary": summarize(findings), "online": a.online, "findings": findings}, indent=2))
    else:
        print(render_text(findings))
    return 1 if any(x["status"] == BLOCKER for x in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
