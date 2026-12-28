# Policy Check

Policy-as-code over `terraform show -json`, in plain Python: rules are data, waivers expire, output is Markdown, JSON or SARIF.

**Technology:** Python 3.9+ (standard library only), Terraform plan/state JSON, GitHub Actions

## Why

Answers *"would this plan put anything into the account that we have said we will not allow?"*

Policy engines are the first thing a locked-down estate refuses to install. They are also hard to
vouch for, because the rules live in a language the reviewer does not read. Here the rules are JSON
that reads like a control list: a resource `type` glob, a path, an op and a value, plus a rationale
and generic `controls` tags so the findings map onto whatever framework the client uses. Anything a
data rule cannot express goes in a named function in `rules/custom.py`, and that is still code you
own and can read in five minutes.

Exceptions are a file, not a comment in a PR. Every waiver has an owner, a reason and an expiry
date. **An expired waiver is a failure.** That is the whole point: a waiver nobody reviews quietly
becomes the policy.

## Usage

```bash
terraform plan -out tfplan && terraform show -json tfplan > plan.json

python policy_check.py --plan plan.json --env dev                          # Markdown table, exit 1 at >= high
python policy_check.py --plan plan.json --env prod --waivers waivers.json \
    --sarif policy.sarif --out-json policy.json --fail-on medium
python policy_check.py --list-rules                                        # every loaded rule
```

`ci/github-actions/policy-check.yml` runs plan, then show -json, then the check for each env. It
writes the table to the job summary and keeps the Markdown and SARIF as evidence. It never uploads
the plan JSON, because the plan contains sensitive values.

### Inputs

| Flag | Meaning |
|---|---|
| `--plan` | `terraform show -json` of a plan; state JSON also works (all resources checked as-is) |
| `--env` | environment name (default `dev`); drives `envs` / `not_envs` and `value_by_env` |
| `--rules` | extra rule files, repeatable. Defaults always load `rules/common.json` and `rules/cost.json`, plus `aws/`, `azure/` or `gcp/rules.json` for each provider found in the plan |
| `--no-default-rules` | only the `--rules` files |
| `--waivers` | `{"waivers": [{rule, address, owner, reason, expires}]}`; `rule` and `address` are globs |
| `--fail-on` | `critical` \| `high` (default) \| `medium` \| `low` \| `info` \| `none` |
| `--format`, `--out-md`, `--out-json`, `--sarif` | stdout format, plus optional files |
| `--today` | pin today's date for reproducible evidence and tests |

`policy-check.example.json` shows a local rule and a waiver. Pass the same file to both `--rules` and `--waivers`.

### Rule shape

```json
{"id": "AWS-SG-001", "severity": "critical", "type": "aws_security_group",
 "path": "ingress[*]", "op": "cidr_not_open",
 "value": {"ports": [22, 3389], "cidr_fields": ["cidr_blocks", "ipv6_cidr_blocks"]},
 "rationale": "...", "controls": ["network-segmentation"]}
```

| Field | Meaning |
|---|---|
| `type` | glob or list of globs (`google_*_iam_member`) |
| `path` | JSONPath-lite: `a.b`, `a[*].b`, `a[0]`, `policy\|json.Statement[*]` (parses a JSON string), `@` (the whole resource) |
| `op` | `equals`, `not_equals`, `in`, `not_in`, `exists`, `absent`, `regex`, `not_contains`, `cidr_not_open`, `required_tags` |
| `value` / `value_by_env` | the expected value, or `{env: value, "default": value}` |
| `envs` / `not_envs` | limit the rule to some environments (prod-only deletion protection; non-prod-only auto-shutdown) |
| `where` | `{path: value}` pre-filter, e.g. `{"direction": "INGRESS"}` |
| `on_missing` | `pass` \| `fail` when the path resolves to nothing. Defaults: positive ops fail, negative ops pass |
| `custom` | a function name in `rules/custom.py`, used instead of `path`/`op` |

When a path matches a list, `in`, `not_in`, `regex` and `equals` apply to every element, so one bad element fails the rule.

### What ships

| File | Covers |
|---|---|
| `rules/common.json` | ownership tags/labels; no literal secrets in arguments (the value is never printed) |
| `rules/cost.json` | allowed instance/VM/machine/DB sizes **per env**; `auto-shutdown` tag on non-prod compute |
| `aws/rules.json` | S3 public access block (all four flags) and an encryption config for every bucket (custom, matched by config references); KMS in prod; no public ACL; EBS, instance-volume and RDS encryption; RDS deletion protection in prod; no public RDS; no IAM `Action:"*"` on Allow; no SG `0.0.0.0/0` or `::/0` on 22/3389 (three resource shapes); IMDSv2 |
| `azure/rules.json` | `allow_nested_items_to_be_public=false`, `min_tls_version`, HTTPS only (v3 and v4 attribute names), no public network access, shared keys off, Key Vault purge protection, SQL TLS and public access, NSG admin ports |
| `gcp/rules.json` | uniform bucket-level access, public access prevention, no `allUsers` / `allAuthenticatedUsers`, ingress `0.0.0.0/0`, admin ports, Cloud SQL SSL (`require_ssl` or `ssl_mode`), prod deletion protection |

## Output

```
| Status | Severity | Rule | Address | Message | Controls |
| fail   | critical | AWS-IAM-001 | `aws_iam_policy.admin` | policy.Statement[1].Action allows Action "*" | least-privilege |
| waived | critical | AWS-SG-001 | `aws_security_group.web` | ingress[1] open to the internet on port(s) [22, 3389] | ... |
| fail   | high | WAIVER-EXPIRED | `module.data.*` | waiver for COM-TAG-001 owned by data-owner expired 2026-11-30 | exception-management |
```

A finding's status is one of the following:

- `fail`: the resource breaks the rule.
- `waived`: a live waiver covers it. It is shown, but does not fail the run, and SARIF records it as a suppression.
- `waiver_expired`: a waiver covered it, but the waiver has lapsed.

Each expired waiver also adds its own `WAIVER-EXPIRED` finding.
The SARIF output is 2.1.0, with one rule entry per rule that produced a finding, and logical locations set to the Terraform address.

Exit codes: 0 clean at the threshold, 1 failing findings, 2 bad plan, rule or waiver file (fail closed).

## Notes

- Resources whose only action is `delete` are skipped. Data sources are never checked.
- Values that are unknown at plan time do not appear in `after`. A positive rule over an unknown value
  reports `is not set`. Either set the value explicitly or use `on_missing: pass` and check it after apply
  (`drift-watch`).
- Custom functions receive `(resource, ctx, rule)`. `ctx` carries `resources`, `env` and the raw `plan`,
  so cross-resource checks can read `configuration` references. They must never put a value in a message.
- The action SHAs in the workflow were written from the upstream release tags and **have not been checked
  online from this machine**. Confirm each SHA against the upstream tag before first use.
- `_tfjson.py` is the one Terraform plan reader, exported as `tfjson`. drift-watch loads it through the registry; edit it here only.
