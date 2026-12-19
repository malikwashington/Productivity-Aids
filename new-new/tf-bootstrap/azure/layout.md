# Azure management-group layout

The bootstrap runs once per **subscription**. Subscriptions are the billing and RBAC boundary.
Environment tier and tenant are split by subscription, not by resource-group naming.

```
Tenant Root Group                 (no workloads, no direct role assignments beyond break-glass)
└── <org-root> MG                 Policy: allowed locations, require tags, deny public IP on NICs
    ├── platform MG
    │   ├── management          Log Analytics (central), automation
    │   ├── connectivity        hub network, firewall (egress-allowlist), private DNS zones
    │   └── identity            CI identities (ci-oidc-federation), no workloads
    ├── workloads MG
    │   ├── nonprod MG          Policy: auto-shutdown tag on VMs, SKU allow-list
    │   │   ├── <tenant-a>-dev     state: st<project>np...tfstate / tfstate/<project>/<tenant-a>/dev
    │   │   └── <tenant-b>-dev
    │   └── prod MG             Policy: deny shared keys, deny public network access, require CMK
    │       ├── <tenant-a>-prod    state: its own storage account, its own lock, its own RBAC
    │       └── <tenant-b>-prod
    └── sandbox MG              budget-capped, no peering to the hub
```

Rules:

- **One state per env per tenant**, and prod state lives in a prod subscription's storage account.
  It never shares an account with non-prod. `tf_bootstrap.py render` refuses configs that mix them.
- State access uses Entra ID only: shared keys are off and `use_azuread_auth = true`. Every read and
  write is attributable in the blob diagnostic logs.
- Deploy identities get data-plane roles on the **container**, not Contributor on the account.
- Assign Policy at the management group and roles at the subscription or resource group. Never assign
  Owner to an automation identity.
