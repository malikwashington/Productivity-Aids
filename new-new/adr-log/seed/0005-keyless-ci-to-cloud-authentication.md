# ADR-0005: Keyless CI-to-cloud authentication

- **Status:** Accepted
- **Date:** 2026-01-01
- **Deciders:** security-architect, platform-lead

## Context

CI pipelines need to deploy to cloud accounts. The traditional approach stores a long-lived access
key as a CI secret. Such keys leak through logs, forks, misconfigured jobs and departing staff.
They are rarely rotated, and they cannot be scoped to a single branch or environment. A leaked
deploy key is a full compromise of the target account.

## Decision

We will authenticate CI to cloud providers through **OIDC workload identity federation**. Each job
requests a short-lived token from the CI platform's identity provider. The cloud side trusts that
provider only for specific claims: repository, branch or tag, environment, and workflow. It
exchanges the token for credentials that expire within the hour. We will store no static cloud
credentials in CI. Production roles trust only protected branches and environments that require
approval. CI jobs run with least-privilege token permissions (`id-token: write` only where it is
needed).

## Consequences

- There are no long-lived secrets to leak or rotate, and every assumed role is traceable to a
  repository, a ref and a run.
- Trust policies must be written carefully. A wildcard on the subject claim would trust every
  branch, or every repository in the organisation. Trust policies are reviewed like code.
- Local and emergency access follow a separate, audited path. Break-glass is not CI.
- Revisit if a provider in scope does not support federation. In that case, document the
  exception and enforce rotation.

## Alternatives

- **Static access keys in CI secrets:** simplest, and the most common source of cloud
  compromise.
- **Self-hosted runners with instance roles:** credentials are bound to a machine, not to a
  workflow. Any job on the runner inherits them.
- **A secrets manager fetched by CI:** this still needs a bootstrap credential, so the problem
  moves instead of going away.
