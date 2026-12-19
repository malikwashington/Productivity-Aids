#!/usr/bin/env python3
"""normalize_azure.py - turn Azure CLI JSON exports into the segregation-check inventory.

Answers "what does Azure say the boundaries actually are?" in the vendor-neutral inventory format.
The "account" in the model is the subscription id. Run azure/commands.md (read-only), then:

    python azure/normalize_azure.py --in export/azure --out inventory.azure.json

Export layout (<sub> is the subscription id):
    subscriptions.json               az account list --all
    <sub>/role-assignments.json      az role assignment list --all --include-inherited --subscription <sub>
    <sub>/vnets.json                 az network vnet list --subscription <sub>        (peerings are inside)
    <sub>/private-endpoints.json     az network private-endpoint list --subscription <sub>
    <sub>/resources.json             az resource list --subscription <sub>

Network ids are full, lower-cased ARM ids (/subscriptions/.../virtualNetworks/<name>); use the same
form in the model's cell "networks". Guest users (#EXT#) are marked foreign. A management-group or
root-scope assignment is expanded to every exported subscription, because it reaches all of them.

Exit codes: 0 written, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SUB = re.compile(r"(?i)^/subscriptions/([0-9a-f-]{36})")


def load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit(f"error: {p} is not valid JSON: {e}")


def sub_of(arm_id: str) -> str:
    m = SUB.match(arm_id or "")
    return m.group(1).lower() if m else ""


def level_of(role: str) -> str:
    r = role.lower()
    if r in ("owner", "user access administrator", "role based access control administrator") or \
            r.endswith(" owner") or "administrator" in r:
        return "admin"
    if "reader" in r and "contributor" not in r:
        return "read"
    return "write"


def normalise(root: Path) -> dict:
    inv = {"generated_by": "segregation-check/azure/normalize_azure.py", "accounts": [], "principals": [],
           "resource_policies": [], "network_edges": [], "networks": [], "data_movements": [],
           "kms_keys": [], "resources": []}
    subs = []
    sf = root / "subscriptions.json"
    if sf.exists():
        subs = [s["id"].lower() for s in load(sf) if s.get("state", "Enabled") == "Enabled"]
    folders = sorted(d.name.lower() for d in root.iterdir() if d.is_dir() and re.fullmatch(r"[0-9a-fA-F-]{36}", d.name))
    for s in folders:
        if s not in subs:
            subs.append(s)
    inv["accounts"] = [{"id": s, "provider": "azure"} for s in subs]

    principals = {}
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        ra = d / "role-assignments.json"
        if ra.exists():
            for a in load(ra):
                pid = a.get("principalName") or a.get("principalId")
                ptype = a.get("principalType", "")
                scope = a.get("scope", "")
                targets = [sub_of(scope)] if sub_of(scope) else subs     # MG / root scope reaches all
                pr = principals.setdefault(pid, {
                    "id": pid, "type": "service" if ptype in ("ServicePrincipal", "MSI") else "human",
                    "account": "external" if "#EXT#" in str(pid) or ptype == "ForeignGroup" else "",
                    "grants": []})
                for t in targets:
                    g = {"account": t, "level": level_of(a.get("roleDefinitionName", "")),
                         "via": f"{a.get('roleDefinitionName')} @ {scope}"}
                    if g not in pr["grants"]:
                        pr["grants"].append(g)
        vf = d / "vnets.json"
        if vf.exists():
            for v in load(vf):
                vid = v.get("id", "").lower()
                inv["networks"].append({"id": vid, "account": sub_of(vid), "tags": v.get("tags") or {}})
                for p in v.get("virtualNetworkPeerings") or []:
                    if p.get("peeringState") != "Connected":
                        continue
                    rid = ((p.get("remoteVirtualNetwork") or {}).get("id") or "").lower()
                    inv["network_edges"].append({
                        "id": p.get("name"), "type": "peering",
                        "a": {"network": vid, "account": sub_of(vid)},
                        "b": {"network": rid, "account": sub_of(rid)}})
        pf = d / "private-endpoints.json"
        if pf.exists():
            for pe in load(pf):
                subnet = ((pe.get("subnet") or {}).get("id") or "").lower()
                vnet = subnet.split("/subnets/")[0]
                conns = (pe.get("privateLinkServiceConnections") or []) + \
                        (pe.get("manualPrivateLinkServiceConnections") or [])
                for c in conns:
                    state = ((c.get("privateLinkServiceConnectionState") or {}).get("status") or "")
                    if state != "Approved":
                        continue
                    target = (c.get("privateLinkServiceId") or "").lower()
                    inv["network_edges"].append({
                        "id": pe.get("name"), "type": "private_endpoint",
                        "a": {"network": vnet, "account": sub_of(vnet)},
                        "b": {"network": target, "account": sub_of(target)}})
        rf = d / "resources.json"
        if rf.exists():
            for r in load(rf):
                rid = r.get("id", "")
                inv["resources"].append({"id": rid.lower(), "account": sub_of(rid), "type": r.get("type", ""),
                                         "tags": r.get("tags") or {}})
    inv["principals"] = list(principals.values())
    return inv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Normalise Azure CLI exports into a segregation inventory.")
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    root = Path(a.src)
    if not root.is_dir():
        print(f"error: {root} is not a folder", file=sys.stderr)
        return 2
    inv = normalise(root)
    Path(a.out).write_text(json.dumps(inv, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {a.out}: " + ", ".join(f"{k}={len(v)}" for k, v in inv.items() if isinstance(v, list)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
