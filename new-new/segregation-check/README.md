# Segregation Check

Proves isolation between tenants and between environments. You declare the intended model once, and an
exported inventory is then checked against it. Negative probes confirm the platform really refuses.

**Technology:** Python 3.9+ (stdlib only); vendor normalisers read `aws` / `az` / `gcloud` CLI JSON;
Terraform guardrails (not executed)

## Why

Answers *"can you show me that tenant A cannot reach tenant B, and that prod cannot leak into dev?"*.
The usual answer is an architecture diagram, but a diagram is only what was intended. Isolation
actually breaks in many small places:
- a peering someone added for a migration,
- a bucket policy granted to a vendor account,
- a snapshot shared to dev "just once",
- a CI role that deploys to every tenant,
- a KMS key that two tenants both use.

This tool turns the diagram into a **declared model** (`segregation.json`) and checks real
configuration against it. **Anything not declared is denied.** For every tenant × env cell, the
report gives a verdict and the evidence it was judged on: the input files and their sha256.

## Usage

```bash
# 1. export (read-only CLI calls; see aws|azure|gcp/commands.md) and normalise
python aws/normalize_aws.py     --in export/aws   --out inventory.aws.json
python azure/normalize_azure.py --in export/azure --out inventory.azure.json
python gcp/normalize_gcp.py     --in export/gcp   --out inventory.gcp.json --org-domain example.com

# 2. check against the model (exit 1 on any violation)
python segregation_check.py check --model segregation.json \
  --inventory inventory.aws.json --inventory inventory.azure.json \
  --access-review ../access-review/entitlements.csv \
  --ledger ../deploy-evidence/evidence/ledger.jsonl \
  --out report/

# 3. negative tests: preview, then attempt the cross-boundary reads for real
python segregation_probe.py --config probes.json
python segregation_probe.py --config probes.json --apply --evidence report/probe-evidence.jsonl

# try it on the bundled examples
python segregation_check.py check --model segregation.example.json --inventory example/inventory.clean.json
python segregation_check.py check --model segregation.example.json --inventory example/inventory.leaky.json --out example/out
```

### Inputs

**The model** (`segregation.example.json`):

| Key | Meaning |
|---|---|
| `tenants`, `envs`, `prod_envs` | the axes of the matrix; `prod_envs` defaults to `["prod"]` |
| `cells[]` | `{tenant, env, account, tier}`. `account` is the AWS account id, Azure subscription id, or GCP project id. |
| tier **T1** | the cell has a dedicated account. No other cell may use it. |
| tier **T2** | shared account, but the cell names its dedicated `networks`, `kms_keys` and `roles`. Those ids are how objects inside the shared account are attributed to the cell. |
| tier **T3** | shared data plane separated by row-level security. Requires a `justification` and a `db_policy_evidence` file (the exported DB policies), which is hashed into the cell's evidence. |
| `platform_accounts[]` | in-org accounts that are not tenant cells (network hub, logging). Paths *through* them are still followed. |
| `data_classes` | the classes allowed in each env. `prod_only_classes` (default `restricted`) must not appear in a non-prod env. |
| `flows[]` | declared exceptions: `{id, kind: network\|data\|access, from, to, redaction?, via, justification}`. An endpoint is `{tenant, env}` (`*` allowed), `{account}` or `{network}`. Network flows match in both directions; data and access flows match in the declared direction only. A prod→lower data flow may name `redaction_manifest` (a path relative to the model, written by `../redact columns --source-env prod --target-env <env>`): the manifest must be `kind: redaction-manifest`, its `flow.source_env`/`target_env` must equal the flow's envs, and it must list hashed outputs. It is then hashed into both cells' evidence; if it fails, the flow does not count as a redaction flow. Set top-level `require_redaction_manifest: true` to make the manifest mandatory for every prod→lower flow. |
| `break_glass_principals` | exempt from the IAM span and key checks. Their *use* is audited by `../access-review break-glass`. |
| `tag_keys`, `sod.conflicting_roles` | tag names, and role-name fragments that one principal must not hold together |

