# deploy-evidence / azure

`main.tf` creates a storage account (no shared keys, no public network) and a container with a
time-based immutability policy that allows protected appends only. **Not executed here.**

```bash
az storage blob upload --auth-mode login --account-name <acct> -c deploy-evidence \
  -f evidence/ledger.jsonl -n "ledger/$(date -u +%Y%m%dT%H%M%SZ)-ledger.jsonl"
az storage container immutability-policy lock --account-name <acct> -c deploy-evidence \
  --if-match <etag>     # once validated; irreversible
```
