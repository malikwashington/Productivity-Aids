#!/usr/bin/env python3
"""secret_adapter.py - resolve secret://<tenant>/<env>/<name> references through an ordered list of backends.

Answers "can this process get the secrets it needs, from the store it is allowed to use, without a
secret value ever being printed, cached to disk or fetched from another tenant or environment?"

    from secret_adapter import Resolver
    r = Resolver.from_config("secret-adapter.json")        # bound to one tenant + env
    pw = r.get_secret("secret://tenant-a/dev/db-password")  # -> Secret (redacted repr)
    connect(password=pw.reveal())                          # revealing is explicit

Rules:
    - Fails closed: a missing secret raises SecretNotFound; a backend error raises BackendError and does
      NOT fall through to a lower-priority backend (that could return a stale or shadow value).
    - Namespace-bound: a resolver bound to tenant A / env dev refuses any other tenant or env
      (NamespaceError) before any backend is asked.
    - Cache is in memory only, per resolver, with a TTL. Nothing is ever written to disk.
    - Secret: str/repr redacted, .reveal() explicit, constant-time equality, refuses pickling.

Root backends (stdlib):
    env     environment variable named by a rule, default SECRET_{TENANT}_{ENV}_{NAME}
            (upper case, non-alphanumerics to _)
    file    mounted files: <root>/<layout>, default layout {tenant}/{env}/{name}; works for /run/secrets
            and CSI-style secret-store mounts (e.g. layout "{name}" on a per-namespace mount)
    dotenv  a dotenv file, allowed ONLY when mode is "local"
Vendor backends (call the approved CLI / HTTP, loaded on demand from subfolders):
    aws-secretsmanager, aws-ssm (aws/), azure-keyvault (azure/), gcp-secretmanager (gcp/), vault-kv2 (vault/)

Usage:
    python secret_adapter.py --config secret-adapter.json --check names.json

Inputs:
    --config   resolver config (copy secret-adapter.example.json): tenant, env, mode, ttl_seconds, backends[]
    --check    JSON list of secret:// refs (or {"secrets": [...]}) the service needs

Outputs:
    --check prints one line per ref: ok | missing | refused | error  - never a value.

Exit codes: 0 all resolved, 1 any ref missing/refused/errored, 2 bad config or input.
"""
from __future__ import annotations

import argparse
import hmac
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.modules.setdefault("secret_adapter", sys.modules[__name__])  # one class identity when run as a script
HERE = Path(__file__).resolve().parent
REF = re.compile(r"^secret://([a-z0-9][a-z0-9_.-]{0,62})/([a-z0-9][a-z0-9_.-]{0,62})/([A-Za-z0-9][A-Za-z0-9_.-]{0,127}(?:/[A-Za-z0-9][A-Za-z0-9_.-]{0,127})*)$")


class SecretError(Exception):
    """Base class. Messages name the reference, never a value."""


class SecretNotFound(SecretError):
    pass


class NamespaceError(SecretError):
    pass


class BackendError(SecretError):
    pass


class ConfigError(SecretError):
    pass


class Ref:
    __slots__ = ("tenant", "env", "name", "raw")

    def __init__(self, tenant, env, name, raw):
        self.tenant, self.env, self.name, self.raw = tenant, env, name, raw

    @classmethod
    def parse(cls, raw: str) -> "Ref":
        m = REF.match(raw or "")
        if not m:
            raise ConfigError(f"not a secret reference (secret://<tenant>/<env>/<name>): {raw!r}")
        return cls(m.group(1), m.group(2), m.group(3), raw)

    def fields(self) -> dict:
        return {"tenant": self.tenant, "env": self.env, "name": self.name}

    def __repr__(self):
        return f"Ref({self.raw})"


class Secret:
    """A secret value. Redacted when printed or logged; reveal() is the only way out."""
    __slots__ = ("_value", "ref")

    def __init__(self, value: str, ref: str = ""):
        if not isinstance(value, str):
            raise TypeError("Secret value must be str")
        self._value, self.ref = value, ref

    def reveal(self) -> str:
        return self._value

    def equals(self, other) -> bool:
        """Constant-time comparison against a str or another Secret."""
        o = other.reveal() if isinstance(other, Secret) else other
        if not isinstance(o, str):
            return False
        return hmac.compare_digest(self._value.encode("utf-8"), o.encode("utf-8"))

    def __eq__(self, other):
        return self.equals(other)

    __hash__ = None  # a hash of the value would be a side channel

    def __repr__(self):
        return f"Secret({self.ref or '<redacted>'}: <redacted>)"

    __str__ = __repr__

    def __format__(self, spec):
        return repr(self)

    def __reduce__(self):
        raise TypeError("Secret refuses to be pickled or serialized")

    def __bool__(self):
        return True

    def __len__(self):
        raise TypeError("Secret has no length; reveal() deliberately if you need it")


