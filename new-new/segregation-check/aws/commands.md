# AWS exporter presets (read-only)

These commands were **not run here**. Each one is a read-only `Describe`/`Get`/`List` call. Run them
with a role that has `ReadOnlyAccess` + `SecurityAudit` in each account, plus
`organizations:ListAccounts` in the management account. The file names below are what
`normalize_aws.py` expects.

```bash
OUT=export/aws
aws organizations list-accounts --output json > "$OUT/organizations-list-accounts.json"

for ACCT in <account-id-1> <account-id-2>; do       # one profile per account: --profile "seg-$ACCT"
  P="--profile seg-$ACCT --output json"
  D="$OUT/$ACCT"; mkdir -p "$D"
  aws iam get-account-authorization-details $P > "$D/authorization-details.json"
  aws ec2 describe-vpcs $P > "$D/vpcs.json"
  aws ec2 describe-vpc-peering-connections $P > "$D/vpc-peering.json"
  aws ec2 describe-transit-gateway-attachments $P > "$D/tgw-attachments.json"
  aws ram get-resource-share-associations --association-type PRINCIPAL --resource-owner SELF $P > "$D/ram-associations.json"
  aws resourcegroupstaggingapi get-resources $P > "$D/tagged-resources.json"

  for B in $(aws s3api list-buckets $P --query 'Buckets[].Name' --output text); do
    aws s3api get-bucket-policy --bucket "$B" $P > "$D/s3-policy--$B.json" 2>/dev/null || rm -f "$D/s3-policy--$B.json"
    aws s3api get-bucket-replication --bucket "$B" $P > "$D/s3-replication--$B.json" 2>/dev/null || rm -f "$D/s3-replication--$B.json"
  done
  for K in $(aws kms list-keys $P --query 'Keys[].KeyId' --output text); do
    aws kms get-key-policy --key-id "$K" --policy-name default $P > "$D/kms-policy--$K.json" 2>/dev/null || rm -f "$D/kms-policy--$K.json"
  done
  for S in $(aws rds describe-db-snapshots --snapshot-type manual $P --query 'DBSnapshots[].DBSnapshotIdentifier' --output text); do
    aws rds describe-db-snapshot-attributes --db-snapshot-identifier "$S" $P > "$D/rds-snapshot-attributes--$S.json"
  done
done

python aws/normalize_aws.py --in "$OUT" --out inventory.aws.json
```

Notes:
- Regional calls (ec2, kms, rds, ram, tagging) cover one region at a time. Loop over `--region` for
  every region you use, writing into the same account folder (suffix the file names, or merge the
  normalised outputs with `segregation_check.py merge`).
- In this format, `get-account-authorization-details` returns trust policies already decoded.
- EBS snapshot sharing (`describe-snapshot-attribute --attribute createVolumePermission`) follows
  the same pattern as RDS. It is not normalised yet; add it if you use EBS snapshots for data.
