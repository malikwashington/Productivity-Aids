# GCP folder layout

The bootstrap runs once per **project**. Projects are the IAM and billing boundary. Folders carry
the org policies that make an environment tier what it is.

```
Organization                     (org policies only; no org-level Owner for automation)
├── fldr-common
│   ├── prj-logging              aggregated log sink (org-level), locked retention bucket
│   ├── prj-ci-identity          workload identity pool (ci-oidc-federation), no workloads
│   └── prj-shared-mirrors       artifact registry remote repos, provider mirror (egress-allowlist)
├── fldr-nonprod                 org policy: restrict regions, require OS login, VM external IP deny
│   ├── prj-<tenant-a>-dev       state: <project>-nonprod-tfstate-<number>  prefix <project>/<tenant-a>/dev
│   └── prj-<tenant-b>-dev
├── fldr-prod                    + uniform bucket access enforced, public access prevention enforced,
│   │                              no SA key creation, CMEK required for storage
│   ├── prj-<tenant-a>-prod      state: its own bucket in its own project
│   └── prj-<tenant-b>-prod
└── fldr-sandbox                 budget-capped, no shared VPC attachment
```

Rules:

- **One state per env per tenant**, and prod state lives in a prod project's bucket. It never
  shares a bucket with non-prod. `tf_bootstrap.py render` refuses configs that mix them.
- `iam.disableServiceAccountKeyCreation` is enforced everywhere. CI uses workload identity federation,
  and humans use their own identity plus impersonation.
- Data Access audit logs are opt-in on this platform. The bootstrap turns them on for storage, IAM
  and STS, so "who read the state" and "who minted a token" are both answerable.
- Shared VPC host projects sit in `fldr-common`. Service projects attach per tier, and a prod service
  project never attaches to a non-prod host.
