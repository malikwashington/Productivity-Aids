"""vault_backend.py - HashiCorp Vault KV v2 backend for secret_adapter, over urllib (stdlib).

GET {addr}/v1/{mount}/data/{path}  with  X-Vault-Token from an environment variable (never config).
Refuses plain http except to a loopback dev server. TLS uses the system trust store, or "ca_file".
The HTTP layer is a single injectable function so tests never touch the network.

Config:
    {"type": "vault-kv2", "addr": "https://vault.example.com:8200", "mount": "secret",
     "path_template": "{tenant}/{env}/{name}", "field": "value",
     "token_env": "VAULT_TOKEN", "namespace": null, "ca_file": null}

Not executed against a real Vault in this toolkit; tests use a fake HTTP function.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secret_adapter import BackendError, ConfigError, render_name  # noqa: E402

LOOPBACK = ("127.0.0.1", "localhost", "::1")


def urllib_get(url, headers, timeout, context):
    """Return (status, body_text). Errors with a status are returned, transport errors raise."""
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, OSError) as e:
        raise BackendError(f"vault-kv2: transport error ({type(e).__name__})")


class VaultKv2Backend:
    kind = "vault-kv2"

    def __init__(self, addr, mount="secret", path_template="{tenant}/{env}/{name}", field="value",
                 token_env="VAULT_TOKEN", namespace=None, ca_file=None, timeout=10, http_get=None, environ=None):
        u = urllib.parse.urlsplit(addr or "")
        if u.scheme not in ("https", "http") or not u.hostname:
            raise ConfigError("vault-kv2 needs an https:// \"addr\"")
        if u.scheme == "http" and u.hostname not in LOOPBACK:
            raise ConfigError("vault-kv2 refuses plain http to a non-loopback address")
        if not re.match(r"^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*$", mount):
            raise ConfigError("vault-kv2: invalid mount")
        if not re.match(r"^[A-Z_][A-Z0-9_]*$", token_env or ""):
            raise ConfigError("vault-kv2: token_env must name an environment variable")
        self.addr, self.mount, self.path_template, self.field = addr.rstrip("/"), mount, path_template, field
        self.token_env, self.namespace, self.timeout = token_env, namespace, timeout
        self.context = ssl.create_default_context(cafile=ca_file) if u.scheme == "https" else None
        self.http_get = http_get or urllib_get
        self.environ = environ

    def url(self, ref):
        path = render_name(self.path_template, ref)
        if ".." in path.split("/"):
            raise ConfigError("vault-kv2: path may not contain ..")
        return f"{self.addr}/v1/{self.mount}/data/{urllib.parse.quote(path, safe='/')}"

    def get(self, ref):
        env = os.environ if self.environ is None else self.environ
        token = env.get(self.token_env)
        if not token:
            raise BackendError(f"vault-kv2: {self.token_env} is not set")
        headers = {"X-Vault-Token": token, "Accept": "application/json"}
        if self.namespace:
            headers["X-Vault-Namespace"] = self.namespace
        status, body = self.http_get(self.url(ref), headers, self.timeout, self.context)
        if status == 404:
            return None
        if status in (401, 403):
            raise BackendError("vault-kv2: permission denied or token expired")
        if status != 200:
            raise BackendError(f"vault-kv2: HTTP {status}")
        try:
            data = json.loads(body)["data"]
        except (ValueError, KeyError, TypeError):
            raise BackendError("vault-kv2: unexpected response shape")
        if (data.get("metadata") or {}).get("deletion_time"):
            return None  # soft-deleted latest version
        value = (data.get("data") or {}).get(self.field)
        if value is None:
            return None
        if not isinstance(value, str):
            raise BackendError(f"vault-kv2: field {self.field!r} is not a string")
        return value
