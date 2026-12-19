#!/usr/bin/env python3
"""segregation_check.py - prove tenant and environment isolation against a declared model.

Answers "can you show me that tenant A cannot reach tenant B, and that prod cannot leak into dev?"
You declare the intended segregation once (tenants x envs -> account / subscription / project, an
isolation tier per cell, allowed data classes, the cross-boundary flows you accept, break-glass
principals). A normalised inventory exported from the cloud is then checked against it. Anything
not declared is denied. Each cell of the tenant x env matrix shows pass or fail plus the evidence
(input file + sha256) it was judged on.

Checks:
    tier       the model itself: T1 accounts not shared, T2 cells name dedicated network/key/roles,
               T3 cells carry a justification and DB policy proof; no account holds prod and non-prod;
               restricted data classes only in prod; prod->lower data flows declare redaction.
               A flow's redaction_manifest (from ../redact columns) is verified and hashed into
               the evidence: kind, source/target env and hashed outputs must match the flow.
    coverage   every declared account appears in the inventory; every inventory account is declared.
    iam        no non-break-glass principal spans two tenants, or prod and non-prod; no human holds
               standing write/admin in prod; no foreign principal holds a grant.
    resource   no resource-policy grant to a foreign account or across a boundary (unless declared);
               wildcard principals need an org/account condition; allUsers-style grants always fail.
    network    BFS over peering / transit / VPN / private endpoint / shared VPC edges: any path
               between tenants, or between prod and non-prod, that no flow declares, fails.
    data       replication / snapshot share / clone / backup copy / ETL across a boundary must match a
               declared data flow; prod->non-prod only via an ETL that matches a redaction flow.
    keys       no KMS key is used by principals on the other side of a boundary.
    tags       tenant / env tags match the account's cell; data_class allowed in that env.
    sod        optional: entitlements CSV (access-review) and deployment ledger (deploy-evidence).

Usage:
    python segregation_check.py check --model segregation.json --inventory inventory.json
                                      [--inventory more.json ...] [--access-review entitlements.csv]
                                      [--ledger ledger.jsonl] [--out report/] [--transitive]
    python segregation_check.py merge --inventory a.json --inventory b.json --out inventory.json

Inputs:
    segregation.json   the declared model (see segregation.example.json)
    inventory.json     normalised inventory (see README "Inventory format"; produced by
                       aws/ azure/ gcp/ normalisers, or by hand)

Outputs:
    <out>/segregation-report.md | .json | .html   tenant x env matrix + violation list
    stdout                                         one line per violation and a summary

Exit codes: 0 isolation holds, 1 any violation, 2 bad model or inventory.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import hashlib
import html
import json
import re
import sys
from pathlib import Path

VERSION = "0.1.0"
TIERS = ("T1", "T2", "T3")
LEVELS = ("read", "write", "admin")
WILDCARDS = {"*", "aws:*", "allusers", "allauthenticatedusers", "everyone", "anonymous"}
ALWAYS_PUBLIC = {"allusers", "allauthenticatedusers", "everyone", "anonymous"}
ORG_CONDITION_KEYS = {"aws:principalorgid", "aws:principalorgpaths", "aws:principalaccount",
                      "aws:sourceaccount", "aws:sourceorgid", "aws:sourceorgpaths", "aws:resourceorgid",
                      "aws:resourceaccount"}
RAW_COPY_KINDS = {"replication", "snapshot_share", "clone", "backup_copy"}
REDACTION_MANIFEST_KINDS = {"redaction-manifest"}
CHECKS = ("tier", "coverage", "iam", "resource", "network", "data", "keys", "tags", "sod")
WRITE_ROLE = re.compile(r"(?i)admin|owner|write|deploy|operator|contributor|editor|poweruser|fullaccess")


class BadInput(Exception):
    pass


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_json(path) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise BadInput(f"{path} not found")
    except json.JSONDecodeError as e:
        raise BadInput(f"{path} is not valid JSON: {e}")


# ------------------------------------------------------------------ model

class Cell:
    def __init__(self, raw: dict, prod_envs: set):
        for k in ("tenant", "env", "account", "tier"):
            if not raw.get(k):
                raise BadInput(f"cell {raw} is missing {k}")
        if raw["tier"] not in TIERS:
            raise BadInput(f"cell {raw['tenant']}/{raw['env']}: tier must be one of {TIERS}")
        self.tenant, self.env = str(raw["tenant"]), str(raw["env"])
        self.account, self.tier = str(raw["account"]), raw["tier"]
        self.networks = set(raw.get("networks") or [])
        self.kms_keys = set(raw.get("kms_keys") or [])
        self.roles = set(raw.get("roles") or [])
        self.justification = raw.get("justification", "")
        self.db_policy_evidence = raw.get("db_policy_evidence", "")
        self.prod = self.env in prod_envs

    @property
    def key(self) -> str:
        return f"{self.tenant}/{self.env}"

    def __repr__(self):
        return self.key


def crosses(a: Cell, b: Cell) -> bool:
    return a.tenant != b.tenant or a.prod != b.prod


class Model:
    def __init__(self, raw: dict, base: Path):
        self.raw, self.base = raw, base
        self.tenants = list(raw.get("tenants") or [])
        self.envs = list(raw.get("envs") or [])
        if not self.tenants or not self.envs:
            raise BadInput("model needs tenants and envs")
        self.prod_envs = set(raw.get("prod_envs") or ["prod"])
        self.cells = [Cell(c, self.prod_envs) for c in raw.get("cells") or []]
        seen = set()
        for c in self.cells:
            if c.tenant not in self.tenants or c.env not in self.envs:
                raise BadInput(f"cell {c.key} uses an undeclared tenant or env")
            if c.key in seen:
                raise BadInput(f"cell {c.key} declared twice")
            seen.add(c.key)
        self.by_key = {c.key: c for c in self.cells}
        self.by_account = collections.defaultdict(list)
        for c in self.cells:
            self.by_account[c.account].append(c)
        self.platform = {str(p["account"]): p.get("purpose", "") for p in raw.get("platform_accounts") or []}
        self.data_classes = {k: set(v) for k, v in (raw.get("data_classes") or {}).items()}
        self.prod_only = set(raw.get("prod_only_classes") or ["restricted"])
        self.flows = list(raw.get("flows") or [])
        self.require_manifest = bool(raw.get("require_redaction_manifest"))
        for f in self.flows:
            if f.get("kind") not in ("network", "data", "access"):
                raise BadInput(f"flow {f.get('id')}: kind must be network | data | access")
            if not isinstance(f.get("from"), dict) or not isinstance(f.get("to"), dict):
                raise BadInput(f"flow {f.get('id')}: from and to must be objects")
        self.break_glass = {p.lower() for p in raw.get("break_glass_principals") or []}
        tk = raw.get("tag_keys") or {}
        self.tag_tenant = tk.get("tenant", "tenant")
        self.tag_env = tk.get("env", "env")
        self.tag_class = tk.get("data_class", "data_class")
        self.sod_conflicts = [tuple(p) for p in (raw.get("sod") or {}).get(
            "conflicting_roles", [["deploy", "approv"], ["deploy", "audit"]])]

    def known(self, account: str) -> bool:
        return account in self.by_account or account in self.platform

    def is_bg(self, principal: str) -> bool:
        return str(principal).lower() in self.break_glass

    def resolve(self, account, tenant=None, env=None, network=None, key=None, principal=None) -> list:
        """Cells an object belongs to. A shared account with no narrowing evidence returns all its
        cells: an account-wide object in a shared account is treated as touching every tenant there."""
        account = str(account or "")
        for attr, val in (("networks", network), ("kms_keys", key), ("roles", principal)):
            if val:
                hit = [c for c in self.cells if val in getattr(c, attr)]
                if hit:
                    return hit
        cands = self.by_account.get(account, [])
        if len(cands) <= 1:
            return list(cands)
        narrowed = [c for c in cands if (not tenant or c.tenant == tenant) and (not env or c.env == env)]
        return narrowed or list(cands)

    def flow_matches(self, kind, src, dst, undirected=False, need_redaction=False):
        for f in self.flows:
            if f["kind"] != kind or (need_redaction and not redaction_proven(self, f)):
                continue
            if ep_match(f["from"], *src) and ep_match(f["to"], *dst):
                return f
            if undirected and ep_match(f["from"], *dst) and ep_match(f["to"], *src):
                return f
        return None


def redaction_proven(m: "Model", f: dict) -> bool:
    """A flow counts as a redaction flow when it says redaction: true and, if it names a
    redaction_manifest (or the model sets require_redaction_manifest), that manifest verified."""
    if not f.get("redaction") and not f.get("redaction_manifest"):
        return False
    if f.get("redaction_manifest") or m.require_manifest:
        return bool(f.get("_manifest_ok"))
    return True


def verify_redaction_manifest(m: "Model", f: dict, rep, evidence: dict):
    """Check the redact (or mask-clone / sanitize) manifest a prod->lower flow points at: it exists,
    is a redaction manifest, its source/target env match the flow, and it names hashed outputs."""
    rel = f.get("redaction_manifest")
    fid = f.get("id")
    if not rel:
        if m.require_manifest:
            rep.add("tier", f"flow {fid}: prod->lower data flow has no redaction_manifest "
                    "(require_redaction_manifest is set)")
        return
    p = m.base / rel
    try:
        man = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        rep.add("tier", f"flow {fid}: redaction_manifest {rel} unreadable: {e.__class__.__name__}")
        return
    problems = []
    if not isinstance(man, dict) or man.get("kind") not in REDACTION_MANIFEST_KINDS:
        problems.append(f"kind is not one of {sorted(REDACTION_MANIFEST_KINDS)}")
        man = man if isinstance(man, dict) else {}
    flow = man.get("flow") or {}
    for side, key in (("from", "source_env"), ("to", "target_env")):
        want, got = f[side].get("env"), flow.get(key)
        if want and want != "*" and got != want:
            problems.append(f"{key} is {got!r}, flow says {want!r}")
    outs = [o for o in man.get("outputs") or [] if isinstance(o, dict) and o.get("sha256")]
    if not outs:
        problems.append("names no hashed outputs")
    if problems:
        rep.add("tier", f"flow {fid}: redaction_manifest {rel} does not prove redaction: " + "; ".join(problems))
        return
    f["_manifest_ok"] = True
    ev = {"file": rel, "sha256": sha256_file(p), "role": "redaction_manifest", "flow": fid}
    for c in m.cells:
        if ep_match(f["from"], c) or ep_match(f["to"], c):
            evidence.setdefault(c.key, []).append(ev)


def ep_match(spec: dict, cell, account=None, network=None) -> bool:
    """spec is {tenant, env} (each may be "*"), {account}, or {network}."""
    if "tenant" in spec or "env" in spec:
        return bool(cell) and spec.get("tenant", "*") in ("*", cell.tenant) and \
            spec.get("env", "*") in ("*", cell.env)
    if "account" in spec:
        return bool(account) and str(spec["account"]) == str(account)
    if "network" in spec:
        return bool(network) and spec["network"] == network
    return False


# ------------------------------------------------------------------ inventory

INVENTORY_LISTS = ("accounts", "principals", "resource_policies", "network_edges", "networks",
                   "data_movements", "kms_keys", "resources")


def merge_inventories(parts: list) -> dict:
    inv = {k: [] for k in INVENTORY_LISTS}
    for p in parts:
        if not isinstance(p, dict):
            raise BadInput("an inventory must be a JSON object")
        unknown = set(p) - set(INVENTORY_LISTS) - {"generated_by", "generated_at", "notes"}
        if unknown:
            raise BadInput(f"unknown inventory keys: {sorted(unknown)}")
        for k in INVENTORY_LISTS:
            if not isinstance(p.get(k, []), list):
                raise BadInput(f"inventory {k} must be a list")
            inv[k].extend(p.get(k, []))
    principals = {}
    for pr in inv["principals"]:
        if not pr.get("id"):
            raise BadInput("every principal needs an id")
        cur = principals.setdefault(pr["id"], {"id": pr["id"], "type": pr.get("type", "service"),
                                               "account": pr.get("account", ""), "grants": []})
        if pr.get("type") == "human":
            cur["type"] = "human"
        cur["account"] = cur["account"] or pr.get("account", "")
        cur["grants"].extend(pr.get("grants") or [])
    inv["principals"] = list(principals.values())
    accounts = {}
    for a in inv["accounts"]:
        accounts.setdefault(str(a.get("id")), a)
    inv["accounts"] = list(accounts.values())
    return inv


class Report:
    def __init__(self):
        self.violations = []

    def add(self, check: str, message: str, cells=(), evidence: str = ""):
        self.violations.append({"check": check, "cells": sorted({c.key for c in cells}),
                                "message": message, "evidence": evidence})


# ------------------------------------------------------------------ checks

def check_tier(m: Model, rep: Report, evidence: dict):
    for acct, cells in m.by_account.items():
        if len(cells) > 1:
            for c in cells:
                if c.tier == "T1":
                    rep.add("tier", f"{c.key} is T1 (dedicated account) but account {acct} also holds "
                            f"{', '.join(x.key for x in cells if x is not c)}", [c])
            if len({c.prod for c in cells}) > 1:
                rep.add("tier", f"account {acct} holds both prod and non-prod cells", cells)
        if acct in m.platform:
            rep.add("tier", f"account {acct} is declared as both a platform account and a cell", cells)
    claimed = collections.defaultdict(set)
    for c in m.cells:
        if c.tier == "T2":
            missing = [n for n, v in (("networks", c.networks), ("kms_keys", c.kms_keys),
                                      ("roles", c.roles)) if not v]
            if missing:
                rep.add("tier", f"{c.key} is T2 but names no dedicated {', '.join(missing)}", [c])
        if c.tier == "T3":
            if not str(c.justification).strip():
                rep.add("tier", f"{c.key} is T3 (shared data plane) with no justification", [c])
            if not c.db_policy_evidence:
                rep.add("tier", f"{c.key} is T3 with no db_policy_evidence (row-level security proof)", [c])
            else:
                p = (m.base / c.db_policy_evidence)
                if p.is_file():
                    evidence.setdefault(c.key, []).append(
                        {"file": c.db_policy_evidence, "sha256": sha256_file(p), "role": "db_policy"})
                else:
                    rep.add("tier", f"{c.key}: db_policy_evidence {c.db_policy_evidence} not found", [c])
        for attr in ("networks", "kms_keys", "roles"):
            for v in getattr(c, attr):
                claimed[(attr, v)].add(c)
    for (attr, v), cells in claimed.items():
        if len(cells) > 1 and any(crosses(a, b) for a in cells for b in cells):
            rep.add("tier", f"{attr[:-1]} {v} is claimed as dedicated by {len(cells)} cells", cells)
    for env, classes in m.data_classes.items():
        if env not in m.prod_envs:
            bad = classes & m.prod_only
            if bad:
                rep.add("tier", f"env {env} allows prod-only data classes: {', '.join(sorted(bad))}",
                        [c for c in m.cells if c.env == env])
    for f in m.flows:
        fe, te = f["from"].get("env"), f["to"].get("env")
        if f["kind"] == "data" and fe in m.prod_envs and te and te != "*" and te not in m.prod_envs:
            if not f.get("redaction") and not f.get("redaction_manifest"):
                rep.add("tier", f"flow {f.get('id')}: declared prod->{te} data flow without redaction: true")
            else:
                verify_redaction_manifest(m, f, rep, evidence)


def check_coverage(m: Model, inv: dict, rep: Report):
    seen = {str(a.get("id")) for a in inv["accounts"]}
    for acct, cells in m.by_account.items():
        if acct not in seen:
            rep.add("coverage", f"account {acct} is declared but absent from the inventory - "
                    "its isolation is unproven", cells)
    for acct in sorted(seen):
        if not m.known(acct):
            rep.add("coverage", f"inventory account {acct} is not declared in the model "
                    "(add it as a cell or a platform account)")


def check_iam(m: Model, inv: dict, rep: Report):
    for p in inv["principals"]:
        if m.is_bg(p["id"]):
            continue
        touched = set()
        for g in p.get("grants") or []:
            acct = str(g.get("account", ""))
            level = g.get("level", "write")
            if level not in LEVELS:
                raise BadInput(f"principal {p['id']}: grant level {level!r} not in {LEVELS}")
            cells = m.resolve(acct, g.get("tenant"), g.get("env"), principal=p["id"])
            if cells and p.get("account") and not m.known(str(p["account"])):
                rep.add("iam", f"foreign principal {p['id']} (account {p['account']}) holds {level} "
                        f"on {', '.join(c.key for c in cells)}", cells)
            for c in cells:
                touched.add(c)
                if c.prod and p.get("type") == "human" and level in ("write", "admin"):
                    rep.add("iam", f"human {p['id']} has standing {level} in prod cell {c.key} "
                            "(use break-glass / time-boxed elevation)", [c])
        tenants = {c.tenant for c in touched}
        if len(tenants) > 1:
            rep.add("iam", f"{p['id']} spans tenants {', '.join(sorted(tenants))}", touched)
        if len({c.prod for c in touched}) > 1:
            rep.add("iam", f"{p['id']} spans prod and non-prod "
                    f"({', '.join(sorted(c.key for c in touched))})", touched)


def has_org_condition(cond) -> bool:
    if isinstance(cond, dict):
        return any(str(k).lower() in ORG_CONDITION_KEYS or has_org_condition(v) for k, v in cond.items())
    if isinstance(cond, list):
        return any(has_org_condition(x) for x in cond)
    return False


def resource_tags(inv: dict) -> dict:
    return {r.get("id"): r.get("tags") or {} for r in inv["resources"]}


def check_resource(m: Model, inv: dict, rep: Report):
    tags = resource_tags(inv)
    for rp in inv["resource_policies"]:
        t = tags.get(rp.get("resource"), {})
        owner = m.resolve(rp.get("owner_account"), t.get(m.tag_tenant), t.get(m.tag_env))
        name = rp.get("resource")
        for g in rp.get("grants") or []:
            pr, pacct = str(g.get("principal", "")), str(g.get("principal_account") or "")
            low = pr.lower()
            if g.get("org_wide"):
                rep.add("resource", f"{name}: shared with {pr} (an OU or the whole org), which reaches "
                        "every tenant and env inside it", owner)
                continue
            if low in ALWAYS_PUBLIC:
                rep.add("resource", f"{name}: granted to {pr} (public)", owner)
                continue
            if low in WILDCARDS:
                if not has_org_condition(g.get("conditions")):
                    rep.add("resource", f"{name}: wildcard principal with no org/account condition", owner)
                continue
            if g.get("service") or not pacct:
                continue
            if not m.known(pacct):
                rep.add("resource", f"{name}: granted to foreign account {pacct} ({pr})", owner)
                continue
            pcells = m.resolve(pacct, principal=pr)
            if not pcells:
                if owner and not any(m.flow_matches("access", (None, pacct), (c,)) for c in owner):
                    rep.add("resource", f"{name}: granted to platform account {pacct} with no declared "
                            "access flow", owner)
                continue
            for oc in owner:
                for pc in pcells:
                    if crosses(pc, oc) and not m.flow_matches("access", (pc, pacct), (oc,)):
                        rep.add("resource", f"{name} ({oc.key}) is granted to {pr} in {pc.key} "
                                "across a boundary with no declared access flow", [oc, pc])


def check_network(m: Model, inv: dict, rep: Report, transitive: bool):
    net_tags = {n.get("id"): (str(n.get("account", "")), n.get("tags") or {}) for n in inv["networks"]}
    adj = collections.defaultdict(list)
    node_acct = {}
    for e in inv["network_edges"]:
        a, b = e.get("a") or {}, e.get("b") or {}
        if not a.get("network") or not b.get("network"):
            raise BadInput(f"network edge {e.get('id')} needs a.network and b.network")
        for side in (a, b):
            node_acct.setdefault(side["network"], str(side.get("account") or ""))
        label = f"{e.get('type', 'edge')}:{e.get('id', '')}"
        adj[a["network"]].append((b["network"], label))
        adj[b["network"]].append((a["network"], label))

    def cells_of(node):
        acct = node_acct.get(node) or net_tags.get(node, ("", {}))[0]
        t = net_tags.get(node, ("", {}))[1]
        return m.resolve(acct, t.get(m.tag_tenant), t.get(m.tag_env), network=node)

    reported = set()

    def report(c, d, path, other_acct=None, other_node=None):
        if d is not None:
            if not crosses(c, d) or m.flow_matches("network", (c,), (d,), undirected=True):
                return
            key = tuple(sorted((c.key, d.key)))
            msg = f"undeclared network path {c.key} <-> {d.key}: {' -> '.join(path)}"
            cells = [c, d]
        else:
            if m.flow_matches("network", (c,), (None, other_acct, other_node), undirected=True):
                return
            key = (c.key, other_node)
            where = f"foreign account {other_acct}" if other_acct else "an external network"
            msg = f"undeclared network path from {c.key} to {where} ({other_node}): {' -> '.join(path)}"
            cells = [c]
        if key not in reported:
            reported.add(key)
            rep.add("network", msg, cells)

    for node in list(adj):
        shared = cells_of(node)
        for i, c in enumerate(shared):
            for d in shared[i + 1:]:
                if crosses(c, d) and not (c.tier == d.tier == "T3" and c.prod == d.prod):
                    report(c, d, [node + " (shared by both)"])
    for c in m.cells:
        starts = [n for n in adj if c in cells_of(n)]
        for s in starts:
            seen, queue = {s}, collections.deque([(s, [s])])
            while queue:
                node, path = queue.popleft()
                for nxt, label in adj[node]:
                    if nxt in seen:
                        continue
                    seen.add(nxt)
                    npath = path + [f"[{label}]", nxt]
                    ncells = cells_of(nxt)
                    acct = node_acct.get(nxt, "")
                    if ncells and c not in ncells:
                        for d in ncells:
                            report(c, d, npath)
                        if not transitive:
                            continue
                    elif not ncells and not m.known(acct):
                        report(c, None, npath, acct, nxt)
                    queue.append((nxt, npath))


def check_data(m: Model, inv: dict, rep: Report):
    tags = resource_tags(inv)

    def side(s):
        t = dict(tags.get(s.get("resource"), {}))
        acct = str(s.get("account") or "")
        return acct, m.resolve(acct, s.get("tenant") or t.get(m.tag_tenant), s.get("env") or t.get(m.tag_env))

    for mv in inv["data_movements"]:
        kind = mv.get("kind", "")
        name = f"{kind} {mv.get('id') or mv.get('source', {}).get('resource')}"
        sacct, scells = side(mv.get("source") or {})
        tacct, tcells = side(mv.get("target") or {})
        if str(tacct).lower() in ("all", "public", "*"):
            rep.add("data", f"{name}: shared publicly", scells)
            continue
        dclass = mv.get("data_class")
        for tc in tcells:
            allowed = m.data_classes.get(tc.env)
            if dclass and allowed is not None and dclass not in allowed:
                rep.add("data", f"{name}: data class {dclass} is not allowed in {tc.env}", [tc] + scells)
        if not scells or not tcells:
            ok = any(m.flow_matches("data", (sc, sacct), (tc, tacct))
                     for sc in (scells or [None]) for tc in (tcells or [None]))
            if not ok:
                where = tacct if not tcells else sacct
                what = "foreign account" if not m.known(where) else "platform account"
                rep.add("data", f"{name}: moves data to/from {what} {where} with no declared data flow",
                        scells + tcells)
            continue
        for sc in scells:
            for tc in tcells:
                if not crosses(sc, tc):
                    continue
                if sc.prod and not tc.prod:
                    if kind in RAW_COPY_KINDS:
                        rep.add("data", f"{name}: raw {kind} from {sc.key} to {tc.key} - prod data may "
                                "reach non-prod only through a redaction flow", [sc, tc])
                    elif not m.flow_matches("data", (sc,), (tc,), need_redaction=True):
                        rep.add("data", f"{name}: {sc.key} -> {tc.key} matches no declared redaction flow",
                                [sc, tc])
                elif not m.flow_matches("data", (sc,), (tc,)):
                    rep.add("data", f"{name}: {sc.key} -> {tc.key} is not a declared data flow", [sc, tc])


def check_keys(m: Model, inv: dict, rep: Report):
    for k in inv["kms_keys"]:
        t = k.get("tags") or {}
        kcells = m.resolve(k.get("account"), t.get(m.tag_tenant), t.get(m.tag_env), key=k.get("id"))
        for u in k.get("users") or []:
            pr, acct = str(u.get("principal", "")), str(u.get("account") or "")
            if m.is_bg(pr) or u.get("service") or (not acct and pr.lower() not in WILDCARDS):
                continue
            if pr.lower() in WILDCARDS:
                if not has_org_condition(u.get("conditions")):
                    rep.add("keys", f"key {k.get('id')}: usable by a wildcard principal", kcells)
                continue
            if not m.known(acct):
                rep.add("keys", f"key {k.get('id')}: usable by foreign account {acct} ({pr})", kcells)
                continue
            ucells = m.resolve(acct, principal=pr)
            for kc in kcells:
                for uc in ucells:
                    if crosses(kc, uc):
                        rep.add("keys", f"key {k.get('id')} ({kc.key}) is usable by {pr} in {uc.key}",
                                [kc, uc])


def check_tags(m: Model, inv: dict, rep: Report):
    for r in inv["resources"]:
        acct, t, rid = str(r.get("account", "")), r.get("tags") or {}, r.get("id")
        if acct in m.platform:
            continue
        cells = m.by_account.get(acct)
        if not cells:
            rep.add("tags", f"resource {rid} lives in undeclared account {acct}")
            continue
        tt, te = t.get(m.tag_tenant), t.get(m.tag_env)
        if not tt or not te:
            rep.add("tags", f"resource {rid} is missing the {m.tag_tenant}/{m.tag_env} tag", cells)
            continue
        match = [c for c in cells if c.tenant == tt and c.env == te]
        if not match:
            rep.add("tags", f"resource {rid} is tagged {tt}/{te} but account {acct} holds "
                    f"{', '.join(c.key for c in cells)}", cells)
            continue
        dc = t.get(m.tag_class)
        allowed = m.data_classes.get(te)
        if dc and allowed is not None and dc not in allowed:
            rep.add("tags", f"resource {rid} holds {dc} data, not allowed in {te}", match)


def _ledger_ts(value, what):
    """A ledger time as an aware UTC datetime; None when absent. Z and +hh:mm offsets are accepted,
    so the comparison is by instant, not by text. Present but unreadable is bad input."""
    if value is None or value == "":
        return None
    try:
        ts = dt.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        raise BadInput(f"{what} is not an ISO-8601 timestamp: {value!r}")
    if ts.tzinfo is None:
        raise BadInput(f"{what} has no timezone: {value!r}")
    return ts.astimezone(dt.timezone.utc)


def check_sod(m: Model, rep: Report, csv_path, ledger_path):
    if csv_path:
        rows = collections.defaultdict(list)
        with open(csv_path, encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            need = {"principal", "principal_type", "role", "tenant", "env"}
            if not need <= set(reader.fieldnames or []):
                raise BadInput(f"{csv_path} needs columns {sorted(need)}")
            for row in reader:
                rows[row["principal"]].append(row)
        for pr, grants in rows.items():
            if m.is_bg(pr):
                continue
            cells = [m.by_key[k] for k in {f"{g['tenant']}/{g['env']}" for g in grants} if k in m.by_key]
            tenants = {g["tenant"] for g in grants if g["tenant"]}
            envs = {g["env"] in m.prod_envs for g in grants if g["env"]}
            if len(tenants) > 1:
                rep.add("sod", f"entitlements: {pr} holds roles in tenants {', '.join(sorted(tenants))}", cells)
            if len(envs) > 1:
                rep.add("sod", f"entitlements: {pr} holds roles in prod and non-prod", cells)
            for g in grants:
                if g["principal_type"] == "human" and g["env"] in m.prod_envs and WRITE_ROLE.search(g["role"]):
                    rep.add("sod", f"entitlements: human {pr} has standing role {g['role']} in "
                            f"{g['tenant']}/{g['env']}", [m.by_key[k] for k in [f"{g['tenant']}/{g['env']}"]
                                                          if k in m.by_key])
            roles = [g["role"].lower() for g in grants]
            for a, b in m.sod_conflicts:
                if any(a in r for r in roles) and any(b in r for r in roles):
                    rep.add("sod", f"entitlements: {pr} holds conflicting roles ({a}* and {b}*)", cells)
    if ledger_path:
        entries, prev = [], "0" * 64
        for n, line in enumerate(Path(ledger_path).read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            e = json.loads(line)
            body = {k: v for k, v in e.items() if k != "sha256"}
            digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"),
                                               ensure_ascii=False).encode("utf-8")).hexdigest()
            if e.get("prev_sha256") != prev or e.get("sha256") != digest:
                rep.add("sod", f"deploy ledger chain breaks at line {n}; its SoD evidence is unreliable")
                break
            prev = e.get("sha256")
            entries.append(e)
        by_who = collections.defaultdict(set)
        for e in entries:
            cell = m.by_key.get(f"{e.get('tenant')}/{e.get('env')}")
            cells = [cell] if cell else []
            if cell:
                by_who[e.get("who")].add(cell)
            names = {str(a.get("name", "")).lower() for a in e.get("approvers") or []}
            for role in ("committer", "trigger", "who"):
                if e.get(role) and str(e[role]).lower() in names:
                    rep.add("sod", f"ledger seq {e.get('seq')}: {role} {e[role]} approved their own deploy", cells)
            deployed = _ledger_ts(e.get("deployed_at"), f"ledger seq {e.get('seq')} deployed_at")
            for a in e.get("approvers") or []:
                # approved_at is present only when a time was supplied; checked_at is the gate time.
                times = [_ledger_ts(a.get(k), f"ledger seq {e.get('seq')} {k} for {a.get('name')}")
                         for k in ("approved_at", "checked_at")]
                if deployed and any(t and t > deployed for t in times):
                    rep.add("sod", f"ledger seq {e.get('seq')}: {a.get('name')} approved after the deploy", cells)
        for who, cells in by_who.items():
            if m.is_bg(str(who)):
                continue
            if len({c.tenant for c in cells}) > 1 or len({c.prod for c in cells}) > 1:
                rep.add("sod", f"ledger: deploy identity {who} deployed across a boundary "
                        f"({', '.join(sorted(c.key for c in cells))})", cells)


# ------------------------------------------------------------------ run + render

def run_checks(model_path, inventory_paths, csv_path=None, ledger_path=None, transitive=False) -> dict:
    model_path = Path(model_path)
    m = Model(load_json(model_path), model_path.parent)
    inputs = [{"file": model_path.name, "sha256": sha256_file(model_path), "role": "model"}]
    parts = []
    for p in inventory_paths:
        parts.append(load_json(p))
        inputs.append({"file": Path(p).name, "sha256": sha256_file(Path(p)), "role": "inventory"})
    for p, role in ((csv_path, "entitlements"), (ledger_path, "deploy_ledger")):
        if p:
            if not Path(p).is_file():
                raise BadInput(f"{p} not found")
            inputs.append({"file": Path(p).name, "sha256": sha256_file(Path(p)), "role": role})
    inv = merge_inventories(parts)
    rep, extra = Report(), {}
    check_tier(m, rep, extra)
    check_coverage(m, inv, rep)
    check_iam(m, inv, rep)
    check_resource(m, inv, rep)
    check_network(m, inv, rep, transitive)
    check_data(m, inv, rep)
    check_keys(m, inv, rep)
    check_tags(m, inv, rep)
    check_sod(m, rep, csv_path, ledger_path)
    matrix = []
    for t in m.tenants:
        for e in m.envs:
            c = m.by_key.get(f"{t}/{e}")
            if not c:
                matrix.append({"tenant": t, "env": e, "declared": False})
                continue
            vs = [v for v in rep.violations if c.key in v["cells"]]
            matrix.append({"tenant": t, "env": e, "declared": True, "account": c.account, "tier": c.tier,
                           "status": "FAIL" if vs else "PASS", "violations": len(vs),
                           "checks_failed": sorted({v["check"] for v in vs}),
                           "evidence": [i for i in inputs if i["role"] != "model"] + extra.get(c.key, [])})
    unattributed = [v for v in rep.violations if not v["cells"]]
    return {"tool": "segregation-check", "version": VERSION, "generated_at": now(),
            "model": inputs[0], "inputs": inputs, "checks": list(CHECKS),
            "summary": {"cells": len(m.cells), "cells_failed": sum(1 for x in matrix if x.get("status") == "FAIL"),
                        "violations": len(rep.violations), "unattributed": len(unattributed),
                        "by_check": dict(collections.Counter(v["check"] for v in rep.violations))},
            "matrix": matrix, "violations": rep.violations, "tenants": m.tenants, "envs": m.envs}


def cell_text(x: dict) -> str:
    if not x.get("declared"):
        return "-"
    ev = ", ".join(f"{i['file']}@{i['sha256'][:8]}" for i in x["evidence"])
    return f"{x['tier']} {x['status']} ({x['violations']}) {ev}"


def render_md(r: dict) -> str:
    L = ["# Segregation report", "", f"- Generated: {r['generated_at']}",
         f"- Model: `{r['model']['file']}` sha256 `{r['model']['sha256']}`",
         f"- Result: **{'FAIL' if r['violations'] else 'PASS'}** - {r['summary']['violations']} violation(s), "
         f"{r['summary']['cells_failed']} of {r['summary']['cells']} cells failed", "",
         "## Inputs", "", "| role | file | sha256 |", "|---|---|---|"]
    L += [f"| {i['role']} | {i['file']} | `{i['sha256']}` |" for i in r["inputs"]]
    L += ["", "## Tenant x env matrix", "", "| tenant | " + " | ".join(r["envs"]) + " |",
          "|---" * (len(r["envs"]) + 1) + "|"]
    for t in r["tenants"]:
        row = [x for x in r["matrix"] if x["tenant"] == t]
        L.append(f"| {t} | " + " | ".join(cell_text(x).replace("|", "\\|") for x in row) + " |")
    L += ["", "Cell format: tier status (violations) evidence-file@sha256-prefix.", "", "## Violations", ""]
    if not r["violations"]:
        L.append("None.")
    for v in r["violations"]:
        L.append(f"- **{v['check']}** [{', '.join(v['cells']) or 'estate'}] {v['message']}")
    return "\n".join(L) + "\n"


def render_html(r: dict) -> str:
    e = html.escape
    head = "".join(f"<th>{e(x)}</th>" for x in r["envs"])
    rows = []
    for t in r["tenants"]:
        tds = []
        for x in [x for x in r["matrix"] if x["tenant"] == t]:
            if not x.get("declared"):
                tds.append("<td class='na'>-</td>")
                continue
            ev = "<br>".join(f"<code>{e(i['file'])}</code> {e(i['sha256'][:12])}" for i in x["evidence"])
            fails = ", ".join(x["checks_failed"])
            tds.append(f"<td class='{x['status'].lower()}'><b>{e(x['tier'])} {e(x['status'])}</b>"
                       f"<div>{e(x['account'])}</div><div>{e(fails)}</div><small>{ev}</small></td>")
        rows.append(f"<tr><th>{e(t)}</th>{''.join(tds)}</tr>")
    vs = "".join(f"<tr><td>{e(v['check'])}</td><td>{e(', '.join(v['cells']) or 'estate')}</td>"
                 f"<td>{e(v['message'])}</td></tr>" for v in r["violations"]) or \
        "<tr><td colspan='3'>None.</td></tr>"
    inputs = "".join(f"<tr><td>{e(i['role'])}</td><td>{e(i['file'])}</td><td><code>{e(i['sha256'])}</code></td></tr>"
                     for i in r["inputs"])
    verdict = "FAIL" if r["violations"] else "PASS"
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Segregation report</title>
<style>body{{font-family:system-ui,sans-serif;margin:2rem;color:#222}}table{{border-collapse:collapse;margin:1rem 0}}
td,th{{border:1px solid #bbb;padding:.4rem .6rem;vertical-align:top;text-align:left}}
td.pass{{background:#e6f4ea}}td.fail{{background:#fde7e7}}td.na{{color:#999}}small{{color:#555}}
.verdict{{font-size:1.3rem;font-weight:bold}}code{{font-size:.85em}}</style></head><body>
<h1>Segregation report</h1><p class="verdict">{verdict}: {r['summary']['violations']} violation(s),
{r['summary']['cells_failed']} of {r['summary']['cells']} cells failed</p><p>Generated {e(r['generated_at'])}</p>
<h2>Tenant x env matrix</h2><table><tr><th></th>{head}</tr>{''.join(rows)}</table>
<h2>Violations</h2><table><tr><th>check</th><th>cells</th><th>finding</th></tr>{vs}</table>
<h2>Inputs</h2><table><tr><th>role</th><th>file</th><th>sha256</th></tr>{inputs}</table>
</body></html>
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Prove tenant / environment segregation.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--model", required=True)
    c.add_argument("--inventory", action="append", required=True)
    c.add_argument("--access-review")
    c.add_argument("--ledger")
    c.add_argument("--out")
    c.add_argument("--transitive", action="store_true",
                   help="also traverse through other cells' networks (stricter, more findings)")
    mg = sub.add_parser("merge")
    mg.add_argument("--inventory", action="append", required=True)
    mg.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "merge":
            inv = merge_inventories([load_json(p) for p in a.inventory])
            inv["generated_at"] = now()
            Path(a.out).write_text(json.dumps(inv, indent=2) + "\n", encoding="utf-8")
            print(f"wrote {a.out}")
            return 0
        r = run_checks(a.model, a.inventory, a.access_review, a.ledger, a.transitive)
    except BadInput as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2
    for v in r["violations"]:
        print(f"FAIL  {v['check']:<9} [{', '.join(v['cells']) or 'estate'}] {v['message']}")
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "segregation-report.json").write_text(json.dumps(r, indent=2) + "\n", encoding="utf-8")
        (out / "segregation-report.md").write_text(render_md(r), encoding="utf-8")
        (out / "segregation-report.html").write_text(render_html(r), encoding="utf-8")
        print(f"wrote {out}/segregation-report.md|json|html")
    s = r["summary"]
    print(("PASS" if not r["violations"] else "FAIL") +
          f" - {s['violations']} violation(s); {s['cells_failed']}/{s['cells']} cells failed")
    return 1 if r["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
