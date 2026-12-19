"""keyvault_backend.py - Azure Key Vault backend for secret_adapter, via the `az` CLI.

Uses the signed-in `az` context (managed identity, workload identity or az login). Key Vault secret
names allow only [0-9a-zA-Z-], so the rendered name has _ . / mapped to '-'. argv is a list
(shell=False), values pass safe_arg, CLI stderr is classified and never echoed.

Config:
    {"type": "azure-keyvault", "vault": "<vault-name>", "name_template": "{tenant}-{env}-{name}",
     "subscription": null}
    "vault_template": "kv-{tenant}-{env}" may replace "vault" to pick one vault per tenant/env.

Not executed against a real tenant in this toolkit; tests use a fake runner.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secret_adapter import BackendError, ConfigError, default_runner, render_name, safe_arg, strip_one_newline  # noqa: E402

NAME = re.compile(r"^[0-9a-zA-Z-]{1,127}$")
VAULT = re.compile(r"^[a-zA-Z][a-zA-Z0-9-]{1,22}[a-zA-Z0-9]$")


def kv_name(s: str) -> str:
    return re.sub(r"[_./]", "-", s)


class KeyVaultBackend:
    kind = "azure-keyvault"

    def __init__(self, vault=None, vault_template=None, name_template="{tenant}-{env}-{name}",
                 subscription=None, runner=None, timeout=30):
        if not vault and not vault_template:
            raise ConfigError("azure-keyvault needs \"vault\" or \"vault_template\"")
        self.vault, self.vault_template, self.name_template = vault, vault_template, name_template
        self.subscription = safe_arg(subscription, "subscription") if subscription else None
        self.runner, self.timeout = runner or default_runner, timeout

    def argv(self, ref):
        vault = self.vault or render_name(self.vault_template, ref, kv_name)
        name = render_name(self.name_template, ref, kv_name)
        if not VAULT.match(vault):
            raise ConfigError(f"azure-keyvault: invalid vault name {vault!r} (3-24, alphanumeric and -)")
        if not NAME.match(name):
            raise ConfigError(f"azure-keyvault: invalid secret name for {ref.raw}")
        argv = ["az", "keyvault", "secret", "show", "--vault-name", safe_arg(vault, "vault"),
                "--name", safe_arg(name, "secret name"), "--query", "value", "--output", "tsv"]
        if self.subscription:
            argv += ["--subscription", self.subscription]
        return argv

    def get(self, ref):
        rc, out, err = self.runner(self.argv(ref), timeout=self.timeout)
        err = err or ""
        if rc == 0:
            return strip_one_newline(out)
        if "SecretNotFound" in err or "was not found" in err:
            return None
        if "Forbidden" in err or "AuthorizationFailed" in err or "az login" in err:
            raise BackendError("azure-keyvault: access denied or not signed in")
        raise BackendError(f"azure-keyvault: az exited {rc}")
