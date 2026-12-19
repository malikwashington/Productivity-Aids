#!/usr/bin/env python3
"""mcp_probe.py - contract-test any stdio MCP server: handshake, list tools, run expected calls.

Answers "does this MCP server still speak the protocol and return what its callers rely on?". It
launches the server as a subprocess, performs initialize / notifications/initialized / ping /
tools/list, then replays calls.jsonl and compares each response with its expectation. It knows nothing
about mcp_stdio.py internals, so it tests any stdio MCP server (and doubles as a CI gate).

Usage:
    python mcp_probe.py --calls calls.jsonl [--expect-tools a,b] [--protocol 2025-06-18]
                        [--timeout 15] [--junit probe.xml] -- <server argv ...>
    e.g. python mcp_probe.py --calls calls.example.jsonl -- python mcp_stdio.py serve --config mcp-stdio.example.json

Inputs:
    --calls          JSONL, one case per line:
                       {"id": "echo", "tool": "<name>", "arguments": {...},
                        "expect": {"isError": false, "contains": ["..."], "not_contains": ["..."],
                                   "equals": "exact text"}}
                       {"id": "bad", "tool": "<name>", "arguments": {}, "expect": {"error_code": -32602}}
                       {"id": "res", "method": "resources/read", "params": {"uri": "..."},
                        "expect": {"contains": ["..."]}}          # raw method; matched on result JSON
    --expect-tools   comma list of tool names that must appear in tools/list
    --protocol       protocolVersion to request (default 2025-06-18); the reply must be a pinned version
    --timeout        seconds to wait for each response
    --junit          also write a JUnit XML report

Outputs:
    stdout           PASS/FAIL per check, then a summary line
    --junit file     one testcase per check

Exit codes: 0 every check passed, 1 a mismatch or handshake failure, 2 bad input (calls file, argv).
"""
from __future__ import annotations

import argparse
import json
import queue
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

PINNED = ("2025-06-18", "2025-03-26")


class Probe:
    def __init__(self, argv: List[str], timeout: float):
        self.timeout = timeout
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE)
        self.lines: "queue.Queue[Optional[bytes]]" = queue.Queue()
        self.stderr_tail: List[str] = []
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()
        self.next_id = 0

    def _read_out(self) -> None:
        assert self.proc.stdout
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _read_err(self) -> None:
        assert self.proc.stderr
        for line in self.proc.stderr:
            self.stderr_tail = (self.stderr_tail + [line.decode("utf-8", "replace").rstrip()])[-20:]

    def send(self, msg: dict) -> None:
        assert self.proc.stdin
        self.proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def request(self, method: str, params: Optional[dict] = None) -> dict:
        self.next_id += 1
        rid = self.next_id
        msg: Dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        deadline = time.monotonic() + self.timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"no response to {method} within {self.timeout}s")
            try:
                line = self.lines.get(timeout=left)
            except queue.Empty:
                continue
            if line is None:
                raise EOFError(f"server closed stdout while waiting for {method}")
            try:
                resp = json.loads(line)
            except ValueError:
                raise ValueError(f"server wrote non-JSON to stdout: {line[:200]!r}")
            if isinstance(resp, dict) and resp.get("id") == rid:
                return resp
            # a notification or server->client request: ignore and keep waiting

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


def result_text(result: Any) -> str:
    if isinstance(result, dict) and isinstance(result.get("content"), list):
        return "\n".join(str(c.get("text", "")) for c in result["content"] if isinstance(c, dict))
    return json.dumps(result, sort_keys=True)


def check_case(case: dict, resp: dict) -> Optional[str]:
    """Return None when the response meets the expectation, else the reason."""
    exp = case.get("expect", {})
    if "error_code" in exp:
        got = (resp.get("error") or {}).get("code")
        return None if got == exp["error_code"] else f"expected error {exp['error_code']}, got {got or 'result'}"
    if "error" in resp:
        return f"unexpected error {resp['error'].get('code')}: {resp['error'].get('message')}"
    result = resp.get("result")
    text = result_text(result)
    if "isError" in exp and bool((result or {}).get("isError")) != bool(exp["isError"]):
        return f"isError expected {exp['isError']}, got {(result or {}).get('isError')}: {text[:200]}"
    for s in exp.get("contains", []):
        if s not in text:
            return f"missing {s!r} in: {text[:200]}"
    for s in exp.get("not_contains", []):
        if s in text:
            return f"unexpected {s!r} present"
    if "equals" in exp and text.strip() != str(exp["equals"]).strip():
        return f"expected {exp['equals']!r}, got {text[:200]!r}"
    return None


