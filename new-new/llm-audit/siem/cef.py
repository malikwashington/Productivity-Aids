#!/usr/bin/env python3
"""siem/cef.py - format llm-audit records as CEF lines, optionally wrapped in RFC 5424 syslog.

Answers "how do I get the model-call trail into the SIEM without installing a forwarder agent?".
Reads the audit log, writes one line per record to stdout (pipe it to your approved shipper, or
`logger`), never opens a socket itself.

Usage:
    python siem/cef.py --log audit/llm.jsonl [--syslog --host <hostname> --app llm-audit]
                       [--vendor <vendor>] [--since-seq N]

CEF header:  CEF:0|<vendor>|llm-audit|0.1.0|llm.call|LLM call|<severity>|<extensions>
Severity:    3 normal; 6 when the record carries tool calls; 8 when it carries an approval_ref
             (something irreversible was approved). agent-loop's pre-dispatch records (kind approval
             or dispatch, written just before a tool runs) are severity 5, event tool.cleared "Tool
             cleared to run", so an approved call is one severity-8 event: its kind tool record.
Extensions:  rt, suser (actor), act (purpose), cs1 provider, cs2 model, cs3 prompt_sha256,
             cs4 sha256, cn1 seq, cn2 input tokens, cn3 output tokens, cfp1 cost, cs5 tools,
             cs6 approval_ref, cat the record kind when it has one (agent-loop: model, approval,
             dispatch, tool), so the record written before a tool runs is told from the one after.
Exit codes: 0 ok, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def esc_header(v) -> str:
    return str(v).replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def esc_ext(v) -> str:
    return (str(v).replace("\\", "\\\\").replace("=", "\\=").replace("\r", "\\r").replace("\n", "\\n"))


PRE_DISPATCH_KINDS = ("approval", "dispatch")


def severity(rec: dict) -> int:
    if record_kind(rec) in PRE_DISPATCH_KINDS:
        return 5
    if rec.get("approval_ref"):
        return 8
    if rec.get("tool_calls"):
        return 6
    return 3


def record_kind(rec: dict):
    """Top level (agent-loop's fallback writer) or under extra (llm-audit's AuditLog), else None."""
    if "kind" in rec:
        return rec.get("kind")
    extra = rec.get("extra")
    return extra.get("kind") if isinstance(extra, dict) else None


def format_cef(rec: dict, vendor: str = "<vendor>", product: str = "llm-audit", version: str = "0.1.0") -> str:
    t = rec.get("tokens") or {}
    ext = [("rt", rec.get("ts")), ("cat", record_kind(rec)), ("suser", rec.get("actor")), ("act", rec.get("purpose")),
           ("cs1Label", "provider"), ("cs1", rec.get("provider")),
           ("cs2Label", "model"), ("cs2", rec.get("model")),
           ("cs3Label", "prompt_sha256"), ("cs3", rec.get("prompt_sha256")),
           ("cs4Label", "record_sha256"), ("cs4", rec.get("sha256")),
           ("cn1Label", "seq"), ("cn1", rec.get("seq")),
           ("cn2Label", "input_tokens"), ("cn2", t.get("input_tokens")),
           ("cn3Label", "output_tokens"), ("cn3", t.get("output_tokens")),
           ("cfp1Label", "cost_usd"), ("cfp1", rec.get("cost")),
           ("cs5Label", "tools"), ("cs5", ",".join(str(x) for x in rec.get("tool_calls") or [])),
           ("cs6Label", "approval_ref"), ("cs6", rec.get("approval_ref"))]
    body = " ".join(f"{k}={esc_ext(v)}" for k, v in ext if v not in (None, ""))
    event, name = (("tool.cleared", "Tool cleared to run") if record_kind(rec) in PRE_DISPATCH_KINDS
                   else ("llm.call", "LLM call"))
    return "|".join(["CEF:0", esc_header(vendor), esc_header(product), esc_header(version),
                     event, name, str(severity(rec)), body])


def format_syslog(rec: dict, host: str = "-", app: str = "llm-audit", **kw) -> str:
    """RFC 5424: <PRI>1 TIMESTAMP HOST APP PROCID MSGID SD MSG. Facility 13 (log audit)."""
    pri = 13 * 8 + {3: 6, 5: 5, 6: 5, 8: 4}[severity(rec)]
    msgid = "tool.cleared" if record_kind(rec) in PRE_DISPATCH_KINDS else "llm.call"
    return f"<{pri}>1 {rec.get('ts') or '-'} {host} {app} - {msgid} - {format_cef(rec, **kw)}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--syslog", action="store_true")
    ap.add_argument("--host", default="-")
    ap.add_argument("--app", default="llm-audit")
    ap.add_argument("--vendor", default="<vendor>")
    ap.add_argument("--since-seq", type=int, default=0)
    a = ap.parse_args(argv)
    p = Path(a.log)
    if not p.is_file():
        print(f"error: no log at {p}", file=sys.stderr)
        return 2
    for raw in p.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        rec = json.loads(raw)
        if int(rec.get("seq") or 0) <= a.since_seq:
            continue
        print(format_syslog(rec, a.host, a.app, vendor=a.vendor) if a.syslog else format_cef(rec, vendor=a.vendor))
    return 0


if __name__ == "__main__":
    sys.exit(main())
