# ADR-0006: Tenant isolation model

- **Status:** Accepted
- **Date:** 2026-01-01
- **Deciders:** security-architect, data-owner, tech-lead

## Context

The platform will hold data for several tenants (business units, customers or programmes) whose
data must never be visible to one another. The data classes range from public to restricted. A
single cross-tenant leak is a reportable incident, whatever its size. The model has to be cheap
for the first tenants and still work at a few hundred.

## Decision

We will isolate tenants in **tiers**, chosen per data class:

| Data class | Isolation | Enforcement |
|---|---|---|
| public, internal | shared store, a `tenant_id` on every row | row-level security in the database, plus a mandatory tenant filter in the data-access layer |
| confidential | a schema (or container) per tenant | separate credentials per tenant schema, so the app connects as that tenant's role |
| restricted | a separate account or project per tenant | separate keys, networks and audit logs, with no shared runtime identity |

The tenant identity comes from the authenticated token, never from a request parameter. Every log
line and audit event records the `tenant_id`. Cross-tenant operations (support, analytics) go
through an explicit, audited service role, and analytics read only de-identified extracts.

## Consequences

- The blast radius of a bug matches the sensitivity of the data. A missing filter on internal
  data is caught by row-level security, and restricted data cannot be reached at all from another
  tenant's runtime.
- Onboarding a tenant is a scripted, reviewed step: provision a schema or account, its roles and
  its keys. It is never a manual one.
- The tiers cost more in operations than a single shared store. That cost is deliberate, and it
  is reviewed when a data class is reclassified.
- Automated tests must prove isolation for each tier: a request authenticated as tenant A must
  get no rows, and must fail to connect, for tenant B.

## Alternatives

- **One shared store with application filtering only:** cheapest, but one missed `WHERE` clause
  leaks everything.
- **A separate account per tenant for every class:** strongest, but too costly and slow to set
  up for low-sensitivity data.
- **Encrypt per tenant in a shared store:** this protects data at rest, not query results. It is
  a useful extra layer, not an isolation model on its own.