def load_cases(path: str) -> List[dict]:
    cases = []
    with open(path, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line or line.startswith("//"):
                continue
            c = json.loads(line)
            if not isinstance(c, dict) or not ("tool" in c or "method" in c):
                raise ValueError(f"line {n}: needs 'tool' or 'method'")
            c.setdefault("id", f"case-{n}")
            cases.append(c)
    return cases


def write_junit(path: str, results: List[Tuple[str, Optional[str]]]) -> None:
    fails = sum(1 for _, r in results if r)
    parts = [f'<?xml version="1.0" encoding="UTF-8"?>\n<testsuite name="mcp-probe" tests="{len(results)}" '
             f'failures="{fails}">']
    for name, reason in results:
        parts.append(f'  <testcase classname="mcp-probe" name="{escape(name, {chr(34): "&quot;"})}">')
        if reason:
            parts.append(f'    <failure message="{escape(reason[:500], {chr(34): "&quot;"})}"/>')
        parts.append("  </testcase>")
    parts.append("</testsuite>\n")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts))


def run(argv_server: List[str], cases: List[dict], expect_tools: List[str], protocol: str,
        timeout: float) -> List[Tuple[str, Optional[str]]]:
    results: List[Tuple[str, Optional[str]]] = []
    probe = Probe(argv_server, timeout)
    try:
        init = probe.request("initialize", {"protocolVersion": protocol, "capabilities": {},
                                            "clientInfo": {"name": "mcp-probe", "version": "0.1.0"}})
        ver = (init.get("result") or {}).get("protocolVersion")
        results.append(("handshake:initialize", None if ver in PINNED else f"protocolVersion {ver!r} not pinned"))
        probe.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        ping = probe.request("ping")
        results.append(("handshake:ping", None if ping.get("result") == {} else f"ping returned {ping}"))
        listed = probe.request("tools/list")
        tools = [t.get("name") for t in (listed.get("result") or {}).get("tools", [])]
        results.append(("tools/list", None if "result" in listed else f"tools/list failed: {listed.get('error')}"))
        for name in expect_tools:
            results.append((f"tool-present:{name}", None if name in tools else f"{name} not in {tools}"))
        for c in cases:
            if "tool" in c:
                resp = probe.request("tools/call", {"name": c["tool"], "arguments": c.get("arguments", {})})
            else:
                resp = probe.request(c["method"], c.get("params"))
            results.append((str(c["id"]), check_case(c, resp)))
    except (TimeoutError, EOFError, ValueError, OSError) as e:
        tail = "; ".join(probe.stderr_tail[-3:])
        results.append(("transport", f"{e}{' | stderr: ' + tail if tail else ''}"))
    finally:
        probe.close()
    return results


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--" not in argv:
        print("usage: mcp_probe.py [options] -- <server argv ...>", file=sys.stderr)
        return 2
    i = argv.index("--")
    own, server = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description="MCP stdio contract probe")
    ap.add_argument("--calls")
    ap.add_argument("--expect-tools", default="")
    ap.add_argument("--protocol", default=PINNED[0])
    ap.add_argument("--timeout", type=float, default=15.0)
    ap.add_argument("--junit")
    a = ap.parse_args(own)
    if not server:
        print("no server argv after --", file=sys.stderr)
        return 2
    try:
        cases = load_cases(a.calls) if a.calls else []
    except (OSError, ValueError) as e:
        print(f"bad calls file: {e}", file=sys.stderr)
        return 2
    try:
        results = run(server, cases, [t for t in a.expect_tools.split(",") if t], a.protocol, a.timeout)
    except OSError as e:
        print(f"could not start server: {e}", file=sys.stderr)
        return 2
    for name, reason in results:
        print(f"{'PASS' if reason is None else 'FAIL'}  {name}{'' if reason is None else '  ' + reason}")
    fails = sum(1 for _, r in results if r)
    print(f"{len(results) - fails}/{len(results)} checks passed")
    if a.junit:
        write_junit(a.junit, results)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
