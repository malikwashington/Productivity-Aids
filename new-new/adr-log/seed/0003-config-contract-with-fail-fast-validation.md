# ADR-0003: Config contract with fail-fast validation

- **Status:** Accepted
- **Date:** 2026-01-01
- **Deciders:** tech-lead, operations-lead

## Context

The same build must run in several environments with different endpoints, limits and credentials.
Misconfiguration is the most common cause of a failed deploy, and it usually shows up late: on
the first request that touches the bad value, sometimes hours after the rollout looked healthy.
Credentials must never appear in config files or logs.

## Decision

We will define each component's configuration as an explicit contract: every key, its type, its
default and whether it is required. The process validates the whole configuration at startup,
reports **every** error at once, and exits non-zero before it opens a port. Environment variables
override the file, so the image never changes between environments. Secrets are referenced by the
*name* of an environment variable or a `secret://` reference, never by value. Unknown keys are
errors.

## Consequences

- A bad deploy fails at the readiness gate, in seconds, with a complete list of what is wrong.
- Typos in key names are caught instead of being silently ignored.
- Adding a setting means updating the contract and its documentation in the same change.
- The fail-fast behaviour depends on the readiness probe, which is defined by the operational
  contract in [ADR-0001](0001-use-stdlib-http-until-a-framework-is-approved.md). Logging of config
  errors follows [ADR-0002](0002-structured-json-logging-schema.md).

## Alternatives

- **Read settings lazily where they are used:** errors surface late and one at a time.
- **Ship per-environment images:** this breaks promote-by-digest, so you can no longer prove that
  what was tested is what runs.
- **Keep secrets in the config file, encrypted:** key management moves into the app, and a decrypt
  failure looks like a config failure.
