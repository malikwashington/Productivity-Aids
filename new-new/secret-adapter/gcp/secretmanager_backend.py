"""secretmanager_backend.py - Google Secret Manager backend for secret_adapter, via the `gcloud` CLI.

Uses the active gcloud credentials (workload identity, attached service account or user login).
Secret ids allow [A-Za-z0-9_-], so the rendered id has . / mapped to '_'. argv is a list (shell=False),
values pass safe_arg, CLI stderr is classified and never echoed.

Config:
    {"type": "gcp-secretmanager", "project": "<project-id>", "name_template": "{tenant}-{env}-{name}",
     "version": "latest"}

Not executed against a real project in this toolkit; tests use a fake runner.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secret_adapter import BackendError, ConfigError, default_runner, render_name, safe_arg  # noqa: E402

SECRET_ID = re.compile(r"^[A-Za-z0-9_-]{1,255}$")
PROJECT = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")


class SecretManagerBackend:
    kind = "gcp-secretmanager"

    def __init__(self, project, name_template="{tenant}-{env}-{name}", version="latest", runner=None, timeout=30):
        if not project or not PROJECT.match(project):
            raise ConfigError("gcp-secretmanager needs a valid \"project\" id")
        if not (version == "latest" or str(version).isdigit()):
            raise ConfigError("gcp-secretmanager version must be \"latest\" or a number")
        self.project, self.name_template, self.version = project, name_template, str(version)
        self.runner, self.timeout = runner or default_runner, timeout

    def argv(self, ref):
        sid = render_name(self.name_template, ref, lambda s: re.sub(r"[./]", "_", s))
        if not SECRET_ID.match(sid):
            raise ConfigError(f"gcp-secretmanager: invalid secret id for {ref.raw}")
        return ["gcloud", "secrets", "versions", "access", self.version,
                "--secret=" + safe_arg(sid, "secret id"), "--project=" + self.project, "--quiet"]

    def get(self, ref):
        rc, out, err = self.runner(self.argv(ref), timeout=self.timeout)
        err = err or ""
        if rc == 0:
            return out  # gcloud writes the payload byte-for-byte; no newline is added
        if "NOT_FOUND" in err:
            return None
        if "PERMISSION_DENIED" in err or "UNAUTHENTICATED" in err or "gcloud auth" in err:
            raise BackendError("gcp-secretmanager: permission denied or not authenticated")
        raise BackendError(f"gcp-secretmanager: gcloud exited {rc}")
