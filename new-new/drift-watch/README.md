# Drift Watch

Classify out-of-band infrastructure drift from a refresh-only plan into security, config and noise. It reports; it never remediates.

**Technology:** Python 3.9+ (standard library only), Terraform plan JSON / streamed JSON, GitHub Actions

## Why

Answers *"did someone change the live estate behind Terraform's back, and does it matter?"*

Everyone has a console. Sooner or later someone opens a port "just for the demo", widens a bucket
policy, or turns off deletion protection to clean up a test. The next `apply` either silently puts
it back or silently keeps it, depending on whether the code mentions that attribute. A daily
refresh-only plan finds it. Most of what it finds is tag churn that nobody cares about, so the
value is in the **sorting**:

- **security** drift fails the job and opens an issue;
- **config** drift gets an issue;
- **noise** is listed and ignored.

It never applies anything. Fixing drift is a decision: codify the change or revert it, through the
normal reviewed path. A tool that "fixes" drift automatically can undo an emergency change in the
middle of an incident.

## Usage

```bash
terraform plan -refresh-only -lock=false -out drift.tfplan -json > drift.jsonl
terraform show -json drift.tfplan > drift-plan.json

python drift_watch.py --input drift-plan.json                         # attribute-level (preferred)
python drift_watch.py --input drift.jsonl                             # resource-level, from the stream
python drift_watch.py --input drift-plan.json --issue-draft issues/   # + issue drafts
python <github-issues folder>/create_github_issues.py issues/drift-issues.csv <org>/<repo>   # preview; --apply to open
```

`ci/github-actions/drift-watch.yml` runs this on a weekday schedule for each env, using the
**read-only plan role** from `ci-oidc-federation`. It deletes the raw plan files as soon as it has
classified them, keeps the Markdown as evidence, and can open issues for security drift
(`vars.DRIFT_OPEN_ISSUES == 'true'`).

### Inputs

| Flag | Meaning |
|---|---|
| `--input` | `terraform show -json` of a refresh-only plan (uses `resource_drift`, attribute-level), **or** the `terraform plan -refresh-only -json` stream (uses `resource_drift` messages, resource-level only) |
| `--config` | patterns, see `drift-watch.example.json`. A list you give replaces that default list |
| `--format`, `--out` | `md` (default) or `json`, to stdout and optionally a file |
| `--issue-draft` | directory for `drift-issue.md` and `drift-issues.csv` |
| `--date` | date stamp for the report and issue ids (default today) |

Classification, in order:

1. **deleted** outside Terraform: security if the type is a security type, else config.
2. **noise** if, after normalisation, nothing changed. JSON policy strings are compared as documents,
   so a reformatted policy is not drift. Also noise if only `tags`, `tags_all`, `labels` or timestamp-like paths changed.
3. **security** if any remaining path matches `security.attributes` (policy, IAM, ingress/egress,
   CIDRs, encryption/KMS, public/ACL, peering, TLS, firewall, members/roles, deletion/purge protection,
   versioning), or the resource type matches `security.types`.
4. **config** otherwise.

## Output

```
| security | `aws_security_group.web` | update | security attribute(s): ingress[0].cidr_blocks[0] |
| config   | `module.app.aws_lambda_function.worker` | update | changed: memory_size |
| noise    | `aws_s3_bucket.logs` | update | tags/labels/timestamps only |
```

The report shows only attribute **paths**, never values, so it is safe in a ticket even when the drift
is on a password. The issue CSV has the `id,title,labels,body` columns that
the github-issues module's `create_github_issues.py` reads: one row for security, one for config, none for noise.

Exit codes: 0 no security drift, 1 security drift, 2 bad input (including a Terraform error diagnostic in the stream).

## Notes

- The streamed log carries no attribute values, so with `.jsonl` input a non-security resource type
  is always `config`, never `noise`. Prefer the plan JSON. The workflow produces both.
- Refresh-only plans need read access to everything in state. The plan role's read-only policy is the
  right size. Do not reuse the apply role to "make it work".
- The Terraform plan reader is policy-check's `tfjson` export, found through the registry (`depends_on`). drift-watch keeps no copy.
- Terraform was not executed here. The tests use hand-written plan JSON and stream fixtures. The workflow
  action SHAs were not checked online from this machine; confirm them against the upstream tags.
