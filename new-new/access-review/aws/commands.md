# AWS exporter presets

Read-only calls. Run with a role that has `iam:GetAccountAuthorizationDetails`,
`iam:GenerateCredentialReport` and `iam:GetCredentialReport` (the auditor intent in `../roles/`).
Not executed in this repo; the normaliser is tested on `fixtures/`.

```bash
# one account at a time; repeat per account and concatenate the CSVs (keep one header)
aws iam get-account-authorization-details --output json > auth.json

aws iam generate-credential-report >/dev/null
# the report is base64 in .Content
aws iam get-credential-report --query Content --output text | base64 -d > credential_report.csv

python normalize_aws.py --auth-details auth.json --credential-report credential_report.csv \
  --scope-map scope_map.json --out ../entitlements.csv
```

Across an organisation, list accounts with `aws organizations list-accounts --output json` and
assume the auditor role into each (`aws sts assume-role` or a named profile per account).

`scope_map.json` maps each account id to its tenant and env:
`[{"match": "123456789012", "tenant": "tenant-a", "env": "prod"}]`.

Limits: IAM records no attach time, so `granted_at` is the principal's CreateDate. Identity Center
permission sets show up as `AWSReservedSSO_*` roles (human); who can assume them lives in Identity
Center (`aws sso-admin list-account-assignments`), not IAM.
