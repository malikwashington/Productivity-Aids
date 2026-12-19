# TF Bootstrap

Render one backend per tenant and env, prove a Terraform root is pinned and locked for every platform, and install providers from an offline mirror.

**Technology:** Python 3.9+ (standard library only), Terraform (AWS / Azure / GCP), bash, PowerShell

## Why

Answers *"is this Terraform root safe to run on someone else's machine, and on CI?"*

The first day of a new project is where the expensive mistakes get made: state in a local file,
prod and dev in one bucket, a `>= 5.0` provider that upgrades itself in the middle of a release, a
lock file generated on a Windows laptop that breaks Linux CI the first time it installs from a
mirror. None of these are hard to fix. They are hard to notice, and painful to undo once state
exists. This module gives you a correct first day from one config file.

## Usage

```bash
python tf_bootstrap.py render --config tf-bootstrap.json --out infra/envs     # backend.hcl per tenant/env
python tf_bootstrap.py check  --dir infra/envs/<tenant>/prod --config tf-bootstrap.json
python tf_bootstrap.py check  --dir infra/envs/<tenant>/prod --mirror-dir /opt/terraform/providers \
                              --platform linux_amd64 --platform windows_amd64        # exact per-platform check
python tf_bootstrap.py mirror --config tf-bootstrap.json --out tools/terraform  # terraform.rc + mirror.sh/.ps1
```

### Two-step bootstrap (the chicken and the egg)

The state bucket cannot hold the state of the Terraform that creates it, at least not at first. So:

1. `cd aws|azure|gcp && cp terraform.tfvars.example terraform.tfvars`, edit, then
   `terraform init && terraform apply`. State is **local** for this one apply. Do not commit it.
2. Copy the `backend_hcl` output into `tf-bootstrap.json` `state.<tier>`. Run `render`, then
   `cp backend.tf.example backend.tf` and
   `terraform init -migrate-state -backend-config=backend.hcl`. The bootstrap's own state now lives in
   the bucket it created. Delete the local `terraform.tfstate*` once `terraform plan` shows no changes.

Run the bootstrap once per **tier per tenant**: a prod account/subscription/project and a non-prod one.
**One state per env per tenant, and never prod and non-prod in one bucket.** `render` refuses a config
that would put two tenant/env pairs on one key, or prod and non-prod in one bucket/storage account,
unless `allow_shared_state_location` is set, which should come with a written reason.

### Inputs

`tf-bootstrap.example.json`:

| Key | Meaning |
|---|---|
| `project`, `tenants`, `envs`, `prod_envs` | the matrix to render; `prod_envs` decides the `prod` / `nonprod` tier |
| `backend` | `s3` \| `azurerm` \| `gcs` |
| `state` | layered settings: `default` → `prod`/`nonprod` → `<env>` → `<tenant>/<env>`; strings may use `{project} {tenant} {env} {tier}` |
| `key_template` | default `{project}/{tenant}/{env}/terraform.tfstate` (gcs uses the directory as `prefix`) |
| `lock_platforms` | platforms the lock file must cover (default `linux_amd64`, `windows_amd64`, `darwin_arm64`) |
| `mirror.path`, `mirror.include`, `mirror.allow_direct` | filesystem mirror; with `allow_direct` false (default) nothing is downloaded |

`render` fails on leftover `<placeholders>` and on missing required backend keys.

## Output

- `render`: `<out>/<tenant>/<env>/backend.hcl`. S3 gets `encrypt = true` and `use_lockfile = true`
  (S3-native locking, Terraform 1.10+, so no lock table). azurerm gets `use_azuread_auth = true`.
- `check` prints one line per finding. Exit codes: 0 clean, 1 findings, 2 bad input.

| Code | Meaning |
|---|---|
| `NO_REQUIRED_VERSION` / `LOOSE_REQUIRED_VERSION` | `required_version` missing, or not `x.y.z` / `= x.y.z` / `~> x.y[.z]` |
| `UNPINNED_PROVIDER` / `LOOSE_PROVIDER` | provider without a version, or with `>=` / ranges |
| `NO_LOCK_FILE` / `NOT_LOCKED` / `UNDECLARED_PROVIDER` | lock file missing, a declared provider not locked, a locked provider nothing pins |
| `LOCK_OUT_OF_RANGE` | the locked version does not satisfy the pin |
| `PLATFORM_HASH_MISSING` | fewer `h1:` hashes than platforms. With `--mirror-dir` it is exact: each platform's package `h1:`/`zh:` is computed and must be in the lock. The fix is printed (`terraform providers lock -platform=...`) |
| `MIRROR_MISSING` | the mirror lacks the locked version for a platform |

- `mirror`: `terraform.rc` (set `TF_CLI_CONFIG_FILE` to it) with `provider_installation { filesystem_mirror }`.
  It also writes `mirror.sh` / `mirror.ps1`, which run `terraform providers mirror` and then
  `terraform providers lock -fs-mirror` for every platform on a connected machine. Copy the mirror inward.

### Vendor Terraform (bootstrap roots)

| Folder | Creates |
|---|---|
| `aws/` | state bucket (versioning, SSE-KMS with its own rotating key, public access block, owner-enforced, TLS-only + TLS 1.2 + right-key policy, old-version expiry, `prevent_destroy`); account S3 public access block; EBS default encryption; multi-region CloudTrail with log validation into a KMS-encrypted log bucket; Budgets alarm (80% forecast, 100% actual); Access Analyzer |
| `azure/` | state storage (versioning, change feed, blob and container soft delete, **shared keys disabled**, TLS 1.2, no public blobs, network deny-by-default, delete lock, container-scoped data role); Activity Log → Log Analytics; blob access logs; consumption budget |
| `gcp/` | GCS state bucket (versioning, uniform access, public access prevention, soft delete, optional CMEK, version cap); Data Access audit config for storage, IAM, STS; billing budget |

Each folder has a `layout.md` showing the OU, management-group or folder hierarchy split by environment and tenant.

## Notes

- **The vendor Terraform was not executed.** Terraform is not installed in the authoring environment.
  Run `terraform init && terraform validate && terraform plan` (and `policy-check`) before the first apply.
  The test suite does check that every vendor root pins `required_version` and its providers.
- The `h1:` algorithm here is Go's `dirhash` Hash1 over the zip's files. It is unit-tested against
  that definition, not against a real provider package. Confirm one real package before relying on
  `--mirror-dir` in a gate.
- `check` looks at the root module only. Child modules should declare minimum versions (`>=`); the root pins.
- Azure: `azurerm_storage_container` uses `storage_account_id` (provider 4.9+). On older 4.x use
  `storage_account_name`. The provider is set to `storage_use_azuread = true` because shared keys are off.
