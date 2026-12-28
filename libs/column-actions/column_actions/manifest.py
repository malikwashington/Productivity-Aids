"""column_actions.manifest: the one redaction-manifest writer.

segregation-check accepts a manifest as evidence only with `kind`, `flow` and `outputs[].sha256`,
so the writer refuses an empty output list, an output without a digest and an `extra` that would
overwrite a core field.
"""
import json
from pathlib import Path
from typing import List, Mapping, Optional, Tuple

from .actions import ActionError

CORE = ("kind", "tool", "version", "created_at", "destination", "policy", "key_fingerprint",
        "inputs", "outputs", "counts", "flow")


def write_manifest(path, *, tool: str, version: str, destination: str, policy: Tuple[str, str],
                   inputs: List[dict], outputs: List[dict], counts: Mapping[str, int],
                   key_fingerprint: Optional[str], flow: Mapping[str, Optional[str]], now: str,
                   extra: Optional[Mapping] = None) -> dict:
    """Write the manifest to `path` (JSON, indent 2, trailing newline) and return it."""
    if not outputs:
        raise ActionError("manifest has no outputs; segregation-check needs at least one hashed output")
    for i, out in enumerate(outputs):
        if not out.get("sha256"):
            raise ActionError(f"manifest outputs[{i}] has no sha256")
    clash = sorted(set(extra or {}) & set(CORE))
    if clash:
        raise ActionError(f"manifest extra may not set {', '.join(clash)}")
    m = {
        "kind": "redaction-manifest", "tool": tool, "version": version, "created_at": now,
        "destination": destination,
        "policy": {"version": policy[0], "sha256": policy[1]},
        "key_fingerprint": key_fingerprint,
        "inputs": list(inputs), "outputs": list(outputs),
        "counts": dict(sorted(counts.items())),
        "flow": {"source_env": flow.get("source_env"), "target_env": flow.get("target_env")},
    }
    m.update(extra or {})
    Path(path).write_text(json.dumps(m, indent=2) + "\n", encoding="utf-8")
    return m
