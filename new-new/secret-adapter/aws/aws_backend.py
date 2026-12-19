"""aws_backend.py - AWS Secrets Manager and SSM Parameter Store backends for secret_adapter, via the `aws` CLI.

Uses the CLI the environment already approves (and its configured credentials / SSO / instance role)
rather than an SDK. argv is a list (shell=False); every interpolated value is checked by safe_arg so a
crafted name cannot become a CLI flag. CLI stderr is classified, never echoed.

Config (in secret-adapter.json "backends"):
    {"type": "aws-secretsmanager", "region": "us-east-1", "profile": null, "name_template": "{tenant}/{env}/{name}"}
    {"type": "aws-ssm", "region": "us-east-1", "name_template": "/{tenant}/{env}/{name}"}

Not executed against a real account in this toolkit; tests use a fake runner.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secret_adapter import BackendError, default_runner, render_name, safe_arg  # noqa: E402

DENIED = ("AccessDenied", "UnauthorizedOperation", "ExpiredToken", "InvalidClientTokenId", "UnrecognizedClient")


class _AwsCli:
    kind = "aws"
    not_found = ()

    def __init__(self, region=None, profile=None, name_template=None, runner=None, timeout=30):
        self.region = safe_arg(region, "region") if region else None
        self.profile = safe_arg(profile, "profile") if profile else None
        self.name_template = name_template or self.default_template
        self.runner = runner or default_runner
        self.timeout = timeout

    def common(self):
        out = ["--output", "json"]  # json, so a null (binary) secret is distinguishable from the text "None"
        if self.region:
            out += ["--region", self.region]
        if self.profile:
            out += ["--profile", self.profile]
        return out

    def run(self, argv):
        rc, out, err = self.runner(argv, timeout=self.timeout)
        if rc == 0:
            try:
                value = json.loads(out)
            except ValueError:
                raise BackendError(f"{self.kind}: unexpected CLI output")
            if not isinstance(value, str):
                raise BackendError(f"{self.kind}: secret is not a string (binary secrets are not supported)")
            return value
        if any(m in (err or "") for m in self.not_found):
            return None
        if any(m in (err or "") for m in DENIED):
            raise BackendError(f"{self.kind}: access denied or credentials expired")
        raise BackendError(f"{self.kind}: aws exited {rc}")


class SecretsManagerBackend(_AwsCli):
    kind = "aws-secretsmanager"
    default_template = "{tenant}/{env}/{name}"
    not_found = ("ResourceNotFoundException",)

    def argv(self, ref):
        sid = safe_arg(render_name(self.name_template, ref), "secret id")
        return ["aws", "secretsmanager", "get-secret-value", "--secret-id", sid, "--query", "SecretString"] + self.common()

    def get(self, ref):
        return self.run(self.argv(ref))


class SsmBackend(_AwsCli):
    kind = "aws-ssm"
    default_template = "/{tenant}/{env}/{name}"
    not_found = ("ParameterNotFound",)

    def argv(self, ref):
        name = render_name(self.name_template, ref)
        if not name.startswith("/"):
            raise BackendError("aws-ssm: name_template must produce a /path")
        safe_arg(name[1:], "parameter name")
        return ["aws", "ssm", "get-parameter", "--name", name, "--with-decryption",
                "--query", "Parameter.Value"] + self.common()

    def get(self, ref):
        return self.run(self.argv(ref))
