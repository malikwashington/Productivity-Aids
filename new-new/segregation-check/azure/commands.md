# Azure exporter presets (read-only)

These commands were **not run here**. Run them signed in (`az login`) as an identity with `Reader` on the
management group that holds the subscriptions.

```bash
OUT=export/azure; mkdir -p "$OUT"
az account list --all --output json > "$OUT/subscriptions.json"
for SUB in $(az account list --query "[?state=='Enabled'].id" -o tsv); do
  D="$OUT/$SUB"; mkdir -p "$D"
  az role assignment list --all --include-inherited --subscription "$SUB" -o json > "$D/role-assignments.json"
  az network vnet list --subscription "$SUB" -o json > "$D/vnets.json"
  az network private-endpoint list --subscription "$SUB" -o json > "$D/private-endpoints.json"
  az resource list --subscription "$SUB" -o json > "$D/resources.json"
done
python azure/normalize_azure.py --in "$OUT" --out inventory.azure.json
```

Notes:
- `vnets.json` already contains each vnet's `virtualNetworkPeerings`.
- In the model, cell `networks` entries must be the full, lower-cased vnet id.
- Role assignments made at management-group or root scope are expanded to every exported
  subscription.
