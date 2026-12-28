#!/usr/bin/env python3
"""drift_watch.py - classify out-of-band infrastructure drift from a refresh-only plan. Never remediates.

Answers "did someone change the live estate behind Terraform's back, and does it matter?". Reads
`terraform plan -refresh-only` output and sorts every drifted resource into:

    security  IAM / policy / ingress / encryption / public access / peering changes (config patterns)
    noise     tags-only or timestamp-only changes
    config    everything else

Security drift fails the run (exit 1), because a console change to a security group is an incident
until someone says otherwise. Values are never printed, only attribute paths, so the report is safe
to paste into a ticket.

Usage:
    python drift_watch.py --input drift.json  [--config drift-watch.json] [--format md|json] [--out f]
                          [--issue-draft <dir>] [--date YYYY-MM-DD]

Inputs:
    --input   either  terraform show -json <refresh-only plan>   (has resource_drift; attribute-level)
              or      terraform plan -refresh-only -json > drift.jsonl  (streamed log; resource-level only:
                      no values in the stream, so classification uses resource type and action)
    --config  patterns (drift-watch.example.json): security.types, security.attributes,
              noise.attributes. Defaults are built in.

Outputs:
    Markdown (default) or JSON on stdout / --out.
    --issue-draft <dir>: drift-issue.md, plus drift-issues.csv (id,title,labels,body) that
    the github-issues module's create_github_issues.py can consume.

Exit codes: 0 no security drift, 1 security drift, 2 bad input.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import fnmatch
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402


def _load_tfjson():
    """policy-check's Terraform plan reader, found through the registry."""
    spec = importlib.util.spec_from_file_location("tfjson", str(resolve("policy-check", "tfjson", start=HERE)))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


try:
    _tfjson = _load_tfjson()
except LookupError as exc:  # a required module is not in the registry: bad input, exit 2
    if __name__ != "__main__":
        raise
    print(f"drift-watch: required module missing: {exc}", file=sys.stderr)
    sys.exit(2)

DEFAULTS = {
    "security": {
        "types": ["*_iam_*", "aws_iam_*", "*security_group*", "*firewall*", "*peering*", "*_policy",
                  "*_policy_attachment", "azurerm_role_assignment", "azurerm_network_security_*",
                  "*_kms_*", "*key_vault*", "*_public_access_block", "*_bucket_acl"],
        "attributes": [r"(^|\.)(policy|assume_role_policy|inline_policy)\b", r"iam", r"(^|\.)(ingress|egress)\b",
                       r"cidr|source_ranges|source_address_prefix|ip_rules", r"encrypt|kms|sse|cmek",
                       r"public|acl\b|allow_nested_items", r"peering", r"(^|\.)ssl|tls", r"network_rules|firewall",
                       r"(^|\.)members?\b|(^|\.)role\b|principal", r"shared_access_key|https_only|https_traffic",
                       r"deletion_protection|purge_protection|versioning"],
    },
    "noise": {
        "attributes": [r"^tags(_all)?(\.|$)", r"^labels(\.|$)", r"^(terraform_)?labels(\.|$)", r"^effective_labels(\.|$)",
                       r"timestamp|_time$|^last_modified|^updated_at|^modified_date|^etag$"],
    },
}


class InputError(Exception):
    pass


def load_config(path: Optional[str]) -> Dict[str, Any]:
    if not path:
        return DEFAULTS
    try:
        cfg = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        for sect in ("security", "noise"):
            for k in cfg.get(sect, {}).get("attributes", []):
                re.compile(k)
    except (OSError, ValueError, re.error) as exc:
        raise InputError(f"{path}: {exc}")
    merged = json.loads(json.dumps(DEFAULTS))
    for sect in ("security", "noise"):
        merged[sect].update(cfg.get(sect, {}))
    return merged


