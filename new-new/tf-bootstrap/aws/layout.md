# AWS account layout

The bootstrap runs once per **account**. Accounts are the unit of blast radius, so environment
and tenant are split by account, never by naming convention inside one account.

```
Root (management account: billing, Organizations, nothing else runs here)
├── Security OU
│   ├── log-archive        CloudTrail org trail + Config, write-once; nobody deploys workloads here
│   └── security-tooling   delegated admin for Access Analyzer, GuardDuty, Security Hub
├── Infrastructure OU
│   └── shared-services    provider mirror, artifact/registry mirrors, CI runners (egress-allowlist)
├── Workloads OU
│   ├── NonProd OU         SCP: allowed regions, deny leaving the org, deny disabling the trail
│   │   ├── <tenant-a>-dev     state bucket: <project>-nonprod-tfstate-<acct>
│   │   ├── <tenant-a>-test
│   │   └── <tenant-b>-dev
│   └── Prod OU            same SCPs + deny deleting backups, deny IAM users / access keys
│       ├── <tenant-a>-prod    state bucket: <project>-prod-tfstate-<acct>   (own key, own bucket)
│       └── <tenant-b>-prod
└── Sandbox OU             time-boxed, budget-capped, no peering into Workloads
```

Rules:

- **One state per env per tenant** (`<project>/<tenant>/<env>/terraform.tfstate`), and **prod
  state never shares a bucket, key or account with non-prod**. `tf_bootstrap.py render` refuses a
  config that would mix them.
- The CI apply role in a prod account trusts only the protected `prod` environment
  (`ci-oidc-federation`). A non-prod role cannot write prod state, because it is a different bucket in a
  different account, not just a different prefix.
- Tenant data never crosses accounts. Shared services reach workloads over explicit endpoints, not
  through shared buckets.
- SCPs are guardrails, not permissions. Keep them few and readable, and test each one against a plan
  in a sandbox account first.
