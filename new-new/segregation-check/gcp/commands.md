# GCP exporter presets (read-only)

These commands were **not run here**. Run them as an identity with `roles/cloudasset.viewer` at the organization and
`roles/compute.networkViewer` on each project.

```bash
OUT=export/gcp; mkdir -p "$OUT"
gcloud projects list --format=json > "$OUT/projects.json"
gcloud asset search-all-iam-policies --scope=organizations/<org-id> --format=json > "$OUT/iam-policies.json"
for P in $(gcloud projects list --format="value(projectId)"); do
  mkdir -p "$OUT/$P"
  gcloud compute networks peerings list --project "$P" --format=json > "$OUT/$P/network-peerings.json" 2>/dev/null
done
for HOST in <shared-vpc-host-project>; do
  gcloud compute shared-vpc associated-projects list "$HOST" --format=json > "$OUT/$HOST/shared-vpc-associated.json"
done
python gcp/normalize_gcp.py --in "$OUT" --out inventory.gcp.json --org-domain <your-domain>
```

Notes:
- `--org-domain` marks `user:` and `group:` members outside your domain as foreign.
- Folder and organization bindings are expanded to every exported project (conservative).
