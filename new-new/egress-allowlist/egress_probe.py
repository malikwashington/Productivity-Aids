#!/usr/bin/env python3
"""egress_probe.py - one egress allowlist: prove it from inside the network, render it as firewall rules.

Answers "can this workload reach exactly what it needs, and nothing else?". One reviewed file
(egress.json) lists each allowed destination with its port, purpose, owner and environments,
plus destinations that MUST be blocked. Then:

    probe   from the runner/VM/container in question: TCP connect (direct or through an HTTP CONNECT
            proxy) and, for TLS entries, a verified handshake with SNI. Allowed destinations must
            connect, and must-deny destinations must not. Writes an evidence JSON, timestamped and
            bound to the sha256 of the allowlist it tested.
    render  the same list as firewall rules: AWS (security-group egress for CIDRs + Network Firewall
            domain allowlist for FQDNs), Azure Firewall policy rule collections, GCP VPC egress
            firewall rules + Cloud NGFW FQDN rules. Terraform JSON (*.tf.json), every identifier a variable.
    list    the allowlist for one env, as a Markdown table, for the review / the evidence pack.

Usage:
    python egress_probe.py probe  --config egress.json --env prod [--out evidence.json] [--timeout 3]
                                  [--proxy http://proxy.example.com:3128] [--ca-file corp-ca.pem] [--label <where>]
    python egress_probe.py render --config egress.json --env prod --vendor aws|azure|gcp [--out rendered/]
    python egress_probe.py list   --config egress.json --env prod

Inputs:
    egress.example.json: entries [{destination, port, protocol, tls, purpose, owner, env}],
    must_deny [{destination, port, purpose}], optional proxy / ca_bundle.
    destination is an FQDN, a leading-wildcard FQDN (*.example.com), an IP or a CIDR.

Outputs:
    probe   evidence JSON (--out, default egress-evidence.json) + one line per check
    render  <out>/<vendor>/egress.tf.json
Exit codes: 0 all checks as expected, 1 an allowed destination unreachable or a must-deny reachable,
            2 bad config.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import ipaddress
import json
import re
import socket
import ssl
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

FQDN = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$|^localhost$", re.I)
REQUIRED = ("destination", "port", "purpose", "owner", "env")


class InputError(Exception):
    pass


# ---------------------------------------------------------------- config
def kind(dest: str) -> str:
    try:
        net = ipaddress.ip_network(dest, strict=False)
        return "ip" if net.num_addresses == 1 and "/" not in dest else "cidr"
    except ValueError:
        pass
    if FQDN.match(dest):
        return "wildcard" if dest.startswith("*.") else "fqdn"
    raise InputError(f"destination {dest!r} is not an FQDN, *.FQDN, IP or CIDR")


def load(path: str) -> Tuple[Dict[str, Any], str]:
    try:
        raw = Path(path).read_bytes()
        cfg = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise InputError(f"{path}: {exc}")
    for i, e in enumerate(cfg.get("entries") or []):
        missing = [k for k in REQUIRED if e.get(k) in (None, "", [])]
        if missing:
            raise InputError(f"entries[{i}] ({e.get('destination')}) is missing {missing}")
        validate_entry(e, f"entries[{i}]")
        if kind(str(e["destination"])) == "cidr" and ipaddress.ip_network(e["destination"], strict=False).prefixlen == 0:
            raise InputError(f"entries[{i}]: {e['destination']} is the whole internet; that is not an allowlist")
    for i, e in enumerate(cfg.get("must_deny") or []):
        if not e.get("destination") or not e.get("port"):
            raise InputError(f"must_deny[{i}] needs destination and port")
        validate_entry(e, f"must_deny[{i}]")
    if not cfg.get("entries"):
        raise InputError("no entries")
    return cfg, hashlib.sha256(raw).hexdigest()


def validate_entry(e: Dict[str, Any], where: str) -> None:
    kind(str(e["destination"]))
    port = e["port"]
    if not isinstance(port, int) or not 0 < port < 65536:
        raise InputError(f"{where}: port {port!r} must be an integer 1-65535")
    if str(e.get("protocol", "tcp")).lower() not in ("tcp", "udp"):
        raise InputError(f"{where}: protocol must be tcp or udp")


def for_env(entries: List[Dict[str, Any]], env: str) -> List[Dict[str, Any]]:
    out = []
    for e in entries:
        envs = e.get("env", "*")
        envs = [envs] if isinstance(envs, str) else envs
        if "*" in envs or env in envs:
            out.append(e)
    return out


# ---------------------------------------------------------------- probe
def _connect(host: str, port: int, timeout: float, proxy: Optional[Tuple[str, int]]) -> socket.socket:
    if not proxy:
        return socket.create_connection((host, port), timeout=timeout)
    sock = socket.create_connection(proxy, timeout=timeout)
    try:
        sock.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 8192:
            chunk = sock.recv(1024)
            if not chunk:
                break
            buf += chunk
        status = buf.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        parts = status.split()
        if len(parts) < 2 or parts[1] != "200":
            raise ConnectionRefusedError(f"proxy answered {status or 'nothing'!r}")
        return sock
    except BaseException:
        sock.close()
        raise


def probe_one(host: str, port: int, tls: bool, timeout: float, proxy=None, ca_file=None) -> Dict[str, Any]:
    """Return {tcp, tls_ok, detail, ms}. `tcp` true means egress was NOT blocked."""
    t0 = time.monotonic()
    res: Dict[str, Any] = {"tcp": False, "tls_ok": None, "detail": ""}
    try:
        sock = _connect(host, port, timeout, proxy)
    except socket.gaierror as exc:
        res["detail"] = f"dns: {exc.strerror or exc}"
    except ConnectionRefusedError as exc:
        res["detail"] = f"refused: {exc}" if str(exc) else "refused"
    except (socket.timeout, TimeoutError):
        res["detail"] = "timeout"
    except OSError as exc:
        res["detail"] = f"error: {exc.strerror or exc}"
    else:
        res["tcp"] = True
        with sock:
            if tls:
                ctx = ssl.create_default_context(cafile=ca_file)
                ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                try:
                    with ctx.wrap_socket(sock, server_hostname=host) as ss:
                        cert = ss.getpeercert() or {}
                        res.update(tls_ok=True, tls_version=ss.version(), cert_not_after=cert.get("notAfter"),
                                   cert_issuer=_issuer(cert))
                        res["detail"] = f"tls ok ({ss.version()})"
                except (ssl.SSLError, OSError) as exc:
                    res["tls_ok"] = False
                    res["detail"] = f"tcp ok, tls failed: {getattr(exc, 'reason', None) or exc}"
            else:
                res["detail"] = "tcp ok"
    res["ms"] = round((time.monotonic() - t0) * 1000)
    return res


def _issuer(cert: Dict[str, Any]) -> str:
    parts = [f"{k}={v}" for rdn in cert.get("issuer", ()) for k, v in rdn if k in ("organizationName", "commonName")]
    return ", ".join(parts)


def parse_proxy(url: Optional[str]) -> Optional[Tuple[str, int]]:
    if not url:
        return None
    u = urlparse(url if "://" in url else f"http://{url}")
    if u.username or u.password:
        raise InputError("proxy credentials do not belong in config; use an authenticated-by-network proxy or a secret reference")
    if not u.hostname or not u.port:
        raise InputError(f"proxy {url!r} needs host:port")
    return u.hostname, u.port


def probe_host(dest: str) -> str:
    return "probe-check." + dest[2:] if dest.startswith("*.") else dest


def run_probe(cfg, digest, env, timeout, proxy_url=None, ca_file=None, label=None) -> Dict[str, Any]:
    proxy = parse_proxy(proxy_url or (cfg.get("proxy") or {}).get("url"))
    ca = ca_file or cfg.get("ca_bundle")
    results = []
    for e in for_env(cfg["entries"], env):
        if str(e.get("protocol", "tcp")).lower() == "udp" or kind(e["destination"]) == "cidr":
            results.append({"kind": "allow", "destination": e["destination"], "port": e["port"],
                            "status": "skipped", "detail": "udp/CIDR entries are not probe-able by TCP connect"})
            continue
        host = e.get("probe_host") or probe_host(e["destination"])
        r = probe_one(host, e["port"], bool(e.get("tls", e["port"] == 443)), timeout, proxy, ca)
        ok = r["tcp"] and r["tls_ok"] is not False
        results.append({"kind": "allow", "destination": e["destination"], "probe_host": host, "port": e["port"],
                        "purpose": e["purpose"], "owner": e["owner"], "status": "pass" if ok else "fail", **r})
    for e in for_env(cfg.get("must_deny") or [], env):
        host = e.get("probe_host") or probe_host(e["destination"])
        r = probe_one(host, e["port"], False, timeout, proxy, ca)
        results.append({"kind": "deny", "destination": e["destination"], "probe_host": host, "port": e["port"],
                        "purpose": e.get("purpose", ""), "status": "fail" if r["tcp"] else "pass", **r})
    return {"tool": "egress-probe", "taken_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "env": env, "label": label or "", "allowlist_sha256": digest, "via_proxy": bool(proxy),
            "summary": {s: sum(1 for r in results if r["status"] == s) for s in ("pass", "fail", "skipped")},
            "results": results}


# ---------------------------------------------------------------- render
def _name(e: Dict[str, Any], i: int) -> str:
    return re.sub(r"[^a-z0-9]+", "-", f"{i:03d}-{e['destination']}-{e['port']}".lower()).strip("-")[:60]


def _key(e: Dict[str, Any], i: int) -> str:
    """Terraform resource names must start with a letter."""
    return "allow_" + _name(e, i).replace("-", "_")


def render_aws(entries) -> Dict[str, Any]:
    res: Dict[str, Any] = {}
    cidr = [(i, e) for i, e in enumerate(entries) if kind(e["destination"]) in ("ip", "cidr")]
    fqdn = [(i, e) for i, e in enumerate(entries) if kind(e["destination"]) in ("fqdn", "wildcard")]
    for i, e in cidr:
        net = str(ipaddress.ip_network(e["destination"], strict=False))
        rule = {"security_group_id": "${var.security_group_id}", "ip_protocol": str(e.get("protocol", "tcp")).lower(),
                "from_port": e["port"], "to_port": e["port"], "description": e["purpose"][:255],
                "tags": {"owner": e["owner"], "purpose": e["purpose"][:255]}}
        rule["cidr_ipv6" if ":" in net else "cidr_ipv4"] = net
        res.setdefault("aws_vpc_security_group_egress_rule", {})[_key(e, i)] = rule
    if fqdn:
        targets = sorted({("." + e["destination"][2:]) if e["destination"].startswith("*.") else e["destination"]
                          for _, e in fqdn})
        res["aws_networkfirewall_rule_group"] = {"egress_domains": {
            "name": "${var.name_prefix}-egress-domains", "type": "STATEFUL", "capacity": "${var.rule_group_capacity}",
            "description": "Generated by egress_probe.py render - edit egress.json, not this file",
            "rule_group": {"rules_source": {"rules_source_list": {
                "generated_rules_type": "ALLOWLIST", "target_types": ["TLS_SNI", "HTTP_HOST"], "targets": targets}}}}}
    return {"variable": {"security_group_id": {"type": "string"}, "name_prefix": {"type": "string"},
                         "rule_group_capacity": {"type": "number", "default": 100}},
            "resource": res}


def render_azure(entries) -> Dict[str, Any]:
    app, net = [], []
    for i, e in enumerate(entries):
        k = kind(e["destination"])
        if k in ("fqdn", "wildcard"):
            app.append({"name": _name(e, i), "description": e["purpose"][:140],
                        "source_addresses": "${var.source_addresses}", "destination_fqdns": [e["destination"]],
                        "protocols": [{"type": "Https" if e.get("tls", e["port"] == 443) else "Http", "port": e["port"]}]})
        else:
            net.append({"name": _name(e, i), "description": e["purpose"][:140],
                        "protocols": [str(e.get("protocol", "tcp")).upper()],
                        "source_addresses": "${var.source_addresses}",
                        "destination_addresses": [str(ipaddress.ip_network(e["destination"], strict=False))],
                        "destination_ports": [str(e["port"])]})
    rcg: Dict[str, Any] = {"name": "${var.name_prefix}-egress", "firewall_policy_id": "${var.firewall_policy_id}",
                           "priority": "${var.priority}"}
    if app:
        rcg["application_rule_collection"] = [{"name": "egress-fqdn", "priority": 100, "action": "Allow", "rule": app}]
    if net:
        rcg["network_rule_collection"] = [{"name": "egress-ip", "priority": 200, "action": "Allow", "rule": net}]
    return {"variable": {"firewall_policy_id": {"type": "string"}, "name_prefix": {"type": "string"},
                         "priority": {"type": "number", "default": 500},
                         "source_addresses": {"type": "list(string)"}},
            "resource": {"azurerm_firewall_policy_rule_collection_group": {"egress": rcg}}}


def render_gcp(entries) -> Dict[str, Any]:
    fw, pol, warnings = {}, {}, []
    for i, e in enumerate(entries):
        k = kind(e["destination"])
        proto = str(e.get("protocol", "tcp")).lower()
        n = _name(e, i)
        if k in ("ip", "cidr"):
            fw[_key(e, i)] = {
                "name": "${var.name_prefix}-eg-" + n[:40], "network": "${var.network}", "direction": "EGRESS",
                "priority": 1000, "destination_ranges": [str(ipaddress.ip_network(e["destination"], strict=False))],
                "target_tags": "${var.target_tags}", "description": e["purpose"][:2048],
                "allow": [{"protocol": proto, "ports": [str(e["port"])]}]}
        elif k == "fqdn":
            pol[_key(e, i)] = {
                "firewall_policy": "${var.firewall_policy}", "priority": 1000 + i, "direction": "EGRESS",
                "action": "allow", "description": e["purpose"][:1024],
                "match": {"dest_fqdns": [e["destination"]], "layer4_configs": [{"ip_protocol": proto, "ports": [str(e["port"])]}]}}
        else:
            warnings.append(f"{e['destination']}: FQDN firewall rules do not take wildcards; list hosts or use the proxy")
    fw["deny_all_egress"] = {"name": "${var.name_prefix}-eg-deny-all", "network": "${var.network}", "direction": "EGRESS",
                             "priority": 65000, "destination_ranges": ["0.0.0.0/0"], "deny": [{"protocol": "all"}],
                             "description": "Default deny; everything allowed is listed above this"}
    resource: Dict[str, Any] = {"google_compute_firewall": fw}
    if pol:
        resource["google_compute_network_firewall_policy_rule"] = pol
    doc = {"variable": {"network": {"type": "string"}, "name_prefix": {"type": "string"},
                        "firewall_policy": {"type": "string"}, "target_tags": {"type": "list(string)"}},
           "resource": resource}
    if warnings:
        doc["//"] = warnings
    return doc


RENDERERS = {"aws": render_aws, "azure": render_azure, "gcp": render_gcp}


def to_markdown(cfg, env) -> str:
    rows = ["| Destination | Port | Purpose | Owner | Env |", "|---|---|---|---|---|"]
    for e in for_env(cfg["entries"], env):
        envs = e["env"] if isinstance(e["env"], str) else ", ".join(e["env"])
        rows.append(f"| `{e['destination']}` | {e['port']} | {e['purpose']} | {e['owner']} | {envs} |")
    deny = for_env(cfg.get("must_deny") or [], env)
    if deny:
        rows += ["", "Must be blocked:", "", "| Destination | Port | Why |", "|---|---|---|"]
        rows += [f"| `{e['destination']}` | {e['port']} | {e.get('purpose', '')} |" for e in deny]
    return "\n".join(rows) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Egress allowlist: probe and render.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("probe", "render", "list"):
        p = sub.add_parser(name)
        p.add_argument("--config", required=True)
        p.add_argument("--env", required=True)
        if name == "probe":
            p.add_argument("--out", default="egress-evidence.json")
            p.add_argument("--timeout", type=float, default=3.0)
            p.add_argument("--proxy")
            p.add_argument("--ca-file")
            p.add_argument("--label")
        if name == "render":
            p.add_argument("--vendor", choices=sorted(RENDERERS), required=True)
            p.add_argument("--out", default="rendered")
    a = ap.parse_args(argv)
    try:
        cfg, digest = load(a.config)
        if a.cmd == "list":
            print(to_markdown(cfg, a.env), end="")
            return 0
        if a.cmd == "render":
            doc = RENDERERS[a.vendor](for_env(cfg["entries"], a.env))
            out = Path(a.out) / a.vendor / "egress.tf.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
            print(f"wrote {out}")
            for w in doc.get("//", []):
                print(f"warning: {w}", file=sys.stderr)
            return 0
        ev = run_probe(cfg, digest, a.env, a.timeout, a.proxy, a.ca_file, a.label)
    except InputError as exc:
        print(f"egress_probe: {exc}", file=sys.stderr)
        return 2
    Path(a.out).write_text(json.dumps(ev, indent=2) + "\n", encoding="utf-8")
    for r in ev["results"]:
        print(f"{r['status'].upper():<8} {r['kind']:<5} {r['destination']}:{r['port']}  {r['detail']}")
    print(f"{ev['summary']} -> {a.out}")
    return 1 if ev["summary"]["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