def render_name(template: str, ref: Ref, transform=None) -> str:
    f = ref.fields()
    if transform:
        f = {k: transform(v) for k, v in f.items()}
    f.update({k.upper(): v.upper() for k, v in list(f.items())})
    try:
        return template.format(**f)
    except (KeyError, IndexError) as e:
        raise ConfigError(f"bad name template {template!r}: unknown field {e}")


def env_safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "_", s)


SAFE_ARG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./:@+=-]{0,511}$")


def safe_arg(value: str, what: str) -> str:
    """An argv element for a vendor CLI: never starts with '-', no whitespace or shell metacharacters."""
    if not isinstance(value, str) or not SAFE_ARG.match(value):
        raise ConfigError(f"unsafe {what} for a CLI argument: {value!r}")
    return value


def default_runner(argv, timeout: float = 30.0):
    """Run a vendor CLI with shell=False; returns (returncode, stdout, stderr). Tests inject a fake."""
    exe = shutil.which(argv[0])  # full path: on Windows az/gcloud are .cmd shims
    if not exe:
        raise BackendError(f"{argv[0]} is not on PATH")
    try:
        p = subprocess.run([exe] + list(argv[1:]), capture_output=True, text=True, timeout=timeout,
                           shell=False, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise BackendError(f"{argv[0]} timed out after {timeout:g}s")
    return p.returncode, p.stdout, p.stderr


def strip_one_newline(s: str) -> str:
    return s[:-2] if s.endswith("\r\n") else s[:-1] if s.endswith("\n") else s


# ---------------------------------------------------------------- root backends

class EnvBackend:
    """Environment variable named by a rule. Default: SECRET_TENANT_A_DEV_DB_PASSWORD."""
    kind = "env"

    def __init__(self, pattern: str = "SECRET_{TENANT}_{ENV}_{NAME}", environ=None):
        self.pattern, self.environ = pattern, environ

    def var_name(self, ref: Ref) -> str:
        return render_name(self.pattern, ref, env_safe)

    def get(self, ref: Ref):
        env = os.environ if self.environ is None else self.environ
        v = env.get(self.var_name(ref))
        return v if v else None


class FileBackend:
    """Mounted secret files (container /run/secrets, CSI secret-store mounts). One file per secret."""
    kind = "file"

    def __init__(self, root: str = "/run/secrets", layout: str = "{tenant}/{env}/{name}"):
        self.root, self.layout = Path(root), layout

    def get(self, ref: Ref):
        rel = render_name(self.layout, ref)
        root = self.root.resolve()
        p = (root / rel).resolve()
        if root != p and root not in p.parents:
            raise BackendError(f"file backend: {ref.raw} resolves outside {self.root}")
        if not p.is_file():
            return None
        try:
            data = p.read_text(encoding="utf-8")
        except OSError as e:
            raise BackendError(f"file backend: cannot read the file for {ref.raw} ({type(e).__name__})")
        return data[:-1] if data.endswith("\n") else data  # mounts often add exactly one newline


class DotenvBackend:
    """A dotenv file of SECRET_* lines. Local development only; refused in any other mode."""
    kind = "dotenv"

    def __init__(self, path: str = ".env.secrets", pattern: str = "SECRET_{TENANT}_{ENV}_{NAME}", mode: str = "deployed"):
        if mode != "local":
            raise ConfigError("dotenv backend is allowed only when mode is \"local\"")
        self.path, self.pattern = Path(path), pattern

    def get(self, ref: Ref):
        if not self.path.is_file():
            return None
        want = render_name(self.pattern, ref, env_safe)
        found = None
        for line in self.path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line.startswith("export "):
                line = line[7:]
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == want:
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                    v = v[1:-1]
                found = v
        return found or None


VENDOR_BACKENDS = {  # type -> (subfolder file, class name)
    "aws-secretsmanager": ("aws/aws_backend.py", "SecretsManagerBackend"),
    "aws-ssm": ("aws/aws_backend.py", "SsmBackend"),
    "azure-keyvault": ("azure/keyvault_backend.py", "KeyVaultBackend"),
    "gcp-secretmanager": ("gcp/secretmanager_backend.py", "SecretManagerBackend"),
    "vault-kv2": ("vault/vault_backend.py", "VaultKv2Backend"),
}


def load_vendor(kind: str):
    rel, cls = VENDOR_BACKENDS[kind]
    path = HERE / rel
    if not path.is_file():
        raise ConfigError(f"backend {kind!r} needs {rel}, which is not present in this copy of secret-adapter")
    name = "secret_adapter_" + path.stem
    mod = sys.modules.get(name)
    if mod is None:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return getattr(mod, cls)


def build_backend(spec: dict, mode: str):
    spec = dict(spec)
    kind = spec.pop("type", None)
    if kind == "env":
        return EnvBackend(**spec)
    if kind == "file":
        return FileBackend(**spec)
    if kind == "dotenv":
        return DotenvBackend(mode=mode, **spec)
    if kind in VENDOR_BACKENDS:
        return load_vendor(kind)(**spec)
    raise ConfigError(f"unknown backend type {kind!r} (env, file, dotenv, {', '.join(VENDOR_BACKENDS)})")


# ---------------------------------------------------------------- resolver

class Resolver:
    def __init__(self, backends, tenant: str, env: str, ttl_seconds: float = 300, clock=time.monotonic):
        if not backends:
            raise ConfigError("at least one backend is required")
        for label, v in (("tenant", tenant), ("env", env)):
            if not v or not re.match(r"^[a-z0-9][a-z0-9_.-]{0,62}$", v):
                raise ConfigError(f"resolver {label} must be set (lower case): {v!r}")
        self.backends, self.tenant, self.env = list(backends), tenant, env
        self.ttl, self.clock = float(ttl_seconds), clock
        self._cache, self._lock = {}, threading.Lock()

    @classmethod
    def from_config(cls, path_or_dict, environ=None, **overrides):
        cfg = path_or_dict
        if not isinstance(cfg, dict):
            try:
                cfg = json.loads(Path(cfg).read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError) as e:
                raise ConfigError(f"cannot read resolver config: {e}")
        env = os.environ if environ is None else environ
        cfg = dict(cfg, **overrides)
        tenant = cfg.get("tenant") or env.get("SECRET_ADAPTER_TENANT")
        senv = cfg.get("env") or env.get("SECRET_ADAPTER_ENV")
        mode = cfg.get("mode") or env.get("SECRET_ADAPTER_MODE") or "deployed"
        if mode not in ("local", "deployed"):
            raise ConfigError(f"mode must be local or deployed, not {mode!r}")
        backends = [build_backend(b, mode) for b in cfg.get("backends") or []]
        return cls(backends, tenant, senv, cfg.get("ttl_seconds", 300))

    def get_secret(self, raw_ref: str) -> Secret:
        ref = Ref.parse(raw_ref)
        if ref.tenant != self.tenant or ref.env != self.env:
            raise NamespaceError(f"refused {ref.raw}: this resolver is bound to {self.tenant}/{self.env}")
        now = self.clock()
        with self._lock:
            hit = self._cache.get(ref.raw)
            if hit and hit[1] > now:
                return hit[0]
        for b in self.backends:
            try:
                v = b.get(ref)
            except SecretError:
                raise
            except Exception as e:  # fail closed, and do not echo backend output
                raise BackendError(f"{getattr(b, 'kind', type(b).__name__)}: {type(e).__name__} resolving {ref.raw}")
            if v is not None:
                s = Secret(v, ref.raw)
                if self.ttl > 0:
                    with self._lock:
                        self._cache[ref.raw] = (s, now + self.ttl)
                return s
        raise SecretNotFound(f"{ref.raw} not found in any backend ({', '.join(getattr(b, 'kind', '?') for b in self.backends)})")

    def clear_cache(self):
        with self._lock:
            self._cache.clear()


_default = None


def get_secret(raw_ref: str, resolver: Resolver = None) -> Secret:
    """Module-level convenience. Uses $SECRET_ADAPTER_CONFIG, else an env-only resolver bound to
    $SECRET_ADAPTER_TENANT / $SECRET_ADAPTER_ENV."""
    global _default
    if resolver is not None:
        return resolver.get_secret(raw_ref)
    if _default is None:
        cfg = os.environ.get("SECRET_ADAPTER_CONFIG")
        _default = Resolver.from_config(cfg) if cfg else Resolver.from_config({"backends": [{"type": "env"}]})
    return _default.get_secret(raw_ref)


# ---------------------------------------------------------------- CLI

def check_names(resolver: Resolver, refs) -> tuple:
    rows, bad = [], 0
    for raw in refs:
        try:
            resolver.get_secret(raw)
            status, why = "ok", ""
        except SecretNotFound:
            status, why = "missing", "not found in any backend"
        except NamespaceError:
            status, why = "refused", f"outside {resolver.tenant}/{resolver.env}"
        except ConfigError as e:
            status, why = "invalid", str(e)
        except BackendError as e:
            status, why = "error", str(e)
        bad += status != "ok"
        rows.append((status, raw, why))
    return rows, bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Resolve secret:// references; --check prints ok/missing only.")
    ap.add_argument("--config", required=True)
    ap.add_argument("--check", required=True, help="JSON list of secret:// refs, or {\"secrets\": [...]}")
    a = ap.parse_args(argv)
    try:
        resolver = Resolver.from_config(a.config)
        data = json.loads(Path(a.check).read_text(encoding="utf-8-sig"))
        refs = data.get("secrets") if isinstance(data, dict) else data
        if not isinstance(refs, list) or not all(isinstance(x, str) for x in refs) or not refs:
            raise ConfigError("--check needs a non-empty JSON list of secret:// strings")
    except (ConfigError, OSError, json.JSONDecodeError) as e:
        print(f"secret-adapter: {e}", file=sys.stderr)
        return 2
    rows, bad = check_names(resolver, refs)
    for status, raw, why in rows:
        print(f"{status:8} {raw}" + (f"  ({why})" if why else ""))
    print(f"secret-adapter: {len(rows) - bad}/{len(rows)} resolved as {resolver.tenant}/{resolver.env}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
