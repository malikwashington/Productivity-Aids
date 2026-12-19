# ADR-0001: Use stdlib HTTP until a framework is approved

- **Status:** Accepted
- **Date:** 2026-01-01
- **Deciders:** tech-lead, security-architect

## Context

The service must be deployable within days. Every third-party package needs a dependency review
(licence, provenance, vulnerability history, maintainer health) before it can enter the build, and
that review takes longer than the delivery window. The service's HTTP needs are modest: a handful
of JSON endpoints, health probes, request limits and graceful shutdown. Each language's standard
library can do all of that.

## Decision

We will build the first release on the standard library HTTP server of the chosen stack
(`http.server` in Python, `node:http` in Node, ASP.NET Core minimal APIs from the shared
framework in .NET, `com.sun.net.httpserver` in Java). It will implement the shared operational
contract: `/healthz`, `/readyz`, `/version`, correlation ids, a body cap, timeouts and graceful
shutdown. We will request framework approval in parallel, and move to the framework only once the
approval is granted.

## Consequences

- Day-one deploys need no dependency approval, and the supply-chain surface is the runtime alone.
- We hand-write routing, validation and error mapping. The code stays small, but it is ours to
  maintain and test.
- The operational contract, not the framework, is what probes, dashboards and contract tests
  depend on. A later move to a framework is then invisible outside the process.
- Revisit when the endpoint count grows past roughly 15, when we need features such as
  OpenAPI generation, streaming or auth middleware, or as soon as the framework approval lands.

## Alternatives

- **Adopt a framework now:** it is blocked on the dependency review. Waiting for approval would
  miss the delivery date.
- **Vendor a framework without review:** this breaks the supply-chain policy and puts the whole
  release at risk in audit.
- **Serverless or API gateway only:** this ties the design to one platform before the hosting
  decision is made, and the probe and shutdown semantics differ from the container target.
