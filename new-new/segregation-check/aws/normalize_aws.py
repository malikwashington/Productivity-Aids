#!/usr/bin/env python3
"""normalize_aws.py - turn AWS CLI JSON exports into the segregation-check inventory.

Answers "what does AWS say the boundaries actually are?" in the vendor-neutral inventory format.
Run the commands in aws/commands.md (read-only) to fill an export folder, then:

    python aws/normalize_aws.py --in export/aws --out inventory.aws.json

Export layout (file names matter; <acct> is the 12-digit account id):
    organizations-list-accounts.json                aws organizations list-accounts
    <acct>/authorization-details.json               aws iam get-account-authorization-details
    <acct>/s3-policy--<bucket>.json                 aws s3api get-bucket-policy --bucket <bucket>
    <acct>/s3-replication--<bucket>.json            aws s3api get-bucket-replication --bucket <bucket>
    <acct>/kms-policy--<key-id>.json                aws kms get-key-policy --key-id <id> --policy-name default
    <acct>/vpc-peering.json                         aws ec2 describe-vpc-peering-connections
    <acct>/tgw-attachments.json                     aws ec2 describe-transit-gateway-attachments
    <acct>/rds-snapshot-attributes--<snap>.json     aws rds describe-db-snapshot-attributes --db-snapshot-identifier <snap>
    <acct>/ram-associations.json                    aws ram get-resource-share-associations --association-type PRINCIPAL
    <acct>/vpcs.json                                aws ec2 describe-vpcs
    <acct>/tagged-resources.json                    aws resourcegroupstaggingapi get-resources

Every file is optional; missing evidence simply produces fewer inventory rows (and the main
check's coverage test will flag a declared account with no inventory at all).

Exit codes: 0 written, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ACCT = re.compile(r"^\d{12}$")
ARN_ACCT = re.compile(r"^arn:aws[\w-]*:[\w-]+:[\w-]*:(\d{12}):")
KMS_USE = re.compile(r"(?i)^(kms:\*|\*|kms:decrypt|kms:encrypt|kms:generatedatakey.*|kms:reencrypt.*|kms:creategrant)$")


def load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit(f"error: {p} is not valid JSON: {e}")


def account_of(principal: str) -> str:
    if ACCT.match(principal):
        return principal
    m = ARN_ACCT.match(principal)
    return m.group(1) if m else ""


def as_list(v):
    return v if isinstance(v, list) else ([] if v is None else [v])


def statements(doc):
    if isinstance(doc, str):
        doc = json.loads(doc)
    return as_list((doc or {}).get("Statement"))


def principals_of(stmt):
    """Yield (principal, is_service) for an Allow statement."""
    p = stmt.get("Principal")
    if p == "*":
        yield "*", False
        return
    if isinstance(p, dict):
        for x in as_list(p.get("AWS")):
            yield x, False
        for x in as_list(p.get("Service")):
            yield x, True
        for x in as_list(p.get("Federated")):
            yield x, True


def level_of(policy_names) -> str:
    level = ""
    rank = {"": 0, "read": 1, "write": 2, "admin": 3}
    for n in policy_names:
        if re.search(r"AdministratorAccess|PowerUserAccess|IAMFullAccess", n):
            lv = "admin"
        elif re.search(r"ReadOnly|ViewOnly|SecurityAudit", n):
            lv = "read"
        else:
            lv = "write"        # unknown or inline: assume it can write (fails closed)
        if rank[lv] > rank[level]:
            level = lv
    return level


def tags_of(tag_list) -> dict:
    return {t.get("Key"): t.get("Value") for t in tag_list or []}


def normalise(root: Path) -> dict:
    inv = {"generated_by": "segregation-check/aws/normalize_aws.py", "accounts": [], "principals": [],
           "resource_policies": [], "network_edges": [], "networks": [], "data_movements": [],
           "kms_keys": [], "resources": []}
    org = root / "organizations-list-accounts.json"
    folders = sorted(d for d in root.iterdir() if d.is_dir() and ACCT.match(d.name))
    if org.exists():
        for a in load(org).get("Accounts", []):
            if a.get("Status", "ACTIVE") == "ACTIVE":
                inv["accounts"].append({"id": a["Id"], "name": a.get("Name", ""), "provider": "aws"})
    known = {a["id"] for a in inv["accounts"]}
    inv["accounts"] += [{"id": d.name, "provider": "aws"} for d in folders if d.name not in known]

    bucket_acct = {}
    for d in folders:
        for f in d.glob("s3-*--*.json"):
            bucket_acct[f.stem.split("--", 1)[1]] = d.name
        tr = d / "tagged-resources.json"
        if tr.exists():
            for r in load(tr).get("ResourceTagMappingList", []):
                arn = r.get("ResourceARN", "")
                inv["resources"].append({"id": arn, "account": d.name, "tags": tags_of(r.get("Tags"))})
                if arn.startswith("arn:aws:s3:::"):
                    bucket_acct.setdefault(arn.split(":::", 1)[1], d.name)

    for d in folders:
        acct = d.name
        ad = d / "authorization-details.json"
        if ad.exists():
            data = load(ad)
            group_pols = {g.get("GroupName"): [p.get("PolicyName", "") for p in g.get("AttachedManagedPolicies", [])]
                          + ["inline"] * len(g.get("GroupPolicyList", [])) for g in data.get("GroupDetailList", [])}
            for u in data.get("UserDetailList", []):
                names = [p.get("PolicyName", "") for p in u.get("AttachedManagedPolicies", [])]
                names += ["inline"] * len(u.get("UserPolicyList", []))
                for g in u.get("GroupList", []):
                    names += group_pols.get(g, [])
                lv = level_of(names)
                inv["principals"].append({"id": u["Arn"], "type": "human", "account": acct,
                                          "grants": [{"account": acct, "level": lv}] if lv else []})
            for r in data.get("RoleDetailList", []):
                if "/aws-service-role/" in r.get("Path", "") or "/service-role/" in r.get("Path", ""):
                    continue
                names = [p.get("PolicyName", "") for p in r.get("AttachedManagedPolicies", [])]
                names += ["inline"] * len(r.get("RolePolicyList", []))
                lv = level_of(names)
                trust = statements(r.get("AssumeRolePolicyDocument") or {})
                human = r.get("RoleName", "").startswith("AWSReservedSSO_") or any(
                    "saml-provider" in str(s.get("Principal", "")) for s in trust)
                inv["principals"].append({"id": r["Arn"], "type": "human" if human else "service",
                                          "account": acct,
                                          "grants": [{"account": acct, "level": lv}] if lv else []})
                grants = []
                for s in trust:
                    if s.get("Effect") != "Allow":
                        continue
                    for pr, svc in principals_of(s):
                        if svc:
                            continue
                        pa = account_of(pr)
                        grants.append({"principal": pr, "principal_account": pa,
                                       "conditions": s.get("Condition") or {}})
                        if pa and pa != acct and lv:
                            inv["principals"].append({
                                "id": pr, "type": "human" if "AWSReservedSSO_" in pr else "service",
                                "account": pa, "grants": [{"account": acct, "level": lv, "via": r["Arn"]}]})
                if grants:
                    inv["resource_policies"].append({"resource": r["Arn"], "owner_account": acct,
                                                     "kind": "iam-trust", "grants": grants})

        for f in sorted(d.glob("s3-policy--*.json")):
            bucket = f.stem.split("--", 1)[1]
            grants = []
            for s in statements(load(f).get("Policy", "{}")):
                if s.get("Effect") != "Allow":
                    continue
                for pr, svc in principals_of(s):
                    grants.append({"principal": pr, "principal_account": "" if svc else account_of(pr),
                                   "service": svc, "conditions": s.get("Condition") or {}})
            inv["resource_policies"].append({"resource": f"arn:aws:s3:::{bucket}", "owner_account": acct,
                                             "kind": "s3-bucket-policy", "grants": grants})

        for f in sorted(d.glob("s3-replication--*.json")):
            bucket = f.stem.split("--", 1)[1]
            for rule in load(f).get("ReplicationConfiguration", {}).get("Rules", []):
                if rule.get("Status") != "Enabled":
                    continue
                dest = rule.get("Destination", {})
                dbucket = str(dest.get("Bucket", "")).split(":::", 1)[-1]
                inv["data_movements"].append({
                    "id": rule.get("ID", f"{bucket}->{dbucket}"), "kind": "replication",
                    "source": {"resource": f"arn:aws:s3:::{bucket}", "account": acct},
                    "target": {"resource": dest.get("Bucket", ""),
                               "account": dest.get("Account") or bucket_acct.get(dbucket, "")}})

        for f in sorted(d.glob("kms-policy--*.json")):
            key_id = f.stem.split("--", 1)[1]
            users = []
            for s in statements(load(f).get("Policy", "{}")):
                if s.get("Effect") != "Allow" or not any(KMS_USE.match(a) for a in as_list(s.get("Action"))):
                    continue
                for pr, svc in principals_of(s):
                    users.append({"principal": pr, "account": "" if svc else account_of(pr), "service": svc,
                                  "conditions": s.get("Condition") or {}})
            inv["kms_keys"].append({"id": key_id, "account": acct, "users": users})

        f = d / "vpc-peering.json"
        if f.exists():
            for p in load(f).get("VpcPeeringConnections", []):
                if p.get("Status", {}).get("Code") != "active":
                    continue
                rq, ac = p.get("RequesterVpcInfo", {}), p.get("AccepterVpcInfo", {})
                inv["network_edges"].append({
                    "id": p.get("VpcPeeringConnectionId"), "type": "peering",
                    "a": {"network": rq.get("VpcId"), "account": rq.get("OwnerId", "")},
                    "b": {"network": ac.get("VpcId"), "account": ac.get("OwnerId", "")}})

        f = d / "tgw-attachments.json"
        if f.exists():
            for t in load(f).get("TransitGatewayAttachments", []):
                if t.get("State") not in ("available", "pendingAcceptance", None):
                    continue
                inv["network_edges"].append({
                    "id": t.get("TransitGatewayAttachmentId"),
                    "type": "vpn" if t.get("ResourceType") == "vpn" else "transit",
                    "a": {"network": t.get("ResourceId"), "account": t.get("ResourceOwnerId", acct)},
                    "b": {"network": t.get("TransitGatewayId"), "account": t.get("TransitGatewayOwnerId", "")}})

        for f in sorted(d.glob("rds-snapshot-attributes--*.json")):
            res = load(f).get("DBSnapshotAttributesResult", {})
            snap = res.get("DBSnapshotIdentifier") or f.stem.split("--", 1)[1]
            for attr in res.get("DBSnapshotAttributes", []):
                if attr.get("AttributeName") != "restore":
                    continue
                for target in attr.get("AttributeValues", []):
                    inv["data_movements"].append({
                        "id": f"{snap}->{target}", "kind": "snapshot_share",
                        "source": {"resource": f"rds-snapshot:{snap}", "account": acct},
                        "target": {"account": "all" if target == "all" else target}})

        f = d / "ram-associations.json"
        if f.exists():
            for a in load(f).get("resourceShareAssociations", []):
                if a.get("status") != "ASSOCIATED" or a.get("associationType", "PRINCIPAL") != "PRINCIPAL":
                    continue
                ent = a.get("associatedEntity", "")
                grant = {"principal": ent, "principal_account": ent if ACCT.match(ent) else ""}
                if not ACCT.match(ent):
                    grant["org_wide"] = True    # an OU or the whole org: reaches every tenant in it
                inv["resource_policies"].append({"resource": a.get("resourceShareArn"), "owner_account": acct,
                                                 "kind": "ram-share", "grants": [grant]})

        f = d / "vpcs.json"
        if f.exists():
            for v in load(f).get("Vpcs", []):
                inv["networks"].append({"id": v.get("VpcId"), "account": v.get("OwnerId", acct),
                                        "tags": tags_of(v.get("Tags"))})
    return inv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Normalise AWS CLI exports into a segregation inventory.")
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
