#!/usr/bin/env python3
"""normalize_gcp.py - turn gcloud JSON exports into the segregation-check inventory.

Answers "what does GCP say the boundaries actually are?" in the vendor-neutral inventory format.
The "account" in the model is the project id. Run gcp/commands.md (read-only), then:

    python gcp/normalize_gcp.py --in export/gcp --out inventory.gcp.json [--org-domain example.com]

Export layout:
    projects.json                         gcloud projects list --format=json
    iam-policies.json                     gcloud asset search-all-iam-policies --scope=organizations/<org> --format=json
    <project>/network-peerings.json       gcloud compute networks peerings list --project <project> --format=json
    <project>/shared-vpc-associated.json  gcloud compute shared-vpc associated-projects list <project> --format=json
                                          (only for shared VPC host projects)

Project-level bindings become principal grants; folder / organization bindings are expanded to
every exported project (they reach all of them). Bindings on other resources (buckets, datasets...)
become resource policies. With --org-domain, user:/group: members outside that domain are foreign.

Exit codes: 0 written, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SA_HOME = re.compile(r"@([a-z][a-z0-9-]{4,28}[a-z0-9])\.iam\.gserviceaccount\.com$")
SA_NUM = re.compile(r"^(?:serviceAccount:)?(\d+)-compute@developer\.gserviceaccount\.com$")
SERVICE_AGENT = re.compile(r"(@gcp-sa-[\w-]+\.iam\.gserviceaccount\.com|@cloudservices\.gserviceaccount\.com|"
                           r"^serviceAccount:service-\d+@)")
CONTAINER = {"cloudresourcemanager.googleapis.com/Project", "cloudresourcemanager.googleapis.com/Folder",
             "cloudresourcemanager.googleapis.com/Organization"}


def load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit(f"error: {p} is not valid JSON: {e}")


def level_of(role: str) -> str:
    r = role.lower()
    if r == "roles/owner" or "admin" in r:
        return "admin"
    if r == "roles/viewer" or r.endswith("viewer") or r.endswith("reader") or r.endswith("browser"):
        return "read"
    return "write"


def member_info(member: str, num_to_id: dict, org_domain: str):
    """Return (type, home_project_or_marker, is_service_agent)."""
    if SERVICE_AGENT.search(member):
        return "service", "", True
    if member.startswith("serviceAccount:"):
        m = SA_HOME.search(member)
        if m:
            return "service", m.group(1), False
        n = SA_NUM.match(member)
        if n:
            return "service", num_to_id.get(n.group(1), "external"), False
        return "service", "external", False
    if member.startswith(("user:", "group:")):
        domain = member.rsplit("@", 1)[-1].lower()
        if org_domain and domain != org_domain.lower():
            return "human", "external", False
        return "human", "", False
    return "service", "", False


def network_id(url_or_path: str) -> str:
    m = re.search(r"projects/([^/]+)/global/networks/([^/]+)", url_or_path or "")
    return f"projects/{m.group(1)}/global/networks/{m.group(2)}" if m else url_or_path


def normalise(root: Path, org_domain: str = "") -> dict:
    inv = {"generated_by": "segregation-check/gcp/normalize_gcp.py", "accounts": [], "principals": [],
           "resource_policies": [], "network_edges": [], "networks": [], "data_movements": [],
           "kms_keys": [], "resources": []}
    num_to_id, projects = {}, []
    pf = root / "projects.json"
    if pf.exists():
        for p in load(pf):
            if p.get("lifecycleState", "ACTIVE") != "ACTIVE":
                continue
            projects.append(p["projectId"])
            num_to_id[str(p.get("projectNumber", ""))] = p["projectId"]
    for d in sorted(x.name for x in root.iterdir() if x.is_dir()):
        if d not in projects:
            projects.append(d)
    inv["accounts"] = [{"id": p, "provider": "gcp"} for p in projects]

    principals = {}
    ip = root / "iam-policies.json"
    for item in (load(ip) if ip.exists() else []):
        resource, atype = item.get("resource", ""), item.get("assetType", "")
        proj = num_to_id.get(str(item.get("project", "")).split("/")[-1], "")
        if atype == "cloudresourcemanager.googleapis.com/Project":
            proj = resource.rsplit("/", 1)[-1] if not proj else proj
        for b in (item.get("policy") or {}).get("bindings", []):
            role = b.get("role", "")
            cond = b.get("condition") or {}
            for member in b.get("members", []):
                ptype, home, agent = member_info(member, num_to_id, org_domain)
                if atype in CONTAINER:
                    if agent or member in ("allUsers", "allAuthenticatedUsers"):
                        continue
                    targets = [proj] if atype.endswith("/Project") else projects
                    pr = principals.setdefault(member, {"id": member, "type": ptype, "account": home, "grants": []})
                    for t in targets:
                        g = {"account": t, "level": level_of(role), "via": f"{role} @ {resource}"}
                        if g not in pr["grants"]:
                            pr["grants"].append(g)
                else:
                    inv["resource_policies"].append({
                        "resource": resource, "owner_account": proj, "kind": atype,
                        "grants": [{"principal": member, "principal_account": home, "service": agent,
                                    "conditions": cond, "role": role}]})
    inv["principals"] = list(principals.values())

    for d in sorted(x for x in root.iterdir() if x.is_dir()):
        pe = d / "network-peerings.json"
        if pe.exists():
            for net in load(pe):
                src = f"projects/{d.name}/global/networks/{net.get('name')}"
                for p in net.get("peerings") or []:
                    if p.get("state") != "ACTIVE":
                        continue
                    dst = network_id(p.get("network", ""))
                    inv["network_edges"].append({
                        "id": p.get("name"), "type": "peering",
                        "a": {"network": src, "account": d.name},
                        "b": {"network": dst, "account": dst.split("/")[1] if dst.startswith("projects/") else ""}})
        sv = d / "shared-vpc-associated.json"
        if sv.exists():
            host = f"projects/{d.name}/shared-vpc-host"
            for a in load(sv):
                if a.get("type", "PROJECT") != "PROJECT":
                    continue
                inv["network_edges"].append({
                    "id": f"shared-vpc:{d.name}:{a['id']}", "type": "shared_vpc",
                    "a": {"network": host, "account": d.name},
                    "b": {"network": f"projects/{a['id']}/shared-vpc-service", "account": a["id"]}})
    return inv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Normalise gcloud exports into a segregation inventory.")
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--org-domain", default="")
    a = ap.parse_args(argv)
    root = Path(a.src)
    if not root.is_dir():
        print(f"error: {root} is not a folder", file=sys.stderr)
        return 2
    inv = normalise(root, a.org_domain)
    Path(a.out).write_text(json.dumps(inv, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {a.out}: " + ", ".join(f"{k}={len(v)}" for k, v in inv.items() if isinstance(v, list)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