**The inventory** (normalised JSON; produced by the vendor normalisers or written by hand). Each key
is a list, and `merge` concatenates several inventories:

| Key | Shape |
|---|---|
| `accounts` | `{id, name?, provider?}` |
| `principals` | `{id, type: human\|service, account (home), grants: [{account, level: read\|write\|admin, tenant?, env?, via?}]}` |
| `resource_policies` | `{resource, owner_account, grants: [{principal, principal_account, conditions?, service?, org_wide?}]}` |
| `network_edges` | `{id, type: peering\|transit\|vpn\|private_endpoint\|shared_vpc, a: {network, account}, b: {network, account}}` |
| `networks` | `{id, account, tags}` (optional; used to attribute networks by tag) |
| `data_movements` | `{id, kind: replication\|snapshot_share\|clone\|backup_copy\|etl, source: {resource?, account, tenant?, env?}, target: {...}, data_class?}`. `target.account = "all"` means public. |
| `kms_keys` | `{id, account, tags?, users: [{principal, account, service?, conditions?}]}` |
| `resources` | `{id, account, tags}` |

Optional inputs for the SoD check:
- `--access-review`: the `../access-review` entitlements CSV (`principal, principal_type, role, scope, tenant, env, ...`).
- `--ledger`: the `../deploy-evidence` ledger.

## Output

- stdout: one `FAIL <check> [cells] message` line per violation, then a verdict.
- `--out` writes `segregation-report.json`, `.md` and a self-contained `.html`. Each contains:
  - **the tenant × env matrix**: each cell shows tier, PASS/FAIL, violation count, the failed checks, and evidence (each input file with its sha256, plus the T3 policy file);
  - **the violation list**;
  - **the inputs table**: every file the verdict rests on, with its full sha256.
- `segregation_probe.py --apply` appends to the evidence JSONL one row per attempt. Each row records the timestamp, canary, cell,
  role, argv, exit code, the outcome (`DENIED` = pass, `ALLOWED` = FAIL, `INCONCLUSIVE` = FAIL),
  the matched denial pattern, and `output_sha256`. The output itself is never stored, because an
  allowed read may have returned real data.

Exit codes: 0 isolation holds, 1 any violation, 2 bad model or inventory.

## Auditor narrative: what each check proves, and what it cannot

