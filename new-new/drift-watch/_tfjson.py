"""_tfjson.py - flatten `terraform show -json` plan or state output into a list of resources.

Copied byte-identically into each module that reads Terraform JSON, so every module stands alone.

Each item is a dict:
    {"address", "type", "provider", "mode", "before", "after", "actions"}

- Plan JSON (has `resource_changes`): one item per change. `before` / `after` come from the change.
  `include_drift=True` reads `resource_drift` instead (the refresh-only view of what moved outside
  Terraform).
- Plan JSON without changes, or state JSON (`values.root_module`): one item per resource, walked
  recursively through `child_modules`; `before` is None and `actions` is ["read"].
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List


def load(path) -> Dict[str, Any]:
    text = Path(path).read_text(encoding="utf-8-sig")
    doc = json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError(f"{path}: top level is not a JSON object")
    return doc


def _provider(name: str) -> str:
    # "registry.terraform.io/hashicorp/aws" -> "aws"
    return (name or "").rstrip("/").split("/")[-1]


def _walk_module(module: Dict[str, Any]) -> Iterable[Dict[str, Any]]:
    for res in module.get("resources") or []:
        yield res
    for child in module.get("child_modules") or []:
        yield from _walk_module(child)


def _from_changes(changes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for rc in changes:
        change = rc.get("change") or {}
        out.append({
            "address": rc.get("address", ""),
            "type": rc.get("type", ""),
            "provider": _provider(rc.get("provider_name", "")),
            "mode": rc.get("mode", "managed"),
            "before": change.get("before"),
            "after": change.get("after"),
            "actions": list(change.get("actions") or []),
        })
    return out


def _from_values(values: Dict[str, Any]) -> List[Dict[str, Any]]:
    root = (values or {}).get("root_module") or {}
    return [{
        "address": res.get("address", ""),
        "type": res.get("type", ""),
        "provider": _provider(res.get("provider_name", "")),
        "mode": res.get("mode", "managed"),
        "before": None,
        "after": res.get("values") or {},
        "actions": ["read"],
    } for res in _walk_module(root)]


def flatten(doc: Dict[str, Any], include_drift: bool = False) -> List[Dict[str, Any]]:
    """Flatten a plan or state document. Data sources (mode=data) are kept; callers filter."""
    if include_drift:
        return _from_changes(doc.get("resource_drift") or [])
    if doc.get("resource_changes"):
        return _from_changes(doc["resource_changes"])
    if doc.get("planned_values"):
        return _from_values(doc["planned_values"])
    if doc.get("values"):
        return _from_values(doc["values"])
    return []


def managed(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [i for i in items if i.get("mode", "managed") == "managed"]
