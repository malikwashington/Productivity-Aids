#!/usr/bin/env python3
"""service_skeleton.py - run the Python skeleton, or check that any running service honours the
shared operational contract.

Answers "does this service, in whatever language, give operators and probes what they expect?".
Every stack folder here (python, node, dotnet, java, powershell) implements the same three
endpoints. `conform` asserts them against a live base URL, so the same check gates all five stacks
and any service you build from them:

    GET /healthz   200, {"status":"ok"}
    GET /readyz    200 or 503, {"status":"ready|not_ready","checks":[{"name","ok","ms","detail"}]}
                   (status and HTTP code must agree)
    GET /version   200, {"name","version","commit","build_time"} all strings
    every response carries X-Correlation-ID; a supplied one is echoed back unchanged

Usage:
    python service_skeleton.py serve   [--config service.json] [--port N]
    python service_skeleton.py conform --url http://127.0.0.1:8080 [--timeout 5] [--require-ready]

Inputs:
    --config         service config (copy service-skeleton.example.json)
    --url            base URL of a running service
    --require-ready  treat 503 from /readyz as a failure (default: 503 is a valid answer)

Outputs:
    serve   runs python/service.py in this process
    conform one PASS/FAIL line per assertion

Exit codes: 0 all assertions pass, 1 a contract assertion failed, 2 bad input or unreachable.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent


def fetch(url: str, timeout: float, headers: Optional[Dict[str, str]] = None) -> Tuple[int, Dict[str, str], Any]:
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, hdrs, raw = resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        status, hdrs, raw = exc.code, dict(exc.headers), exc.read()
        exc.close()
    try:
        body = json.loads(raw.decode("utf-8"))
    except ValueError:
        body = None
    return status, {k.lower(): v for k, v in hdrs.items()}, body


def conform(base: str, timeout: float = 5.0, require_ready: bool = False) -> List[Tuple[bool, str]]:
    """Return [(passed, description)]. Raises OSError if the service is unreachable."""
    base = base.rstrip("/")
    results: List[Tuple[bool, str]] = []

    def check(ok: bool, what: str) -> None:
        results.append((bool(ok), what))

    cid = "conform-" + uuid.uuid4().hex[:12]
    st, hd, body = fetch(base + "/healthz", timeout, {"X-Correlation-ID": cid})
    check(st == 200, f"/healthz returns 200 (got {st})")
    check(isinstance(body, dict) and body.get("status") == "ok", '/healthz body is {"status":"ok"}')
    check(hd.get("x-correlation-id") == cid, "supplied X-Correlation-ID is echoed")
    check("json" in hd.get("content-type", ""), "/healthz Content-Type is JSON")

    st, hd, body = fetch(base + "/readyz", timeout)
    check(st in ((200,) if require_ready else (200, 503)), f"/readyz returns 200{'' if require_ready else ' or 503'} (got {st})")
    status = body.get("status") if isinstance(body, dict) else None
    check(status in ("ready", "not_ready"), "/readyz status is ready|not_ready")
    check((st == 200) == (status == "ready"), "/readyz HTTP code agrees with status")
    checks = body.get("checks") if isinstance(body, dict) else None
    check(isinstance(checks, list), "/readyz has a checks list")
    for c in checks or []:
        good = isinstance(c, dict) and isinstance(c.get("name"), str) and isinstance(c.get("ok"), bool) \
            and isinstance(c.get("ms"), (int, float)) and isinstance(c.get("detail"), str)
        check(good, f"/readyz check {c.get('name') if isinstance(c, dict) else c!r} has name/ok/ms/detail")
    check(bool(hd.get("x-correlation-id")), "a correlation id is minted when none is supplied")

    st, hd, body = fetch(base + "/version", timeout)
    check(st == 200, f"/version returns 200 (got {st})")
    for k in ("name", "version", "commit", "build_time"):
        check(isinstance(body, dict) and isinstance(body.get(k), str) and body.get(k) != "",
              f"/version.{k} is a non-empty string")
    return results


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--config")
    s.add_argument("--port", type=int)
    c = sub.add_parser("conform")
    c.add_argument("--url", required=True)
    c.add_argument("--timeout", type=float, default=5.0)
    c.add_argument("--require-ready", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "serve":
        sys.path.insert(0, str(HERE / "python"))
        import service  # noqa: E402  (sibling folder, imported on demand)
        fwd = (["--config", args.config] if args.config else []) + \
              (["--port", str(args.port)] if args.port is not None else [])
        return service.main(fwd)
    if not args.url.startswith(("http://", "https://")):
        print("--url must start with http:// or https://", file=sys.stderr)
        return 2
    try:
        results = conform(args.url, args.timeout, args.require_ready)
    except OSError as exc:
        print(f"unreachable: {args.url}: {exc}", file=sys.stderr)
        return 2
    for ok, what in results:
        print(f"{'PASS' if ok else 'FAIL'}  {what}")
    failed = sum(1 for ok, _ in results if not ok)
    print(f"{len(results) - failed}/{len(results)} contract assertions passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
