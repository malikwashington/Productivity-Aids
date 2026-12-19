# GCP exporter presets

Read-only calls; `roles/cloudasset.viewer` at the scope (the auditor intent in `../roles/`).
Not executed in this repo; the normaliser is tested on `fixtures/`.

```bash
gcloud asset search-all-iam-policies --scope=organizations/<org-id> --format=json > policies.json
# or --scope=folders/<id> / projects/<id>

# optional last-used for service accounts (Policy Intelligence activity API)
gcloud policy-intelligence query-activity --activity-type=serviceAccountLastAuthentication \
  --project=<project-id> --format=json > activity.json
# reduce to {"serviceAccount:<email>": "<lastAuthenticatedTime>"} before passing --last-used

python normalize_gcp.py --policies policies.json --last-used last_used.json \
  --scope-map scope_map.json --out ../entitlements.csv
```

`scope_map.json`: `[{"match": "<project-id>", "tenant": "tenant-a", "env": "prod"}]`.

Limits: bindings carry no grant time (`granted_at` is empty). Groups are one row; expand with
`gcloud identity groups memberships list --group-email=<group>`. `allUsers`/`allAuthenticatedUsers`
are skipped unless `--include-public`.
