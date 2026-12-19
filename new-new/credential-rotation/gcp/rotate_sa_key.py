#!/usr/bin/env python3
"""rotate_sa_key.py - two-slot rotation of a user-managed service-account key through gcloud.

Answers "how do I rotate this service-account key without an outage and without the key file
lingering on disk?". A service account may hold up to 10 user-managed keys, so the new key is
created beside the old one.

    status   list user-managed keys (id, disabled, validity) - read-only
    create   create a key into a private temp dir, add it as a Secret Manager version, wipe the file
    disable  disable the OLD key (reversible: rollback is `keys enable`)
    delete   delete the OLD key - refused unless it is already disabled

Prefer federation: attach the service account to the workload, or use workload identity
federation (CI, other clouds, on-prem) so no key file exists at all. Many organisations block
key creation by policy; if `create` is denied, that is the policy working - federate instead.

Usage:
    python rotate_sa_key.py status  --sa <sa>@<project>.iam.gserviceaccount.com
    python rotate_sa_key.py create  --sa <sa-email> --secret <secret-name> [--project <id>] [--apply]
    python rotate_sa_key.py disable --sa <sa-email> --key-id <old-key-id> [--apply]
    python rotate_sa_key.py delete  --sa <sa-email> --key-id <old-key-id> [--apply]

Inputs:   flags above; gcloud must already be authenticated.
Outputs:  the planned or executed gcloud commands, key ids and states. Never the key material:
          gcloud writes it to a 0700 temp dir, `gcloud secrets versions add --data-file` reads it,
          and the file is overwritten and deleted. If storing fails, the new key is deleted again.
Exit codes: 0 done / preview, 1 refused or CLI failure, 2 bad input or gcloud not on PATH.
Not executed against a real project in this repo; tests mock the runner.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from rotate_common import CliError, Session, UsageError, banner, secret_tempdir  # noqa: E402

FEDERATION = "attached service accounts, or workload identity federation for CI and other clouds."
MAX_KEYS = 10


def proj(args):
    return ["--project", args.project] if args.project else []


def list_keys(s: Session, args):
    out = s.read(["gcloud", "iam", "service-accounts", "keys", "list", "--iam-account", args.sa,
                  "--managed-by", "user", "--format", "json"] + proj(args))
    try:
        keys = json.loads(out or "[]")
    except ValueError:
        raise CliError("gcloud keys list did not return JSON")
    for k in keys:
        k["id"] = str(k.get("name", "")).rsplit("/", 1)[-1]
    return keys


def print_keys(s: Session, keys):
    for k in keys:
        state = "DISABLED" if k.get("disabled") else "enabled"
        s.out(f"   key {k['id']}  {state}  valid {k.get('validAfterTime')} .. {k.get('validBeforeTime')}")
    if not keys:
        s.out("   (no user-managed keys)")


def find(keys, key_id):
    for k in keys:
        if k["id"] == key_id:
            return k
    raise CliError(f"key {key_id} not found on this service account")


def do_create(s: Session, args, keys):
    if len(keys) >= MAX_KEYS:
        raise CliError(f"service account already has {len(keys)} user-managed keys (limit {MAX_KEYS}); "
                       "delete retired keys first")
    store = ["gcloud", "secrets", "versions", "add", args.secret, "--data-file"]
    if not s.apply:
        s.change(["gcloud", "iam", "service-accounts", "keys", "create", "<temp-dir>/key.json",
                  "--iam-account", args.sa] + proj(args))
        s.change(store + ["<temp-dir>/key.json"] + proj(args))
        s.out("   next: deploy from Secret Manager, verify, then `disable` the old key.")
        return
    before = {k["id"] for k in keys}
    with secret_tempdir() as tmp:
        path = os.path.join(tmp, "key.json")
        s.change(["gcloud", "iam", "service-accounts", "keys", "create", path,
                  "--iam-account", args.sa] + proj(args), secret_output=True)
        new_ids = [k["id"] for k in list_keys(s, args) if k["id"] not in before]
        if not os.path.exists(path):
            raise CliError("gcloud reported success but wrote no key file")
        try:
            s.change(store + [path] + proj(args))
        except CliError:
            for kid in new_ids:
                s.out(f"   store failed: deleting the new key {kid} so no unrecorded key exists")
                s.change(["gcloud", "iam", "service-accounts", "keys", "delete", kid,
                          "--iam-account", args.sa, "--quiet"] + proj(args))
            raise
    s.out(f"   created key {', '.join(new_ids) or '(id unknown)'} and added it to secret {args.secret}; temp file wiped")
    s.out("   next: deploy, verify, then `disable` the old key.")


def do_disable(s: Session, args, keys):
    key = find(keys, args.key_id)
    if not [k for k in keys if k["id"] != args.key_id and not k.get("disabled")]:
        raise CliError(f"{args.key_id} is the only enabled key: disabling it is an outage. Create and "
                       "deploy the replacement first.")
    if key.get("disabled"):
        s.out(f"   {args.key_id} is already disabled; nothing to do")
        return
    s.change(["gcloud", "iam", "service-accounts", "keys", "disable", args.key_id,
              "--iam-account", args.sa] + proj(args))
    s.out(f"   rollback: gcloud iam service-accounts keys enable {args.key_id} --iam-account {args.sa}")
    s.out("   next: observe for the agreed window, then `delete`.")


def do_delete(s: Session, args, keys):
    key = find(keys, args.key_id)
    if not key.get("disabled"):
        raise CliError(f"{args.key_id} is enabled: disable it and observe before deleting "
                       "(delete is the only irreversible step).")
    s.change(["gcloud", "iam", "service-accounts", "keys", "delete", args.key_id,
              "--iam-account", args.sa, "--quiet"] + proj(args))
    s.out("   rollback: none - a deleted key cannot be restored; create a new one if needed.")


def build_parser():
    p = argparse.ArgumentParser(description="Two-slot service-account key rotation (preview by default).")
    p.add_argument("phase", choices=["status", "create", "disable", "delete"])
    p.add_argument("--sa", required=True)
    p.add_argument("--key-id")
    p.add_argument("--secret")
    p.add_argument("--project")
    p.add_argument("--apply", action="store_true")
    return p


def main(argv=None, runner=None, out=print) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.phase in ("disable", "delete") and not args.key_id:
            raise UsageError(f"{args.phase} needs --key-id <old key id>")
        if args.phase == "create" and not args.secret:
            raise UsageError("create needs --secret: the key goes straight into Secret Manager")
        s = Session(runner, apply=args.apply, out=out)
        banner(out, f"service-account key ({args.phase})", FEDERATION, args.apply)
        keys = list_keys(s, args)
        print_keys(s, keys)
        {"create": do_create, "disable": do_disable, "delete": do_delete}.get(
            args.phase, lambda *_: None)(s, args, keys)
        return 0
    except UsageError as exc:
        print(f"rotate_sa_key: {exc}", file=sys.stderr)
        return 2
    except CliError as exc:
        print(f"rotate_sa_key: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
