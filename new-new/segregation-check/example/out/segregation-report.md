# Segregation report

- Generated: 2026-12-19T01:39:18Z
- Model: `segregation.example.json` sha256 `8e5994923ba55d566918450cc6ba8d5dbf4b395ff46d243f601ab5640b3956e2`
- Result: **FAIL** - 10 violation(s), 4 of 4 cells failed

## Inputs

| role | file | sha256 |
|---|---|---|
| model | segregation.example.json | `8e5994923ba55d566918450cc6ba8d5dbf4b395ff46d243f601ab5640b3956e2` |
| inventory | inventory.leaky.json | `047f89ed933dffdcb83575e19aeb396ebaee444716b0f1802e08973453977d6e` |

## Tenant x env matrix

| tenant | dev | prod |
|---|---|---|
| t1 | T2 FAIL (3) inventory.leaky.json@047f89ed | T1 FAIL (4) inventory.leaky.json@047f89ed |
| t2 | T2 FAIL (7) inventory.leaky.json@047f89ed | T1 FAIL (3) inventory.leaky.json@047f89ed |

Cell format: tier status (violations) evidence-file@sha256-prefix.

## Violations

- **iam** [t1/prod] human arn:aws:iam::111111111111:role/ops-admin has standing admin in prod cell t1/prod (use break-glass / time-boxed elevation)
- **iam** [t1/dev, t1/prod, t2/dev] arn:aws:iam::999999999999:role/ci-shared spans tenants t1, t2
- **iam** [t1/dev, t1/prod, t2/dev] arn:aws:iam::999999999999:role/ci-shared spans prod and non-prod (t1/dev, t1/prod, t2/dev)
- **resource** [t2/dev] arn:aws:s3:::t2-dev-data: granted to foreign account 777777777777 (arn:aws:iam::777777777777:root)
- **resource** [t2/dev] arn:aws:s3:::t2-dev-data: wildcard principal with no org/account condition
- **network** [t1/prod, t2/prod] undeclared network path t1/prod <-> t2/prod: vpc-t1prod -> [transit:tgw-attach-1] -> tgw-hub -> [transit:tgw-attach-3] -> vpc-t2prod
- **data** [t2/dev, t2/prod] snapshot_share snap-share-1: raw snapshot_share from t2/prod to t2/dev - prod data may reach non-prod only through a redaction flow
- **keys** [t1/dev, t2/dev] key key-t1dev-2 (t1/dev) is usable by arn:aws:iam::333333333333:role/t2-dev-deployer in t2/dev
- **tags** [t2/dev] resource arn:aws:s3:::t2-dev-copy holds restricted data, not allowed in dev
- **tags** [t2/prod] resource arn:aws:s3:::untagged-bucket is missing the tenant/env tag
