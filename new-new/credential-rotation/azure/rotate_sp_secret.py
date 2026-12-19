#!/usr/bin/env python3
"""rotate_sp_secret.py - two-slot rotation of an app registration / service principal client secret via az.

Answers "how do I rotate this client secret without an outage and without the value touching my
terminal?". An app registration can hold several client secrets at once, so the new one is
APPENDED next to the old one (never `reset` without --append, which deletes every other secret).

    status   list the app's client secrets (key id, display name, expiry) - read-only
    create   append a new secret and write it straight into Key Vault
    delete   delete the OLD secret by key id - refused if it is the only one

There is no "disable" for a client secret: disable and delete collapse into one step. Do the
observe step (sign-in logs show no use of the old key id) BEFORE running delete.

Prefer federation: a managed identity, or workload identity federation (federated credential on
the app registration for CI / Kubernetes / another cloud), removes the secret entirely.

Usage:
    python rotate_sp_secret.py status --app-id <app-id>
    python rotate_sp_secret.py create --app-id <app-id> --vault <vault-name> --secret-name <name> [--years 1] [--apply]
    python rotate_sp_secret.py delete --app-id <app-id> --key-id <old-key-id> [--apply]

Inputs:   flags above; az must already be logged in (az login / managed identity).
Outputs:  the planned or executed az commands, key ids, display names and expiry. Never the secret
          value: it goes from az stdout to a 0600 temp file to `az keyvault secret set --file`, and
          the temp file is wiped. If storing fails, the new secret is deleted again.
Exit codes: 0 done / preview, 1 refused or CLI failure, 2 bad input or az not on PATH.
Not executed against a real tenant in this repo; tests mock the runner.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from rotate_common import CliError, Session, UsageError, banner, secret_tempdir, write_secret_file  # noqa: E402

FEDERATION = "managed identity, or workload identity federation (federated credentials) for CI and clusters."


def list_creds(s: Session, app_id: str):
    out = s.read(["az", "ad", "app", "credential", "list", "--id", app_id, "--output", "json"])
    try:
        return json.loads(out or "[]")
    except ValueError:
        raise CliError("az ad app credential list did not return JSON")


def print_creds(s: Session, creds):
    for c in creds:
        s.out(f"   secret {c.get('keyId')}  '{c.get('displayName') or ''}'  expires {c.get('endDateTime')}")
    if not creds:
        s.out("   (no client secrets)")


def do_create(s: Session, args, creds, today: dt.date):
    display = f"rot-{today.strftime('%Y%m%d')}"
    if any(c.get("displayName") == display for c in creds):
        raise CliError(f"a secret named '{display}' already exists: a rotation already ran today")
    create = ["az", "ad", "app", "credential", "reset", "--id", args.app_id, "--append",
              "--display-name", display, "--years", str(args.years), "--query", "password", "--output", "tsv"]
    raw = s.change(create, secret_output=True)
    store = ["az", "keyvault", "secret", "set", "--vault-name", args.vault, "--name", args.secret_name,
             "--encoding", "utf-8", "--output", "none", "--file"]
    if raw is None:
        s.change(store + ["<temp-file>"])
        s.out("   next: deploy from Key Vault, verify sign-ins use the new key id, then `delete` the old one.")
        return
    value = raw.strip()
    raw = None
    if not value:
        raise CliError("az returned an empty password (nothing stored)")
    new_ids = [c.get("keyId") for c in list_creds(s, args.app_id) if c.get("displayName") == display]
    with secret_tempdir() as tmp:
        path = write_secret_file(tmp, "value.txt", value)
        value = None
        try:
            s.change(store + [path])
        except CliError:
            for kid in new_ids:
                s.out(f"   store failed: deleting the new secret {kid} so no unrecorded secret exists")
                s.change(["az", "ad", "app", "credential", "delete", "--id", args.app_id, "--key-id", kid])
            raise
    s.out(f"   appended secret {', '.join(new_ids) or display} and stored it in {args.vault}/{args.secret_name}")
    s.out("   next: deploy, verify, observe, then `delete` the old key id.")


def do_delete(s: Session, args, creds):
    ids = [c.get("keyId") for c in creds]
    if args.key_id not in ids:
        raise CliError(f"key id {args.key_id} not found on this app")
    if len(ids) < 2:
        raise CliError(f"{args.key_id} is the only client secret: deleting it is an outage. Create and "
                       "deploy the replacement first.")
    s.change(["az", "ad", "app", "credential", "delete", "--id", args.app_id, "--key-id", args.key_id])
    s.out("   rollback: none - a deleted client secret cannot be restored; `create` a new one if needed.")


def build_parser():
    p = argparse.ArgumentParser(description="Two-slot client secret rotation (preview by default).")
    p.add_argument("phase", choices=["status", "create", "delete"])
    p.add_argument("--app-id", required=True)
    p.add_argument("--key-id")
    p.add_argument("--vault")
    p.add_argument("--secret-name")
    p.add_argument("--years", type=int, default=1)
    p.add_argument("--apply", action="store_true")
    return p


def main(argv=None, runner=None, out=print, today=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.phase == "delete" and not args.key_id:
            raise UsageError("delete needs --key-id <old key id>")
        if args.phase == "create" and not (args.vault and args.secret_name):
            raise UsageError("create needs --vault and --secret-name: the value goes straight into Key Vault")
        if not 1 <= args.years <= 2:
            raise UsageError("--years must be 1 or 2; short-lived secrets are the point of rotating")
        s = Session(runner, apply=args.apply, out=out)
        banner(out, f"client secret ({args.phase})", FEDERATION, args.apply)
        creds = list_creds(s, args.app_id)
        print_creds(s, creds)
        if args.phase == "create":
            do_create(s, args, creds, today or dt.date.today())
        elif args.phase == "delete":
            do_delete(s, args, creds)
        return 0
    except UsageError as exc:
        print(f"rotate_sp_secret: {exc}", file=sys.stderr)
        return 2
    except CliError as exc:
        print(f"rotate_sp_secret: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
