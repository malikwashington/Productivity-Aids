# CI OIDC Federation

Keyless CI-to-cloud credentials, with a linter for the trust policies and a separation-of-duties check for the environments that gate them.

**Technology:** Python 3.9+ (standard library only), bash, Terraform (AWS / Azure / GCP), GitHub Actions, GitLab CI, Azure DevOps

## Why

Answers *"which pipelines can actually assume this role, and can one person push to prod alone?"*

A long-lived cloud key in CI is the credential every locked-down estate wants gone. OIDC federation
removes it: the CI system mints a short-lived token per job, and the cloud trusts tokens that match a
condition. The condition is now the password. `repo:org/*` or `refs/heads/*` gives that password to
every fork-born branch and every repository in the org. These mistakes are easy to make and look
harmless in review. `trust_lint.py` makes them fail the build.

Federation removes the key, but not the person. If the people who approve production can also
deploy it, approval is theatre. `sod_check.py` proves the environment that gates the apply role
really separates the two.

## Usage

```bash
# lint what is deployed (or the Terraform output before it is)
aws iam get-role --role-name <prefix>-deploy-apply --query Role.AssumeRolePolicyDocument > apply.json
az identity federated-credential list -g <rg> --identity-name <prefix>-deploy-prod > azure.json
gcloud iam workload-identity-pools providers describe github --location global --workload-identity-pool ci --format json > gcp.json
python trust_lint.py apply.json azure.json gcp.json --protected-env prod

# separation of duties on the CI side
gh api repos/<org>/<repo>/environments > envs.json      # then add "groups" (team members) - see sod-export.example.json
python sod_check.py --export envs.json --prod-env prod
```

Stand-up order:

1. `aws|azure|gcp/terraform/`: apply once with an admin identity. This creates the plan and apply
   identities. The `terraform.tfvars.example` in each folder lists every input.
2. `ci/github-actions/environment-prod.json` and `branch-protection.json`: apply each with `gh api -X PUT`.
3. Copy `ci/oidc-login.sh` plus the CI file for your system. Set the identifiers (role ARN, client id,
   provider name) as CI **variables**, not secrets; they are not secret.
4. Run `trust_lint.py` and `sod_check.py` in CI on every change to the trust or the environments.

### Inputs

`trust_lint.py` files hold a raw document, a wrapper or a list of wrappers. See `ci-oidc-federation.example.json`.

| Shape | Source |
|---|---|
| AWS trust policy `{"Statement": [...]}` | `aws iam get-role ... --query Role.AssumeRolePolicyDocument` |
| Azure federated credential(s) `{name, issuer, subject, audiences}` (or Graph `{"value": [...]}`) | `az identity federated-credential list`, `az ad app federated-credential list` |
| GCP provider `{name, attributeCondition, oidc.allowedAudiences}` | `gcloud iam workload-identity-pools providers describe --format json` |
| wrapper `{kind, name, purpose: plan\|apply, document, bindings}` | Adds the purpose, which would otherwise be inferred from `apply`/`plan` in the name. Adds GCP impersonation members: `principal://.../subject/<sub>` or `principalSet://...`. |

| `trust_lint` flag | Meaning |
|---|---|
| `--protected-env` | environments that have required reviewers (default `prod`, `production`); repeatable |
| `--format` | `md` (default) or `json` |

`sod_check.py --export` takes the normalised shape (`sod-export.example.json`) or the raw GitHub
`environments` API output. `groups` maps `team:<slug>` to logins or nested teams. Nested teams are expanded.

## Output

`trust_lint.py` fails (exit 1) on any of these:

| Code | Meaning |
|---|---|
| `NO_CONDITION` | web-identity trust with no Condition, `Principal: "*"`, GCP provider with no attribute condition |
| `WILDCARD_REPO` | `repo:org/*`, owner-only GCP condition, pattern-matched repository |
| `WILDCARD_REF` | `repo:o/r:*`, `ref:refs/heads/*`, `assertion.ref.startsWith(...)`, Azure flexible claims expression |
| `NO_SCOPING` | repository pinned but any branch/tag/PR may assume; `principalSet` over a whole repository |
| `MISSING_AUD` | no `:aud` condition, empty `audiences`, no `allowedAudiences` |
| `STRINGLIKE_NO_GLOB` | `StringLike` with no wildcard in the value: use `StringEquals`, which cannot be widened by accident |
| `APPLY_NOT_PROTECTED` | an apply trust not bound to `environment:<protected env>` |

`sod_check.py` reports `error` for `PROD_ENV_MISSING`, `PROD_NO_REVIEWERS`,
`SELF_REVIEW_ALLOWED`, `APPROVER_IS_DEPLOYER` (it names the users) and `UNKNOWN_GROUP` (it cannot
prove who is in a group it cannot see). It reports `warn` for `SINGLE_APPROVER` and `NO_BRANCH_POLICY`.

Both tools exit 0 when clean, 1 on findings or errors, and 2 on unreadable input.

### What ships

| Path | Content |
|---|---|
| `aws/terraform/` | OIDC provider; `deploy-plan` role (ReadOnlyAccess + state read, explicit deny on secret reads); `deploy-apply` role with a **permission boundary** that also caps any role it creates and denies removing itself; `StringEquals` on `aud` and `sub` |
| `azure/terraform/` | one user-assigned identity **per environment**, one federated credential per identity (`environment:<env>`), role assignments at the scope you give; a Reader-only plan identity for pull requests; state-container data-plane roles |
| `gcp/terraform/` | workload identity pool and provider whose `attribute_condition` pins repository **and** numeric owner id; plan and apply service accounts impersonable only by **exact subjects** |
| `ci/oidc-login.sh` | token, then `aws sts assume-role-with-web-identity` / `az login --federated-token` / `gcloud auth login --cred-file`; credentials go to job-temp config dirs, never echoed |
| `ci/github-actions/` | `deploy.yml` (plan on PR, apply via `environment: prod`, `id-token: write` per job), `branch-protection.json`, `environment-prod.json` |
| `ci/gitlab/`, `ci/azure-devops/` | the same flow with `id_tokens` / a federated service connection and the pipeline OIDC endpoint |

## Notes

- **The Terraform was not executed.** Terraform is not installed in the authoring environment. Run `terraform init && terraform validate && terraform plan`
  first, and feed the `trust_policies` output (AWS) to `trust_lint.py` in the same PR.
- The subject shapes are GitHub's defaults. If the org customises the OIDC subject template
  (`gh api repos/<o>/<r>/actions/oidc/customization/sub`), update the Terraform subjects to match. The
  lint reads whatever the subject actually says.
- Azure DevOps subjects (`sc://org/project/connection`) are opaque, so the lint does not judge them. There,
  the protection is the Environment's approvals and the service connection's pipeline permissions.
- GCP: the pool condition admits the repository, and the bindings narrow it to exact subjects. Pass the
  bindings in a wrapper; without them the lint asks the condition alone to scope ref or environment.
- The `oidc-login.sh` vendor steps need the vendor CLIs on the runner. Only `bash -n` was run here.
  No live token exchange was tested. The action SHAs were not checked online from this machine,
  so confirm them against the upstream tags before first use.
