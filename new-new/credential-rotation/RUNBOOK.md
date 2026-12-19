---
title: Two-slot zero-downtime credential rotation
last_updated: 2026-12-18
owner: <role>
applies_to: access keys, client secrets, service-account keys, database passwords, API tokens, TLS certificates
---

# Two-slot zero-downtime credential rotation

## Why

A rotation that replaces a credential in place has a window where consumers hold the old value
and the provider only accepts the new one. That window is the outage. The two-slot pattern avoids
it: for a while, **both** the old and the new credential are valid. Consumers move across, you prove
they have moved, and only then does the old one stop working.

Every step below is reversible except the last. Nothing irreversible happens until the evidence
says nobody is still using the old credential.

**Before you rotate, ask whether the credential should exist at all.** Federation removes a
long-lived secret: workload identity, managed identity, OIDC from CI, attached service accounts.
Rotate only what you cannot yet federate, and record why in the inventory.

## Preconditions

- The credential is in the inventory (`rotation_check.py --inventory`) with an owner and this runbook.
- The provider supports two live credentials at once. Limits: IAM user, 2 access keys; app
  registration, several client secrets; service account, 10 user-managed keys; most databases,
  two users or a dual-password feature. **If it does not support two, stop.** You need a planned
  maintenance window instead, and this runbook does not apply.
- Consumers read the credential from a secret store at start-up or on refresh. They never use a
  copy baked into an image or a config file. A baked-in copy is the most common reason a rotation
  causes an outage.
- You know how to see who is using which credential: last-used timestamps, sign-in logs, or
  database sessions by user.

## two-slot-rotation

| # | Step | Do | Verify | Rollback |
|---|---|---|---|---|
| 1 | **Create new** | Create the second credential (slot B) and write it **directly** into the secret store as a new version. Vendor scripts: `create`. | The store has a new version. The old credential (slot A) still works. | Delete slot B and the new store version. Nothing consumed it yet. |
| 2 | **Deploy** | Roll consumers to the new store version: restart, refresh or redeploy, one ring at a time. | Every instance reports it loaded the new version (version id or hash in health output, never the value). | Point consumers back at the previous store version, which still holds slot A, and redeploy. |
| 3 | **Verify** | Exercise each consumer end to end using slot B. | Slot B's last-used time advances. Slot A's last-used time stops advancing. Error rates are flat. | Same as step 2. Slot A is still fully valid. |
| 4 | **Disable old** | Disable slot A without deleting it. Vendor scripts: `disable` (AWS, GCP). An Azure client secret cannot be disabled, so wait out step 5's observation window first and go straight to step 6. | Slot A is reported inactive or disabled. | Re-enable slot A (`update-access-key --status Active` / `keys enable`). This is instant and lossless. |
| 5 | **Observe** | Wait the agreed window: at least one full business cycle, and longer than the longest batch or cron interval. | No authentication failures that mention slot A. Batch jobs that run rarely have run. | Re-enable slot A, find the straggler, move it to slot B, then restart the window. |
| 6 | **Delete old** | Delete slot A. Vendor scripts: `delete`. They refuse unless slot A is already disabled. | Slot A is gone. The inventory `last_rotated` is updated, and `rotation_check.py` reports ok. | **None.** Deletion is irreversible, which is why steps 4 and 5 exist. If something breaks now, create a new credential (step 1) for the straggler. |

## Certificates

The same pattern applies. Issue the new certificate and key (slot B). Deploy it alongside the old
one, or behind a load balancer with both. Verify with
`rotation_check.py --tls host:port`: the new expiry is served. Remove the old certificate after
the observation window. `rotation_check.py --cert-warn-days` sets how early it warns. Allow at
least the time your issuing process takes, plus one week.

## After every rotation

- Update `last_rotated` in the inventory, and commit it. The inventory is the audit trail.
- If anything went wrong, add the lesson here and change `last_updated`.

## When this does not apply

- The provider allows only one credential at a time. Use a maintenance window and a tested restore.
- The credential is compromised. Revoke it **first** (skip to step 6) and accept the outage.
  Availability does not outrank a leaked key.
