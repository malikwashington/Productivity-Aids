# deploy-evidence / aws

`main.tf` creates an S3 bucket with Object Lock (COMPLIANCE mode), KMS encryption, public access
blocked, TLS required, and a writer role that may only `PutObject`. **Not executed here.**

Upload a ledger snapshot and a sealed packet, each under a new key:

```bash
aws s3 cp evidence/ledger.jsonl "s3://<bucket>/ledger/$(date -u +%Y%m%dT%H%M%SZ)-ledger.jsonl"
aws s3 cp --recursive evidence/<id>/ "s3://<bucket>/packets/<id>/"
aws s3api get-object-retention --bucket <bucket> --key ledger/<key>   # proves the lock
```

COMPLIANCE mode cannot be shortened or removed by anyone, including root. Try it with a short
`retention_days` in a sandbox account first.
