# Naming & Tagging

Builds resource names from one convention, then checks names and tags (including a Terraform plan) against that convention and each vendor's limits.

**Technology:** Python 3.9+ (stdlib only). Terraform ≥ 1.3 for the locals-only module in `terraform/`.

## Why

Answers *"does every resource this change creates follow our naming convention, fit the vendor's
name rules, and carry the tags that say who owns it, what data it holds and when it expires?"*

Names and tags are the cheapest controls there are, and the ones that cost the most to fix later.
Renaming a storage account means recreating it, and an untagged resource is the one nobody claims
when the bill or the audit arrives. This module gives you one convention, rendered correctly for
each vendor kind, and a plan-time gate that fails the pipeline before `apply` instead of after.

```
pattern: {org}-{app}-{env}-{region}-{component}-{nn}      ex-billing-dev-use1-api-01
Azure storage account (no separators allowed)             exbillingdeveusdata01
BigQuery dataset (underscores)                            ex_billing_dev_usc1_raw_02
```

## Usage

```bash
# Build a name. Exit 1 if the result breaks the vendor limits.
python naming_tagging.py name --config naming-tagging.json --vendor azure --kind storage_account \
    --env dev --region eastus --component data --nn 1

# Gate a Terraform plan in CI.
terraform plan -out tfplan && terraform show -json tfplan > plan.json
python naming_tagging.py check --config naming-tagging.json --plan plan.json

# Check one name, or a list of "<vendor> <kind> <name>" lines.
python naming_tagging.py check --config naming-tagging.json --vendor azure --kind key_vault --name ex-billing-dev-eus-kv-01
python naming_tagging.py check --config naming-tagging.json --names names.txt
```

Terraform callers use the module in `terraform/`. `module.naming.name`, `name_compact` and `name_snake` supply the names;
`default_tags` feeds the AWS provider `default_tags` and Azure `tags`; `labels` feeds GCP labels.
See `terraform/example.tf.txt`.

### Inputs

| Config field | Meaning |
|---|---|
| `pattern` | placeholders `{org} {app} {env} {region} {component} {nn}`, or any other `{name}` you define |
| `vars` | fixed segment values, such as `org` and `app`. `--var k=v` overrides them for one call. |
| `segments` | for each segment, either `values` (an allow-list) or `pattern` (a regex). These build the check regex. |
| `region_codes` | vendor region mapped to a short code, e.g. `us-east-1` → `use1`. Keep it in step with `terraform/variables.tf`. |
| `required_tags` | default `owner env tenant cost_center data_class managed_by` |
| `nonprod_required_tags` | default `expires`. Required when the env tag is not in `prod_environments`. |
| `tag_rules` | for each tag, `values` or `pattern`. Use them for the env values, data classes and the date format. |
| `max_expiry_days` | outside production, `expires` may be at most this many days away (default 180) |

| Flag | Meaning |
|---|---|
| `--plan` | `terraform show -json` output. Each create or update of a managed resource is checked. |
| `--today` | pins the date for expiry checks, for reproducible CI and tests |
| `--json` | machine-readable report |

Vendor limits live in `aws/limits.json`, `azure/limits.json` and `gcp/limits.json`. Each file has:

- `kinds`: for each kind, `min`, `max`, `separator`, a full-shape `pattern` and `forbid` sequences.
- `terraform`: maps a resource type to its kind and the attribute that holds the name.
- `tags`: the attribute names, the count, length and charset limits, and reserved prefixes.

Adding a kind only means editing its limits file. Examples it ships with:

- **S3:** 3–63 characters, lowercase, digits, `.` and `-`. No underscores, no `..`, no IP-address shape, no `xn--` prefix.
- **Azure storage account:** 3–24 characters, lowercase letters and digits only.
- **Azure Key Vault:** 3–24 characters, starts with a letter, no `--`.
- **GCP labels:** lowercase letters, digits, `_` and `-`; 63 characters each; 64 labels at most; no `@` or `.` in values.

## Output

```
ERROR aws_s3_bucket.bad  aws s3_bucket: characters/shape not allowed (must match ^[a-z0-9][a-z0-9.-]*[a-z0-9]$)
ERROR aws_s3_bucket.bad  missing required tag 'expires' (env 'dev' is not production)
ERROR google_storage_bucket.landing  env label 'dev' does not match the name's env segment 'test'
WARN  aws_sqs_queue.jobs  name is unknown until apply; name not checked
naming-tagging: 5 checked, 7 error(s)
```

Exit codes: 0 clean, 1 findings, 2 bad config or input.

## Notes

- **Tags in plans.** AWS is checked through `tags_all` when it is present, so tags set by provider `default_tags` count. Azure uses `tags`
  and GCP uses `labels`.
- **Skipped resources.** Data sources, deletes and no-ops are skipped. So are resource types from other providers, such as `random_id`;
  the report counts them in a note.
- **Unknown values.** A name or tag set that stays unknown until apply produces a warning, not an error, so a computed name does not block the plan.
- **Env cross-check.** The env tag must match the env segment parsed from the name. This catches a dev-tagged resource that carries a test name.
  Kinds with no separator, such as storage accounts, cannot be parsed reliably, so their names are only checked against the convention.
- **Expiry dates.** `expires` must be a real date that is not in the past. Outside production it must also be within
  `max_expiry_days`, so non-production resources keep coming back for review.
- **No truncation.** The tool never truncates a name. If a vendor limit is hit, `name` exits 1, and the fix is a shorter code in
  `vars` or `segments`. A silently truncated name loses the segment that made it unique.
- **The Terraform module was not run here,** because Terraform is not installed. The tests check its shape as text: it has the
  outputs and variables, declares no resources or providers, has balanced braces, and its region codes match the example config.
  Run `terraform validate` in your stack. Outside production, its `expires` requirement is enforced by an output `precondition`,
  which needs Terraform 1.2 or later.
