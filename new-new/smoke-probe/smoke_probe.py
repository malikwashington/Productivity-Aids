#!/usr/bin/env python3
"""smoke_probe.py - config-driven smoke tests for a freshly deployed service.

Answers "is the thing we just deployed actually up, answering correctly, fast enough, and running
the build we think it is?". One probes.json describes HTTP, TCP, command and /version checks; the
same file drives a one-shot gate after deploy, a scheduled uptime watch, and a small smoke-level
load check. Standard library only, so it runs wherever Python 3.9+ does.

Usage:
    python smoke_probe.py run   --config probes.json [--only NAME ...] [--json out.json] [--junit out.xml]
                                [--ca-bundle ca.pem] [--proxy http://proxy.example.com:8080]
    python smoke_probe.py watch --config probes.json --every 60 --count N [--out uptime.jsonl]
    python smoke_probe.py load  --config probes.json --probe NAME --rps 10 --duration 30 --concurrency 4
                                [--max-error-rate 0.01] [--p95-ms 500] [--json out.json]
    python smoke_probe.py from-openapi spec.json --base-url https://svc.example.com [--out probes.json]

Inputs:
    probes.json   {"defaults": {...}, "probes": [...]}  - see smoke-probe.example.json.
                  Probe types:
                    http     method, url, headers (static), headers_env {Header: ENV_VAR_NAME},
                             header_prefix {Header: "Bearer "}, body | json_body, expect_status,
                             asserts [{path, equals|exists|regex}] and [{regex}] on the raw body,
                             max_ms, retries, backoff_s, follow_redirects
                    tcp      host, port, max_ms
                    command  argv (list; never a shell), expect_exit, stdout_regex, timeout_s
                    version  url, path (default $.digest), expect_digest | expect_digest_env
                  Secrets: headers_env names an environment variable; its value is sent but never
                  printed or written to any output file.
    --ca-bundle   PEM bundle for TLS verification (overrides defaults.ca_bundle)
    --proxy       explicit proxy URL (overrides defaults.proxy; otherwise HTTP(S)_PROXY env is used)

Outputs:
    stdout        one line per probe: PASS | FAIL  name  ms  detail
    --json        machine-readable results
    --junit       JUnit XML (one testcase per probe) for any CI test-report widget
    watch --out   one JSONL line per round (ts, ok, passed, failed, failing probe names)
    load          p50 / p95 / p99 latency, error rate, achieved rps

Exit codes: 0 all probes pass, 1 any probe failed / load budget breached, 2 bad input or config.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape, quoteattr

VERSION = "0.1.0"

# Hard ceilings for `load`. This is a smoke-level load check, not a load-test harness.
MAX_RPS = 50
MAX_CONCURRENCY = 16
MAX_DURATION_S = 300

DEFAULTS = {
    "timeout_s": 10.0,
    "max_ms": 2000,
    "retries": 2,
    "backoff_s": 0.5,
    "deadline_s": 60.0,
    "ca_bundle": None,
    "proxy": None,
    "follow_redirects": True,
}


class ConfigError(Exception):
    pass


def utcnow() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- config

def load_config(path: str) -> Dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config not found: {path}")
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"config is not valid JSON: {e}")
    if not isinstance(cfg, dict) or not isinstance(cfg.get("probes"), list):
        raise ConfigError("config must be an object with a 'probes' list")
    names = set()
    for i, pr in enumerate(cfg["probes"]):
        if not isinstance(pr, dict) or not pr.get("name"):
            raise ConfigError(f"probe #{i} needs a 'name'")
        if pr["name"] in names:
            raise ConfigError(f"duplicate probe name: {pr['name']}")
        names.add(pr["name"])
        kind = probe_type(pr)
        need = {"http": ["url"], "version": ["url"], "tcp": ["host", "port"], "command": ["argv"]}[kind]
        for k in need:
            if k not in pr:
                raise ConfigError(f"probe {pr['name']}: '{kind}' probe needs '{k}'")
        if kind == "command" and not (isinstance(pr["argv"], list) and pr["argv"]):
            raise ConfigError(f"probe {pr['name']}: argv must be a non-empty list (no shell strings)")
    return cfg


def probe_type(pr: Dict[str, Any]) -> str:
    t = pr.get("type") or ("http" if "url" in pr else "tcp" if "port" in pr else "command" if "argv" in pr else "")
    if t not in ("http", "tcp", "command", "version"):
        raise ConfigError(f"probe {pr.get('name')}: unknown type {t!r}")
    return t


def setting(pr: Dict[str, Any], defaults: Dict[str, Any], key: str) -> Any:
    if key in pr:
        return pr[key]
    if key in defaults:
        return defaults[key]
    return DEFAULTS[key]


# --------------------------------------------------------------------------- JSONPath-lite

_TOKEN = re.compile(r"\.([A-Za-z_][\w\-]*)|\[(\d+)\]|\[['\"]([^'\"]+)['\"]\]")
_MISSING = object()


def json_path(doc: Any, path: str) -> Any:
    """Resolve $.a.b[0].c / $['a-b'] against parsed JSON. Returns _MISSING when absent."""
    if not path.startswith("$"):
        raise ConfigError(f"JSONPath must start with $: {path}")
    rest, cur = path[1:], doc
    pos = 0
    while pos < len(rest):
        m = _TOKEN.match(rest, pos)
        if not m:
            raise ConfigError(f"unsupported JSONPath syntax at {rest[pos:]!r} in {path}")
        key, idx, qkey = m.groups()
        if idx is not None:
            if not isinstance(cur, list) or int(idx) >= len(cur):
                return _MISSING
            cur = cur[int(idx)]
        else:
            k = key if key is not None else qkey
            if not isinstance(cur, dict) or k not in cur:
                return _MISSING
            cur = cur[k]
        pos = m.end()
    return cur


def check_asserts(asserts: List[Dict[str, Any]], body: str) -> List[str]:
    """Return a list of failure messages (empty = all asserts hold)."""
    fails: List[str] = []
    parsed: Any = _MISSING
    for a in asserts or []:
        if "path" not in a:
            if "regex" in a and not re.search(a["regex"], body):
                fails.append(f"body !~ /{a['regex']}/")
            continue
        if parsed is _MISSING:
            try:
                parsed = json.loads(body)
            except ValueError:
                fails.append("body is not JSON")
                return fails
        val = json_path(parsed, a["path"])
        if "exists" in a:
            if (val is not _MISSING) != bool(a["exists"]):
                fails.append(f"{a['path']} exists={val is not _MISSING}")
        elif val is _MISSING:
            fails.append(f"{a['path']} missing")
        elif "equals" in a and val != a["equals"]:
            fails.append(f"{a['path']} = {short(val)} (want {short(a['equals'])})")
        elif "regex" in a and not re.search(a["regex"], str(val)):
            fails.append(f"{a['path']} = {short(val)} !~ /{a['regex']}/")
    return fails


def short(v: Any, n: int = 60) -> str:
    s = json.dumps(v) if not isinstance(v, str) else v
    return s if len(s) <= n else s[: n - 3] + "..."


# --------------------------------------------------------------------------- HTTP

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # type: ignore[override]
        return None


def build_opener(ca_bundle: Optional[str], proxy: Optional[str], follow: bool) -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context(cafile=ca_bundle) if ca_bundle else ssl.create_default_context()
    handlers: List[Any] = [urllib.request.HTTPSHandler(context=ctx)]
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler())  # honours HTTP(S)_PROXY / NO_PROXY
    if not follow:
        handlers.append(_NoRedirect())
    return urllib.request.build_opener(*handlers)


def resolve_headers(pr: Dict[str, Any]) -> Tuple[Dict[str, str], List[str]]:
    headers = dict(pr.get("headers") or {})
    missing = []
    prefixes = pr.get("header_prefix") or {}
    for h, env_name in (pr.get("headers_env") or {}).items():
        val = os.environ.get(env_name)
        if val is None:
            missing.append(env_name)
        else:
            headers[h] = prefixes.get(h, "") + val
    return headers, missing


def http_once(pr: Dict[str, Any], defaults: Dict[str, Any], opts: Dict[str, Any]) -> Tuple[bool, float, str, int]:
    headers, missing = resolve_headers(pr)
    if missing:
        return False, 0.0, "env var not set: " + ", ".join(missing), 0
    data = None
    if "json_body" in pr:
        data = json.dumps(pr["json_body"]).encode()
        headers.setdefault("Content-Type", "application/json")
    elif "body" in pr:
        data = str(pr["body"]).encode()
    method = pr.get("method", "POST" if data else "GET").upper()
    req = urllib.request.Request(pr["url"], data=data, method=method, headers=headers)
    opener = build_opener(opts.get("ca_bundle") or setting(pr, defaults, "ca_bundle"),
                          opts.get("proxy") or setting(pr, defaults, "proxy"),
                          bool(setting(pr, defaults, "follow_redirects")))
    timeout = float(setting(pr, defaults, "timeout_s"))
    t0 = time.perf_counter()
    try:
        with opener.open(req, timeout=timeout) as resp:
            status, body = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        try:
            status, body = e.code, e.read() or b""
        finally:
            e.close()
    except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as e:
        ms = (time.perf_counter() - t0) * 1000
        return False, ms, f"{type(e).__name__}: {getattr(e, 'reason', e)}", 0
    ms = (time.perf_counter() - t0) * 1000
    text = body.decode("utf-8", errors="replace")
    fails = []
    want = pr.get("expect_status", 200)
    want_list = want if isinstance(want, list) else [want]
    if status not in want_list:
        fails.append(f"status {status} (want {want})")
    asserts = list(pr.get("asserts") or [])
    if probe_type(pr) == "version":
        expected = pr.get("expect_digest")
        if expected is None and pr.get("expect_digest_env"):
            expected = os.environ.get(pr["expect_digest_env"])
            if expected is None:
                fails.append(f"env var not set: {pr['expect_digest_env']}")
        if expected is not None:
            asserts.append({"path": pr.get("path", "$.digest"), "equals": expected})
    if not fails:
        fails += check_asserts(asserts, text)
    max_ms = float(setting(pr, defaults, "max_ms"))
    if ms > max_ms:
        fails.append(f"{ms:.0f}ms > max_ms {max_ms:.0f}")
    return (not fails), ms, "; ".join(fails) or f"status {status}", status


def tcp_once(pr: Dict[str, Any], defaults: Dict[str, Any], opts: Dict[str, Any]) -> Tuple[bool, float, str, int]:
    timeout = float(setting(pr, defaults, "timeout_s"))
    t0 = time.perf_counter()
    try:
        with socket.create_connection((pr["host"], int(pr["port"])), timeout=timeout):
            pass
    except OSError as e:
        return False, (time.perf_counter() - t0) * 1000, f"connect failed: {e.__class__.__name__}", 0
    ms = (time.perf_counter() - t0) * 1000
    max_ms = float(setting(pr, defaults, "max_ms"))
    if ms > max_ms:
        return False, ms, f"{ms:.0f}ms > max_ms {max_ms:.0f}", 0
    return True, ms, "connected", 0


def command_once(pr: Dict[str, Any], defaults: Dict[str, Any], opts: Dict[str, Any]) -> Tuple[bool, float, str, int]:
    timeout = float(setting(pr, defaults, "timeout_s"))
    t0 = time.perf_counter()
    try:
        cp = subprocess.run([str(a) for a in pr["argv"]], shell=False, capture_output=True,
                            text=True, timeout=timeout)
    except FileNotFoundError:
        return False, 0.0, f"command not found: {pr['argv'][0]}", 0
    except subprocess.TimeoutExpired:
        return False, timeout * 1000, f"timed out after {timeout}s", 0
    ms = (time.perf_counter() - t0) * 1000
    fails = []
    want = int(pr.get("expect_exit", 0))
    if cp.returncode != want:
        fails.append(f"exit {cp.returncode} (want {want})")
    if pr.get("stdout_regex") and not re.search(pr["stdout_regex"], cp.stdout or ""):
        fails.append(f"stdout !~ /{pr['stdout_regex']}/")
    max_ms = float(setting(pr, defaults, "max_ms"))
    if ms > max_ms:
        fails.append(f"{ms:.0f}ms > max_ms {max_ms:.0f}")
    return (not fails), ms, "; ".join(fails) or f"exit {cp.returncode}", cp.returncode


RUNNERS: Dict[str, Callable[..., Tuple[bool, float, str, int]]] = {
    "http": http_once, "version": http_once, "tcp": tcp_once, "command": command_once,
}


def run_probe(pr: Dict[str, Any], defaults: Dict[str, Any], opts: Dict[str, Any],
              deadline: float, sleep: Callable[[float], None] = time.sleep) -> Dict[str, Any]:
    kind = probe_type(pr)
    retries = int(setting(pr, defaults, "retries"))
    backoff = float(setting(pr, defaults, "backoff_s"))
    attempts, ok, ms, detail = 0, False, 0.0, ""
    for attempt in range(retries + 1):
        if attempt and time.monotonic() >= deadline:
            detail += " (overall deadline reached)"
            break
        attempts += 1
        ok, ms, detail, _ = RUNNERS[kind](pr, defaults, opts)
        if ok or attempt == retries:
            break
        wait = backoff * (2 ** attempt)
        if time.monotonic() + wait >= deadline:
            detail += " (overall deadline reached)"
            break
        sleep(wait)
    return {"name": pr["name"], "type": kind, "ok": ok, "ms": round(ms, 1),
            "attempts": attempts, "detail": detail}


def run_all(cfg: Dict[str, Any], opts: Dict[str, Any], only: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    defaults = cfg.get("defaults") or {}
    probes = cfg["probes"]
    if only:
        unknown = set(only) - {p["name"] for p in probes}
        if unknown:
            raise ConfigError("unknown probe(s): " + ", ".join(sorted(unknown)))
        probes = [p for p in probes if p["name"] in only]
    deadline = time.monotonic() + float(defaults.get("deadline_s", DEFAULTS["deadline_s"]))
    return [run_probe(p, defaults, opts, deadline) for p in probes]


# --------------------------------------------------------------------------- outputs

def junit_xml(results: List[Dict[str, Any]], suite: str = "smoke-probe") -> str:
    fails = sum(1 for r in results if not r["ok"])
    total_s = sum(r["ms"] for r in results) / 1000
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<testsuite name={quoteattr(suite)} tests="{len(results)}" failures="{fails}" '
           f'errors="0" time="{total_s:.3f}" timestamp="{utcnow()}">']
    for r in results:
        attrs = f'classname={quoteattr(suite + "." + r["type"])} name={quoteattr(r["name"])} time="{r["ms"] / 1000:.3f}"'
        if r["ok"]:
            out.append(f"  <testcase {attrs}/>")
        else:
            out.append(f"  <testcase {attrs}>")
            out.append(f'    <failure message={quoteattr(r["detail"])}>{escape(r["detail"])}</failure>')
            out.append("  </testcase>")
    out.append("</testsuite>")
    return "\n".join(out) + "\n"


def print_results(results: List[Dict[str, Any]]) -> None:
    for r in results:
        tag = "PASS" if r["ok"] else "FAIL"
        retry = f" after {r['attempts']} attempts" if r["attempts"] > 1 else ""
        print(f"{tag:4}  {r['name']:<28} {r['ms']:>8.1f}ms  {r['detail']}{retry}")
    bad = sum(1 for r in results if not r["ok"])
    print(f"\n{len(results) - bad}/{len(results)} probes passed")


def write_outputs(args: argparse.Namespace, payload: Dict[str, Any], results: List[Dict[str, Any]]) -> None:
    if getattr(args, "json", None):
        Path(args.json).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    if getattr(args, "junit", None):
        Path(args.junit).write_text(junit_xml(results), encoding="utf-8")


# --------------------------------------------------------------------------- commands

def opts_from(args: argparse.Namespace) -> Dict[str, Any]:
    return {"ca_bundle": getattr(args, "ca_bundle", None), "proxy": getattr(args, "proxy", None)}


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    results = run_all(cfg, opts_from(args), args.only)
    print_results(results)
    ok = all(r["ok"] for r in results)
    write_outputs(args, {"tool": "smoke-probe", "version": VERSION, "at": utcnow(), "ok": ok,
                         "results": results}, results)
    return 0 if ok else 1


def cmd_watch(args: argparse.Namespace, sleep: Callable[[float], None] = time.sleep) -> int:
    cfg = load_config(args.config)
    if args.every < 0 or args.count < 1:
        raise ConfigError("--every must be >= 0 and --count >= 1")
    out = Path(args.out)
    any_fail = False
    for i in range(args.count):
        results = run_all(cfg, opts_from(args), args.only)
        failed = [r["name"] for r in results if not r["ok"]]
        any_fail = any_fail or bool(failed)
        line = {"ts": utcnow(), "ok": not failed, "passed": len(results) - len(failed),
                "failed": len(failed), "failing": failed,
                "ms": {r["name"]: r["ms"] for r in results}}
        with out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
        print(f"{line['ts']}  {'UP  ' if not failed else 'DOWN'}  {line['passed']}/{len(results)}"
              + (f"  failing: {', '.join(failed)}" if failed else ""))
        if i < args.count - 1:
            sleep(args.every)
    return 1 if any_fail else 0


def percentile(sorted_vals: List[float], pct: float) -> float:
    """Nearest-rank percentile."""
    if not sorted_vals:
        return 0.0
    k = max(1, int(-(-pct * len(sorted_vals) // 100)))  # ceil
    return sorted_vals[min(k, len(sorted_vals)) - 1]


def cmd_load(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if not (0 < args.rps <= MAX_RPS):
        raise ConfigError(f"--rps must be 1..{MAX_RPS} (smoke-level ceiling)")
    if not (0 < args.concurrency <= MAX_CONCURRENCY):
        raise ConfigError(f"--concurrency must be 1..{MAX_CONCURRENCY}")
    if not (0 < args.duration <= MAX_DURATION_S):
        raise ConfigError(f"--duration must be 1..{MAX_DURATION_S} seconds")
    match = [p for p in cfg["probes"] if p["name"] == args.probe]
    if not match:
        raise ConfigError(f"unknown probe: {args.probe}")
    pr = dict(match[0])
    if probe_type(pr) not in ("http", "version"):
        raise ConfigError("load only drives http probes")
    pr["max_ms"] = float("inf")  # latency is measured, not gated per request
    defaults = cfg.get("defaults") or {}
    opts = opts_from(args)
    total = int(args.rps * args.duration)
    start = time.monotonic()

    def one(i: int) -> Tuple[bool, float]:
        delay = start + i / args.rps - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        ok, ms, _, _ = http_once(pr, defaults, opts)
        return ok, ms

    with cf.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        samples = list(pool.map(one, range(total)))
    elapsed = time.monotonic() - start
    lat = sorted(ms for _, ms in samples)
    errors = sum(1 for ok, _ in samples if not ok)
    summary = {"probe": args.probe, "requests": total, "errors": errors,
               "error_rate": round(errors / total, 4) if total else 0.0,
               "achieved_rps": round(total / elapsed, 2) if elapsed else 0.0,
               "p50_ms": round(percentile(lat, 50), 1), "p95_ms": round(percentile(lat, 95), 1),
               "p99_ms": round(percentile(lat, 99), 1), "max_ms": round(lat[-1], 1) if lat else 0.0}
    breaches = []
    if summary["error_rate"] > args.max_error_rate:
        breaches.append(f"error_rate {summary['error_rate']} > {args.max_error_rate}")
    if args.p95_ms is not None and summary["p95_ms"] > args.p95_ms:
        breaches.append(f"p95 {summary['p95_ms']}ms > {args.p95_ms}ms")
    summary["ok"] = not breaches
    summary["breaches"] = breaches
    print(f"{args.probe}: {total} req in {elapsed:.1f}s ({summary['achieved_rps']} rps)  "
          f"p50 {summary['p50_ms']}ms  p95 {summary['p95_ms']}ms  p99 {summary['p99_ms']}ms  "
          f"errors {errors} ({summary['error_rate'] * 100:.2f}%)")
    for b in breaches:
        print(f"FAIL  {b}")
    if args.json:
        Path(args.json).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return 0 if not breaches else 1


def probes_from_openapi(spec: Dict[str, Any], base_url: str) -> Dict[str, Any]:
    probes = []
    for path, item in sorted((spec.get("paths") or {}).items()):
        if "{" in path or not isinstance(item, dict) or "get" not in item:
            continue
        op = item["get"] or {}
        params = list(item.get("parameters") or []) + list(op.get("parameters") or [])
        if any(isinstance(p, dict) and p.get("required") for p in params):
            continue
        codes = [c for c in (op.get("responses") or {}) if str(c).startswith("2")]
        name = op.get("operationId") or ("get" + re.sub(r"[^A-Za-z0-9]+", "-", path).rstrip("-"))
        probes.append({"name": name, "type": "http", "method": "GET",
                       "url": base_url.rstrip("/") + path,
                       "expect_status": int(codes[0]) if codes and str(codes[0]).isdigit() else 200})
    return {"defaults": {"max_ms": 2000, "retries": 1}, "probes": probes}


def cmd_from_openapi(args: argparse.Namespace) -> int:
    try:
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read OpenAPI spec: {e}")
    cfg = probes_from_openapi(spec, args.base_url)
    text = json.dumps(cfg, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {len(cfg['probes'])} probes to {args.out}")
    else:
        sys.stdout.write(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="smoke_probe.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--config", default="probes.json")
        p.add_argument("--only", nargs="*")
        p.add_argument("--ca-bundle")
        p.add_argument("--proxy")

    r = sub.add_parser("run")
    common(r)
    r.add_argument("--json")
    r.add_argument("--junit")
    w = sub.add_parser("watch")
    common(w)
    w.add_argument("--every", type=float, default=60)
    w.add_argument("--count", type=int, default=1)
    w.add_argument("--out", default="uptime.jsonl")
    lo = sub.add_parser("load")
    common(lo)
    lo.add_argument("--probe", required=True)
    lo.add_argument("--rps", type=float, default=5)
    lo.add_argument("--duration", type=float, default=10)
    lo.add_argument("--concurrency", type=int, default=4)
    lo.add_argument("--max-error-rate", type=float, default=0.01)
    lo.add_argument("--p95-ms", type=float)
    lo.add_argument("--json")
    o = sub.add_parser("from-openapi")
    o.add_argument("spec")
    o.add_argument("--base-url", required=True)
    o.add_argument("--out")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return {"run": cmd_run, "watch": cmd_watch, "load": cmd_load,
                "from-openapi": cmd_from_openapi}[args.cmd](args)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
