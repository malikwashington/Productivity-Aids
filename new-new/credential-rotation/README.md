# Credential Rotation

Find the credentials and certificates that are overdue for rotation, then rotate them with no outage using the two-slot pattern.

**Technology:** Python 3.9+ (standard library only). The vendor scripts call the `aws`, `az` and `gcloud` CLIs.

## Why

Answers *"which credentials are past due, which are next, and which have nobody watching them?"*.
Most credential incidents are not clever. A key expires on a Friday night. A certificate nobody
owned lapses. A rotation done "in place" breaks every consumer that still held the old value.

The module has three parts:

- **`rotation_check.py`** reads a **metadata-only** inventory and flags each credential as overdue,
  due within N days, missing an owner, or missing a runbook. It also reads certificate expiry from
  a live endpoint (`--tls`) or a PEM file (`--cert-file`), so keys and certificates appear in one
  report. Run it in CI on a schedule. It exits 1 when anything is overdue.
- **`RUNBOOK.md`** is the two-slot zero-downtime procedure: create new, deploy, verify, disable
  old, observe, delete. Every step has a rollback except the last, which is why the last step
  comes last.
- **`aws/`, `azure/`, `gcp/`** are rotation scripts that follow that runbook one phase at a time.
  They preview by default. They never print the new secret. They refuse the unsafe step, such as
  deleting a key that is still active or disabling the only working key.

Every script starts by recommending **federation** (workload identity, managed identity, OIDC from
CI). A credential that does not exist does not need rotating.

## Usage

```bash
# scheduled check: exit 1 if anything is overdue
python rotation_check.py --inventory ops/credentials.json

# certificates from a file, or served by an endpoint (expiry only, chain not trust-evaluated)
python rotation_check.py --cert-file server.pem --cert-warn-days 30
python rotation_check.py --tls api.example.com:443 --tls db.example.com:5432

# all together, as JSON, with a fixed date for a reproducible report
python rotation_check.py --inventory ops/credentials.json --tls api.example.com:443 --today 2026-12-18 --json
```

Vendor rotation. Each phase previews unless you pass `--apply`. Run deploy and verify between phases.

```bash
# AWS IAM user access key (2 slots)
python aws/rotate_iam_access_key.py status  --user <iam-user>
python aws/rotate_iam_access_key.py create  --user <iam-user> --store-id <secret-id> [--store ssm] --apply
python aws/rotate_iam_access_key.py disable --user <iam-user> --key-id <old-key-id> --apply
python aws/rotate_iam_access_key.py delete  --user <iam-user> --key-id <old-key-id> --apply

# Azure app registration client secret (append, never plain reset)
python azure/rotate_sp_secret.py create --app-id <app-id> --vault <vault> --secret-name <name> --apply
python azure/rotate_sp_secret.py delete --app-id <app-id> --key-id <old-key-id> --apply

# GCP service-account key (up to 10 user-managed keys)
python gcp/rotate_sa_key.py create  --sa <sa-email> --secret <secret-name> --apply
python gcp/rotate_sa_key.py disable --sa <sa-email> --key-id <old-key-id> --apply
python gcp/rotate_sa_key.py delete  --sa <sa-email> --key-id <old-key-id> --apply
```

### Inputs

`rotation_check.py`:

| Flag | Meaning |
|---|---|
| `--inventory` | JSON, copied from `credential-rotation.example.json`. Each credential has `id`, `kind`, `owner`, `created`, `rotate_every_days`, `last_rotated`, `runbook`. Extra fields such as `store` (a `secret://` reference) and `notes` are allowed. |
| `--due-within` | days ahead that count as *due soon*. Default: the inventory's `due_within_days`, else 14. |
| `--cert-file` | PEM certificate. The first certificate in the file is read. Repeatable. |
| `--tls` | `host:port`. Reads the served leaf certificate. Repeatable. |
| `--cert-warn-days` | days ahead that count as *due soon* for a certificate (default 30) |
| `--today` | `YYYY-MM-DD`, overrides today's date |
| `--json` | machine-readable output |

Rules applied to each credential:

- The next due date is `last_rotated` (or `created` if it was never rotated) plus `rotate_every_days`.
- A credential with no dates at all is **overdue**, because nobody can prove its age.
- A credential with no `rotate_every_days` is reported as *no policy*.
- An entry with a field named like `value`, `secret`, `password`, `token` or `private_key` is
  **refused** (exit 2). The error names the field but never echoes its contents. The inventory
  must hold metadata only.

## Output

```
OVERDUE   credential  <app>-db-service-password  due 2026-12-17 (-1d)  owner=data-owner
DUE SOON  credential  <app>-ci-deploy-key  due 2026-12-30 (+12d)  owner=platform-owner
ok        credential  <app>-api-client-secret  due 2027-03-01 (+73d)  owner=<role>  [no-runbook]
summary: 1 overdue, 1 due soon, 0 without policy, 1 ok; 0 without owner, 1 without runbook
```

The worst items are listed first. `--json` prints `{"today", "items": [...], "summary": {...}}`.

Exit codes for `rotation_check.py`:

- **0**: nothing is overdue. Due-soon, no-owner and no-runbook are warnings only.
- **1**: a credential is overdue or a certificate has expired.
- **2**: bad input, such as an unreadable inventory, a bad date, a secret-looking field, a duplicate id, or an unreachable `--tls` endpoint.

Exit codes for the vendor scripts:

- **0**: done, or preview only.
- **1**: the step was refused (for example no free slot, the only active key, or a delete before disable), or the CLI failed.
- **2**: bad arguments, or the CLI is not on `PATH`.

## Notes

- **The secret never reaches your terminal, argv or logs.** The vendor CLI's stdout goes to a
  0600 file in a 0700 temp dir. The store reads it through `file://`, `--file` or `--data-file`.
  The file is then overwritten with zeros and deleted in a `finally` block. If storing fails, the
  script deletes the credential it just created, so no unrecorded secret is left valid.
- **Preview is the default.** Read-only `list` calls run so the preview shows the real current
  state. Every create, disable and delete call is only printed until you pass `--apply`.
- **Azure client secrets cannot be disabled.** Disable and delete are one step there. Do the
  observation step first: check sign-in logs for the old key id before you run `delete`.
- **`--tls` checks expiry only.** It turns off certificate verification on purpose, so an endpoint
  behind an internal CA still reports its expiry. Use `env-doctor` to check trust.
- The certificate reader is a small DER parser (about 40 lines) that reads `validity` from the
  certificate. It handles `UTCTime` and `GeneralizedTime`, so dates after 2050 work. The tests
  cross-check it against CPython's own decoder on two fixtures generated with `openssl`: one
  expired and one valid until 2099. The fixtures' private keys were discarded.
- **Not executed here:** none of the vendor scripts has run against a real account, tenant or
  project. Their tests mock the CLI runner and check the argv, the guards, the rollback on a
  store failure, and that the secret is absent from all output. The `aws`/`az`/`gcloud` argument
  shapes follow each CLI's documented commands. Run a `status` phase and a preview in a sandbox
  account before the first `--apply`.
- After a rotation, update `last_rotated` in the inventory and commit it. The inventory is the audit trail.
