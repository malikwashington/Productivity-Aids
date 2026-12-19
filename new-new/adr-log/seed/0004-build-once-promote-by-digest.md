# ADR-0004: Build once, promote by digest

- **Status:** Accepted
- **Date:** 2026-01-01
- **Deciders:** tech-lead, release-manager

## Context

Change control must show that the artefact running in production is exactly the one that passed
testing. Rebuilding per environment produces a different binary each time, because of dependency
resolution, base image updates and timestamps, so test evidence does not carry over. Tags such as
`:latest` or `:1.2` can be moved after approval.

## Decision

We will build each commit **once** in CI and publish the artefact (a container image or a package)
to the internal registry. Every environment deploys that artefact by its **immutable content
digest** (`sha256:...`), never by tag. Promotion means recording the approved digest for the next
environment, not rebuilding. Environment differences come only from configuration, per
[ADR-0003](0003-config-contract-with-fail-fast-validation.md). The `/version` endpoint reports the
commit and build time that were stamped at build.

## Consequences

- The evidence chain is simple: test results, the digest, the approval, and the deployed digest
  all name the same thing.
- Rollback is a redeploy of the previous approved digest, with no rebuild.
- The registry becomes critical infrastructure. Retention must keep every digest that is still
  deployable.
- Base images and dependencies are pinned by digest too, so a rebuild is a deliberate act.

## Alternatives

- **Build per environment from the same commit:** the binaries differ and the evidence does not
  carry over.
- **Promote by tag:** a tag can be repointed, so the approval no longer binds to an artefact.
- **Copy artefacts between per-environment registries:** acceptable only if the digest is
  preserved and verified on every copy. It adds steps without adding assurance.