| Check | Proves (for the exported state) | Cannot prove |
|---|---|---|
| **tier** | The declared design is internally consistent: T1 accounts are not shared, T2 cells name their own network, key and roles, and T3 cells have a justification and a hashed DB policy export. No account mixes prod with non-prod, no restricted data class is allowed outside prod, and every declared prod→lower data flow claims redaction. | That the T3 row-level policies are *effective*. The tool hashes the export; a DB test (or a probe) has to exercise them. |
| **coverage** | Every declared account was exported, and every exported account is declared. A cell with no evidence fails; it does not pass by default. | That the export captured every region, or every resource type inside an account. |
| **iam** | No non-break-glass principal holds grants in two tenants, or in both prod and non-prod. No human has standing write or admin in prod. No foreign principal holds a grant. An account-wide grant in a shared (T2) account counts as touching every tenant in it. | Effective permissions. Grant levels come from role and policy *names* (fail closed: unknown counts as write), not from evaluating policy documents, permission boundaries, SCPs or session policies. Group membership is not expanded. |
| **resource** | No resource policy grants a foreign account, and none crosses a boundary without a declared access flow. Wildcard principals carry an org or account condition. Nothing is public. Nothing is shared org- or OU-wide. | That a condition's *value* is correct: an `aws:PrincipalOrgID` naming the wrong org passes. Resource types the normaliser does not export are not checked. |
| **network** | BFS over every exported edge. There is no path between tenants, or between prod and non-prod, through hubs, transit gateways or VPNs, unless a flow declares it. Edges to unknown or foreign networks are flagged. | Routing and firewalls. A path is reported where edges exist, even if route tables or security groups block it (fail closed). By default traversal stops at another cell's network; `--transitive` also traverses through cells. DNS, internet egress and service-endpoint paths are not modelled. |
| **data** | Every cross-boundary replication, snapshot share, clone, backup copy or ETL connection matches a declared flow. Prod→non-prod is allowed **only** as `etl` through a flow marked `redaction: true`; a raw copy never qualifies. Movements to foreign or public targets fail. Data classes are respected. | That the redaction actually redacts. Pair this with a data-sanitation module and probes on the output. Movements the platform does not expose (a person downloading a file) are invisible. |
| **keys** | No KMS key is usable by principals on the other side of a boundary, or by foreign accounts. | Grants created at run time (`kms:CreateGrant`) unless they were exported. The AWS SCP guardrail prevents foreign grants. |
| **tags** | Tenant and env tags agree with the account's cell, and `data_class` is allowed in that env. Untagged resources in tenant accounts fail. | That tags describe the data correctly. A tag is a claim made by whoever created the resource. |
| **sod** | From the entitlements CSV: no cross-boundary principals, no standing human prod roles, no conflicting role pairs. From the ledger: the chain is intact, nobody approved their own deploy, no approval came after the deploy (`approved_at` / `checked_at` against `deployed_at`, compared as instants, so `Z` and `+hh:mm` offsets both work; a time present but unreadable is bad input, exit 2), and no deploy identity crossed a boundary. | That approvers were independent in fact, as opposed to just having different names. |
| **probe** | The platform actually *refused* specific cross-boundary reads, at a stated time and with a recorded command. An unrecognised error is `INCONCLUSIVE` and fails: it proves nothing. | Anything beyond the canaries you place. A probe is a sample, not an enumeration. |

Overall: this is evidence about **configuration at export time**. Re-run it on a schedule and keep
the reports. A pass is meaningful only alongside the inputs table (which files, which hashes),
and only for the accounts, regions and resource types that were exported.

## Vendor material

| Folder | Contents |
|---|---|
| `aws/` | `commands.md` (organizations, `get-account-authorization-details`, bucket policy + replication, key policy, VPC peering, TGW attachments, RDS snapshot attributes, RAM shares, tagging); `normalize_aws.py` + `fixtures/`; `guardrails/scp.tf` (deny RAM external sharing, deny snapshot sharing except exempt roles, deny `kms:CreateGrant` to foreign accounts, require tags) |
| `azure/` | `commands.md` (role assignments, vnets with peerings, private endpoints, resources); `normalize_azure.py` + `fixtures/`; `guardrails/policy.tf` (deny peering outside the allowed subscriptions, require tags) |
| `gcp/` | `commands.md` (asset IAM search, network peerings, shared VPC); `normalize_gcp.py` + `fixtures/`; `guardrails/org_policy.tf` (`iam.allowedPolicyMemberDomains`, `compute.restrictSharedVpcHostProjects`, `storage.publicAccessPrevention`) |

The normalisers are tested only against hand-built fixtures in the documented CLI output shape.
**No CLI command and no Terraform was executed here.** Check one real export against the fixture
shape before relying on the normalisers. Plan the Terraform in a sandbox org first: SCPs and org
policies can block legitimate work.

## Notes

- Fail closed throughout:
  - an unknown policy level counts as write;
  - a shared account with no narrowing evidence counts as every cell in it;
  - a network edge counts as a path;
  - a declared account with no inventory fails.
- Break-glass principals are exempt here, because their *standing* existence is intended. Every
  *use* must match a record: run `../access-review/access_review.py break-glass`.
- Network ids in the model must match the normaliser's form: AWS `vpc-…`, Azure the full lower-case
  ARM id, GCP `projects/<p>/global/networks/<n>`.
- Probe argv is run without a shell. Point each attempt at a CLI profile or identity for the role
  under test; credentials never go in `probes.json`.
