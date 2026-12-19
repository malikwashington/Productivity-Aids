# Azure exporter presets

Read-only calls; the Reader role (or the auditor intent in `../roles/`) is enough for RBAC, and
directory read is needed for sign-in activity. Not executed in this repo; the normaliser is tested
on `fixtures/`.

```bash
# every assignment the signed-in identity can see, including inherited ones
az role assignment list --all --include-inherited --output json > assignments.json

# per subscription instead
az role assignment list --subscription <subscription-id> --include-inherited --output json > assignments.json

# optional last-used: sign-in activity per user (directory permission required)
az rest --method get \
  --url 'https://graph.microsoft.com/v1.0/users?$select=userPrincipalName,signInActivity' > signins.json
# reduce to {"<upn>": "<lastSignInDateTime>"}:
python -c "import json,sys;d=json.load(open('signins.json'));print(json.dumps({u['userPrincipalName']:(u.get('signInActivity') or {}).get('lastSignInDateTime','') for u in d['value']}))" > last_used.json

python normalize_azure.py --assignments assignments.json --last-used last_used.json \
  --scope-map scope_map.json --out ../entitlements.csv
```

`scope_map.json`: `[{"match": "<subscription-id>", "tenant": "tenant-a", "env": "prod"}]`; a match
ending in `*` is a scope prefix.

Limits: RBAC has no last-used date; group assignments are one row for the group (review membership
separately with `az ad group member list --group <id>`). PIM-eligible (not active) assignments are
not in this list.
