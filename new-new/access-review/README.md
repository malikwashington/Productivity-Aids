# Access Review

Periodic access review over one normalised entitlements CSV: diff against the last attested baseline,
unused grants, review packets per owner, a hash-bound attestation, and break-glass coverage.

**Technology:** Python 3.9+ (standard library only); vendor exporters call `aws`, `az`, `gcloud`

## Why

Answers *"who can do what, where, and has anyone signed off on it?"*. An access review usually
means a spreadsheet emailed around once a year, signed by someone who skimmed it, and impossible to
compare with last year's. This makes it a repeatable artefact:

- one CSV shape for every cloud, so the review is the same wherever you are dropped in;
- an attestation is a **sha256 over the reviewed set**, so "approved" is bound to exactly the
  grants that were seen. Add one grant and `diff` shows it, along with the fact that it is unreviewed;
- unused access is proposed for removal by the tool, so the reviewer only has to decide;
- break-glass use is checked against its records automatically rather than discovered at audit.

```
reviewed_set_sha256 = sha256(sorted "principal|principal_type|role|scope|tenant|env|granted_at" lines)
```

`last_used` is not in the hash, because it changes daily and is not a grant.

## Usage

```bash
# 1. export and normalise (per vendor; see aws/ azure/ gcp/ commands.md)
python aws/normalize_aws.py --auth-details auth.json --credential-report report.csv \
  --scope-map scope_map.json --out entitlements.csv

# 2. what changed since the last sign-off (exit 1 on any change, or when there is no baseline)
python access_review.py diff --config access-review.json

# 3. what nobody uses (exit 1 if any)
python access_review.py unused --config access-review.json --days 90

# 4. one packet per owner
python access_review.py packet --config access-review.json --out review/
python access_review.py packet --config access-review.json --owner tenant-a-prod-owner

# 5. once the owners have decided and the removals are applied, re-export, then sign off
python access_review.py attest --config access-review.json --by security-reviewer --date 2026-12-18

# break-glass: every use needs a record whose window contains it
python access_review.py break-glass --config access-review.json
```

Try it on `example/`: `cd example && python ../access_review.py unused --config access-review.json`.

### Inputs

**Entitlements CSV**, with exactly these columns (also read by `../segregation-check`):

| Column | Meaning |
|---|---|
| `principal` | user, group, role or service identity (ARN, UPN, email) |
| `principal_type` | `human` or `service` |
| `role` | the role or policy granted |
| `scope` | account, subscription or resource path, or project |
| `tenant`, `env` | the boundary the scope belongs to (from the normaliser's `--scope-map`) |
| `granted_at` | ISO date or datetime; empty if the platform does not record it |
| `last_used` | ISO date or datetime; empty means never used, or unknown |

A grant's identity is `(principal, role, scope, tenant, env)`; a duplicate is a bad input (exit 2).

**Config** (`access-review.example.json`). Relative paths are relative to the config file.

| Key | Meaning |
|---|---|
| `entitlements`, `attestations` | file paths; `attestations` defaults to `attestations.json` beside the CSV |
| `unused_days` | default window for `unused` and the packet flags (90) |
| `owners` | ordered list of `{owner, match}`; the first owner whose `match` fields all equal the row wins. A value ending in `*` is a prefix. If nothing matches, the grant goes to `unassigned`. |
| `break_glass` | `events`, `records` (JSON list or JSONL), `max_window_hours` (4) |

Every flag (`--entitlements`, `--attestations`, `--days`, `--events`, `--records`, `--max-hours`)
overrides its config value. `--as-of YYYY-MM-DD` pins "today" for `unused` and `packet`.

**Vendor normalisers** (each tested on `fixtures/`):

| Folder | Input | Notes |
|---|---|---|
| `aws/` | `get-account-authorization-details` and the credential report | users, groups (inherited as `<policy> via group:<g>`), roles. SSO and federated roles count as human. Service-linked roles are skipped. |
| `azure/` | `az role assignment list --all --include-inherited` | ServicePrincipal and MSI count as service. Last-used comes from an optional sign-in map. |
| `gcp/` | `gcloud asset search-all-iam-policies` | `serviceAccount:` counts as service. Conditions are appended to the role. `allUsers` is skipped. |

`roles/roles.json` holds the vendor-neutral intents (reader, operator, deployer, auditor, break-glass):
what each may and must not do, whether it may be standing in prod, and how often it is reviewed.
`BREAK-GLASS.md` is the time-boxed elevation procedure.

## Output

```
baseline  5da8b07dcc85  attested 2026-09-30 by security-reviewer  (4 grants)
current   9e1f03a4b7c2  (5 grants)
ADDED    new@example.com (human) admin @ 123456789012 [tenant-a/prod]
CHANGED  deploy-bot (service) deployer @ 123456789012 [tenant-a/prod]  granted_at: '2025-01-01' -> '2026-12-01'
2 difference(s) since last attestation
```

- `diff --json out.json` also writes `{added, removed, changed}`.
- `unused` prints `PROPOSE-REMOVE <grant> last used <date> (<n>d ago) | never used`. A grant that has
  never been used is not flagged until the grant itself is older than the window.
- `packet` writes a Markdown table per owner with Keep / Remove columns and flags: `UNUSED`,
  `NEW since last attestation`, and `human prod write`.
- `attest` appends `{sha256, by, date, recorded_at, count, source, prev_sha256, rows}` to
  `attestations.json`. The embedded rows are the next diff baseline, and `prev_sha256` links each
  attestation to the one before. Re-attesting an identical set by the same person on the same date
  does nothing.
- `break-glass` prints `covered` / `UNCOVERED` per event, plus `OVERLONG`, `NO-TICKET`,
  `NO-APPROVER` and `SELF-APPROVED` per record.

Exit codes: 0 clean, 1 finding, 2 bad input.

## Notes

- **Order matters.** Apply removals, re-export, then attest. Attesting the pre-removal set signs
  off on access you have just decided to take away.
- `attest` records who and when; it does not authenticate the reviewer. Commit `attestations.json`
  (or put it under `../deploy-evidence`) so the history cannot be rewritten quietly.
- The vendor commands in `*/commands.md` were **not executed here**. The normalisers are tested
  against hand-built fixtures in the documented CLI output shape. Check them against one real
  export before relying on them.
- Platform limits are carried through rather than hidden. AWS records no attach time (`granted_at`
  is the principal's CreateDate). Azure and GCP record no last-used date in RBAC/IAM. Group grants are one row:
  review group membership separately.
- The `human prod write` flag is a name heuristic (`admin|owner|write|deploy|operator`). Use
  `roles/roles.json` intents as role names where you can, so the heuristic becomes exact.
