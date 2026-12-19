# deploy-evidence / gcp

`main.tf` creates a GCS bucket with a retention policy, uniform access, public access prevention
and CMEK; the CI identity gets `storage.objectCreator` only. `lock_retention = true` locks it
irreversibly. **Not executed here.**

```bash
gcloud storage cp evidence/ledger.jsonl "gs://<bucket>/ledger/$(date -u +%Y%m%dT%H%M%SZ)-ledger.jsonl"
gcloud storage buckets describe gs://<bucket> --format="value(retention_policy)"
```