# ---------------------------------------------------------------- diff
def _norm(v: Any) -> Any:
    """A JSON string that only changed whitespace or key order is the same document."""
    if isinstance(v, str) and v[:1] in "{[":
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def diff_paths(before: Any, after: Any, path: str = "") -> List[str]:
    before, after = _norm(before), _norm(after)
    if isinstance(before, dict) and isinstance(after, dict):
        out = []
        for k in sorted(set(before) | set(after)):
            out += diff_paths(before.get(k), after.get(k), f"{path}.{k}" if path else k)
        return out
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        out = []
        for i, (b, a) in enumerate(zip(before, after)):
            out += diff_paths(b, a, f"{path}[{i}]")
        return out
    if before in (None, "", [], {}) and after in (None, "", [], {}):
        return []
    return [] if before == after else [path or "@"]


def _matches(patterns: List[str], text: str) -> bool:
    return any(re.search(p, text, re.I) for p in patterns)


def classify(item: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    sec_type = any(fnmatch.fnmatchcase(item["type"], g) for g in cfg["security"]["types"])
    paths = item.get("paths")
    if paths is None:                                            # streamed log: no attribute detail
        cls = "security" if sec_type else "config"
        why = "security resource type" if sec_type else "attribute detail not in streamed log"
        if item["actions"] == ["delete"]:
            why = "deleted outside Terraform"
        return {**item, "class": cls, "why": why}
    if not paths and item["actions"] not in (["delete"], ["create"]):
        return {**item, "class": "noise", "why": "no effective change after normalisation"}
    if item["actions"] == ["delete"]:
        return {**item, "class": "security" if sec_type else "config", "why": "deleted outside Terraform"}
    real = [p for p in paths if not _matches(cfg["noise"]["attributes"], p)]
    if not real:
        return {**item, "class": "noise", "why": "tags/labels/timestamps only"}
    sec = [p for p in real if _matches(cfg["security"]["attributes"], p)]
    if sec or sec_type:
        return {**item, "class": "security", "why": "security attribute(s): " + ", ".join(sec or real[:5])}
    return {**item, "class": "config", "why": "changed: " + ", ".join(real[:5]) + (" ..." if len(real) > 5 else "")}


# ---------------------------------------------------------------- inputs
def read_input(path: str) -> List[Dict[str, Any]]:
    text = Path(path).read_text(encoding="utf-8-sig")
    try:
        doc = json.loads(text)
    except ValueError:
        doc = None                                   # several JSON documents: a streamed log
    if isinstance(doc, dict) and ("format_version" in doc or "resource_drift" in doc) and "type" not in doc:
        return from_plan(doc)
    return from_stream(text, path)


def from_plan(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    if "resource_drift" not in doc and "resource_changes" not in doc:
        raise InputError("plan JSON has neither resource_drift nor resource_changes (is it a refresh-only plan?)")
    out = []
    for r in _tfjson.managed(_tfjson.flatten(doc, include_drift=True)):
        if r["actions"] in (["no-op"], ["read"]):
            continue
        out.append({"address": r["address"], "type": r["type"], "provider": r["provider"], "actions": r["actions"],
                    "paths": diff_paths(r["before"], r["after"]) if r["actions"] != ["delete"] else ["@"]})
    return out


def from_stream(text: str, path: str) -> List[Dict[str, Any]]:
    out, seen = [], set()
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            raise InputError(f"{path}:{n}: not JSON - expected `terraform plan -refresh-only -json` output")
        if msg.get("type") == "diagnostic" and msg.get("@level") == "error":
            raise InputError(f"{path}:{n}: terraform reported an error: {msg.get('@message', '')}")
        if msg.get("type") != "resource_drift":
            continue
        ch = msg.get("change") or {}
        res = ch.get("resource") or {}
        addr = res.get("addr", "")
        if addr in seen:
            continue
        seen.add(addr)
        action = ch.get("action", "update")
        out.append({"address": addr, "type": res.get("resource_type", ""),
                    "provider": (res.get("implied_provider") or ""), "actions": [action], "paths": None})
    return out


# ---------------------------------------------------------------- report
def build(items: List[Dict[str, Any]], cfg: Dict[str, Any], source: str, date: str) -> Dict[str, Any]:
    rows = sorted((classify(i, cfg) for i in items), key=lambda r: ({"security": 0, "config": 1, "noise": 2}[r["class"]], r["address"]))
    counts = {c: sum(1 for r in rows if r["class"] == c) for c in ("security", "config", "noise")}
    return {"tool": "drift-watch", "date": date, "source": source, "counts": counts, "drift": rows}


def to_markdown(rep: Dict[str, Any]) -> str:
    c = rep["counts"]
    lines = [f"# Drift report {rep['date']}", "",
             f"Source `{rep['source']}`: **{c['security']} security**, {c['config']} config, {c['noise']} noise.", "",
             "Drift is reported, never remediated. Decide per resource: import the change into code, or revert it "
             "with a normal reviewed apply.", ""]
    if rep["drift"]:
        lines += ["| Class | Address | Action | Why |", "|---|---|---|---|"]
        for r in rep["drift"]:
            lines.append(f"| {r['class']} | `{r['address']}` | {'/'.join(r['actions'])} | {r['why'].replace('|', '/')} |")
    else:
        lines.append("No drift.")
    return "\n".join(lines) + "\n"


def issue_drafts(rep: Dict[str, Any], out_dir: Path) -> List[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = rep["date"].replace("-", "")
    rows = []
    for cls, label, title in (("security", "drift,security", "Security drift detected"),
                              ("config", "drift", "Configuration drift detected")):
        hits = [r for r in rep["drift"] if r["class"] == cls]
        if not hits:
            continue
        body = [f"{len(hits)} resource(s) changed outside Terraform ({rep['date']}, source `{rep['source']}`).", "",
                "| Address | Action | Why |", "|---|---|---|"]
        body += [f"| `{r['address']}` | {'/'.join(r['actions'])} | {r['why'].replace('|', '/')} |" for r in hits]
        body += ["", "Next: find who changed it (cloud audit log), then either codify it or revert with a reviewed apply.",
                 "Do not close until the next scheduled drift run is clean for these addresses."]
        rows.append({"id": f"DRIFT-{cls[:3].upper()}-{stamp}", "title": f"{title} ({len(hits)})",
                     "labels": label, "body": "\n".join(body)})
    md = out_dir / "drift-issue.md"
    md.write_text("\n\n---\n\n".join(f"# {r['id']}: {r['title']}\n\nLabels: {r['labels']}\n\n{r['body']}" for r in rows)
                  or "# No drift\n", encoding="utf-8")
    csv_path = out_dir / "drift-issues.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["id", "title", "labels", "body"])
        w.writeheader()
        w.writerows(rows)
    return [md, csv_path]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Classify refresh-only drift. Never remediates.")
    ap.add_argument("--input", required=True)
    ap.add_argument("--config")
    ap.add_argument("--format", choices=["md", "json"], default="md")
    ap.add_argument("--out")
    ap.add_argument("--issue-draft")
    ap.add_argument("--date", default=dt.date.today().isoformat())
    a = ap.parse_args(argv)
    try:
        rep = build(read_input(a.input), load_config(a.config), Path(a.input).name, a.date)
    except (InputError, OSError) as exc:
        print(f"drift_watch: {exc}", file=sys.stderr)
        return 2
    text = to_markdown(rep) if a.format == "md" else json.dumps(rep, indent=2) + "\n"
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    print(text, end="")
    if a.issue_draft:
        for p in issue_drafts(rep, Path(a.issue_draft)):
            print(f"wrote {p}", file=sys.stderr)
    return 1 if rep["counts"]["security"] else 0


if __name__ == "__main__":
    sys.exit(main())
