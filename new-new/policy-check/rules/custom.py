"""custom.py - the escape hatch for policies a data rule cannot express.

A rule names a function here with "custom": "<function_name>". Each function receives
    res   - one flattened resource {address, type, provider, before, after, actions}
    ctx   - {"resources": [...all flattened resources...], "env": str, "plan": raw plan document}
    rule  - the rule dict (so a function can read its own "value")
and returns a list of (path, message) failures; an empty list means compliant.

Rules of the house: no network, no file writes, never put an attribute VALUE into a message.
"""
from __future__ import annotations

import json
import re

SECRET_KEY = re.compile(r"(^|_)(password|passwd|secret|token|api_key|access_key|private_key|client_secret)($|_)", re.I)
# Arguments whose names look secret but hold references or flags, not secret values.
SECRET_KEY_ALLOW = re.compile(r"(_arn|_id|_ids|_name|_version|_enabled|_length|_wo_version|_rotation.*|_kms_key.*|_secret_id)$", re.I)


def _walk(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")
    else:
        yield path, obj


def no_inline_secrets(res, ctx, rule):
    out = []
    for path, value in _walk(res.get("after") or {}):
        leaf = re.split(r"[.\[]", path)[-1] if path else ""
        if not isinstance(value, str) or not value.strip():
            continue
        if SECRET_KEY.search(leaf) and not SECRET_KEY_ALLOW.search(leaf):
            out.append((path, "holds a literal value (value not shown); use a secret store reference"))
    return out


def _statements(policy):
    if isinstance(policy, str):
        try:
            policy = json.loads(policy)
        except ValueError:
            return []
    if not isinstance(policy, dict):
        return []
    st = policy.get("Statement", [])
    return st if isinstance(st, list) else [st]


def iam_no_wildcard_action(res, ctx, rule):
    out = []
    for i, st in enumerate(_statements((res.get("after") or {}).get("policy"))):
        if not isinstance(st, dict) or st.get("Effect") != "Allow":
            continue
        actions = st.get("Action", [])
        actions = actions if isinstance(actions, list) else [actions]
        if "*" in actions:
            out.append((f"policy.Statement[{i}].Action", 'allows Action "*"'))
        elif any(a.endswith(":*") for a in actions if isinstance(a, str)) and st.get("Resource") in ("*", ["*"]):
            out.append((f"policy.Statement[{i}].Action", "allows a service wildcard on Resource \"*\""))
    return out


def _config_refs(plan):
    """address -> set of referenced addresses, from the plan's `configuration` block (all modules)."""
    refs = {}

    def walk(module, prefix):
        for r in module.get("resources") or []:
            addr = prefix + r.get("address", "")
            found = set()
            for expr in (r.get("expressions") or {}).values():
                if isinstance(expr, dict):
                    found.update(prefix + x for x in expr.get("references") or [])
            refs[addr] = found
        for name, call in (module.get("module_calls") or {}).items():
            walk(call.get("module") or {}, f"{prefix}module.{name}.")

    walk(((plan or {}).get("configuration") or {}).get("root_module") or {}, "")
    return refs


def s3_bucket_has_companions(res, ctx, rule):
    """A bucket needs a public access block and an SSE configuration that point at it.

    Matched by configuration references (works when the bucket name is unknown at plan time) or
    by a known bucket name.
    """
    refs = _config_refs(ctx.get("plan"))
    base = re.sub(r"\[[^\]]*\]$", "", res["address"])
    name = (res.get("after") or {}).get("bucket")
    need = {"aws_s3_bucket_public_access_block": "public access block",
            "aws_s3_bucket_server_side_encryption_configuration": "server-side encryption configuration"}
    out = []
    for typ, label in need.items():
        ok = False
        for other in ctx["resources"]:
            if other["type"] != typ:
                continue
            other_base = re.sub(r"\[[^\]]*\]$", "", other["address"])
            r = refs.get(other_base, set())
            if base in r or f"{base}.id" in r or f"{base}.bucket" in r:
                ok = True
            elif name and (other.get("after") or {}).get("bucket") == name:
                ok = True
        if not ok:
            out.append(("@", f"no {label} in this plan targets this bucket"))
    return out


def cloudsql_requires_ssl(res, ctx, rule):
    good_modes = {"ENCRYPTED_ONLY", "TRUSTED_CLIENT_CERTIFICATE_REQUIRED"}
    for s in (res.get("after") or {}).get("settings") or []:
        for ipc in s.get("ip_configuration") or []:
            if ipc.get("require_ssl") is True or ipc.get("ssl_mode") in good_modes:
                return []
    return [("settings[*].ip_configuration[*]", "neither require_ssl=true nor an encrypted-only ssl_mode is set")]
