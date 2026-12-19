#!/usr/bin/env python3
"""rotate_iam_access_key.py - two-slot rotation of an IAM user access key through the aws CLI.

Answers "how do I rotate this access key without an outage and without the secret touching my
terminal?". IAM allows two access keys per user: that is the two-slot pattern in RUNBOOK.md.
Each phase is one command; deploy and verify happen between them.

    status   list the user's keys (read-only)
    create   create the second key and store it straight into Secrets Manager or SSM
    disable  set the OLD key Inactive (reversible: rollback re-activates it)
    delete   delete the OLD key - refused unless it is already Inactive

Prefer federation: an IAM role assumed through OIDC / workload identity, or IAM Identity Center
for people, removes the long-lived key entirely. Rotate only what you cannot yet federate.

Usage:
    python rotate_iam_access_key.py status  --user <iam-user>
    python rotate_iam_access_key.py create  --user <iam-user> --store-id <secret-id> [--store secretsmanager|ssm] [--apply]
    python rotate_iam_access_key.py disable --user <iam-user> --key-id <AKIA...old> [--apply]
    python rotate_iam_access_key.py delete  --user <iam-user> --key-id <AKIA...old> [--apply]
    common: [--profile <name>] [--region <region>]

Inputs:   flags above; credentials come from the aws CLI's own configuration (profile / SSO).
Outputs:  the planned or executed aws commands, key ids and states. Never the secret value: it
          goes from the CLI's stdout to a 0600 temp file to the store's file:// argument, and the
          temp file is wiped. If storing fails, the new key is deleted again (no orphan secret).
Exit codes: 0 done / preview, 1 refused or CLI failure, 2 bad input or aws not on PATH.
Not executed against a real account in this repo; tests mock the runner.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from rotate_common import CliError, Session, UsageError, banner, secret_tempdir, write_secret_file  # noqa: E402

FEDERATION = "IAM roles via OIDC/web-identity for workloads, IAM Identity Center for people."
MAX_KEYS = 2


def base(args):
    extra = []
    if args.profile:
        extra += ["--profile", args.profile]
    if args.region:
        extra += ["--region", args.region]
    return extra


def list_keys(s: Session, args):
    out = s.read(["aws", "iam", "list-access-keys", "--user-name", args.user, "--output", "json"] + base(args))
    try:
        return json.loads(out).get("AccessKeyMetadata", [])
    except ValueError:
        raise CliError("aws iam list-access-keys did not return JSON")


def print_keys(s: Session, keys):
    for k in keys:
        s.out(f"   key {k.get('AccessKeyId')}  {k.get('Status')}  created {k.get('CreateDate')}")
    if not keys:
        s.out("   (no access keys)")


def find(keys, key_id):
    for k in keys:
        if k.get("AccessKeyId") == key_id:
            return k
    raise CliError(f"key {key_id} not found on this user")


def do_create(s: Session, args, keys):
    if len(keys) >= MAX_KEYS:
        raise CliError(f"user already has {len(keys)} keys: no free slot. Disable and delete the old "
                       "key first (finish the previous rotation) before creating another.")
    create = ["aws", "iam", "create-access-key", "--user-name", args.user, "--output", "json"] + base(args)
    raw = s.change(create, secret_output=True)
    if raw is None:  # preview: show the store call that would follow
        s.change(store_argv(args, "<temp-file>"))
        s.out("   next: deploy the new key from the store, verify, then `disable` the old key.")
        return
    try:
        key = json.loads(raw)["AccessKey"]
        new_id, secret = key["AccessKeyId"], key["SecretAccessKey"]
    except (ValueError, KeyError, TypeError):
        raise CliError("create-access-key output was not the expected JSON (nothing printed)")
    payload = json.dumps({"aws_access_key_id": new_id, "aws_secret_access_key": secret})
    secret = raw = None  # drop references as early as possible
    with secret_tempdir() as tmp:
        path = write_secret_file(tmp, "value.json", payload)
        payload = None
        try:
            s.change(store_argv(args, path))
        except CliError:
            s.out(f"   store failed: deleting the new key {new_id} so no unrecorded secret exists")
            s.change(["aws", "iam", "delete-access-key", "--user-name", args.user, "--access-key-id", new_id] + base(args))
            raise
    s.out(f"   created key {new_id} and stored it in {args.store}:{args.store_id}")
    s.out("   next: deploy, verify traffic uses the new key, then run `disable` on the old key.")


def store_argv(args, path):
    uri = "file://" + path.replace("\\", "/") if path != "<temp-file>" else "file://<temp-file>"
    if args.store == "ssm":
        return ["aws", "ssm", "put-parameter", "--name", args.store_id, "--type", "SecureString",
                "--overwrite", "--value", uri] + base(args)
    return ["aws", "secretsmanager", "put-secret-value", "--secret-id", args.store_id,
            "--secret-string", uri] + base(args)


def do_disable(s: Session, args, keys):
    key = find(keys, args.key_id)
    others = [k for k in keys if k.get("AccessKeyId") != args.key_id and k.get("Status") == "Active"]
    if not others:
        raise CliError(f"{args.key_id} is the only Active key: disabling it is an outage. Create and "
                       "deploy the replacement first.")
    if key.get("Status") != "Active":
        s.out(f"   {args.key_id} is already {key.get('Status')}; nothing to do")
        return
    s.change(["aws", "iam", "update-access-key", "--user-name", args.user, "--access-key-id", args.key_id,
              "--status", "Inactive"] + base(args))
    s.out(f"   rollback: aws iam update-access-key --user-name {args.user} --access-key-id {args.key_id} --status Active")
    s.out("   next: observe for the agreed window (failed-auth alarms), then `delete`.")


def do_delete(s: Session, args, keys):
    key = find(keys, args.key_id)
    if key.get("Status") != "Inactive":
        raise CliError(f"{args.key_id} is {key.get('Status')}: disable it and observe before deleting "
                       "(delete is the only irreversible step).")
    s.change(["aws", "iam", "delete-access-key", "--user-name", args.user, "--access-key-id", args.key_id] + base(args))
    s.out("   rollback: none - a deleted key cannot be restored; create a new one if needed.")


def build_parser():
    p = argparse.ArgumentParser(description="Two-slot IAM access key rotation (preview by default).")
    p.add_argument("phase", choices=["status", "create", "disable", "delete"])
    p.add_argument("--user", required=True)
    p.add_argument("--key-id")
    p.add_argument("--store", choices=["secretsmanager", "ssm"], default="secretsmanager")
    p.add_argument("--store-id")
    p.add_argument("--profile")
    p.add_argument("--region")
    p.add_argument("--apply", action="store_true")
    return p


def main(argv=None, runner=None, out=print) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.phase in ("disable", "delete") and not args.key_id:
            raise UsageError(f"{args.phase} needs --key-id <old key id>")
        if args.phase == "create" and not args.store_id:
            raise UsageError("create needs --store-id: the new secret goes straight into a store, never to the screen")
        s = Session(runner, apply=args.apply, out=out)
        banner(out, f"IAM access key ({args.phase})", FEDERATION, args.apply)
        keys = list_keys(s, args)
        print_keys(s, keys)
        if args.phase == "create":
            do_create(s, args, keys)
        elif args.phase == "disable":
            do_disable(s, args, keys)
        elif args.phase == "delete":
            do_delete(s, args, keys)
        return 0
    except UsageError as exc:
        print(f"rotate_iam_access_key: {exc}", file=sys.stderr)
        return 2
    except CliError as exc:
        print(f"rotate_iam_access_key: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
