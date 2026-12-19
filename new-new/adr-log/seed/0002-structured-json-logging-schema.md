# ADR-0002: Structured JSON logging schema

- **Status:** Accepted
- **Date:** 2026-01-01
- **Deciders:** tech-lead, operations-lead

## Context

Several services and scheduled jobs will cooperate on a single user request. When something
fails, on-call needs the whole path of that request across components in minutes. Free-text logs
in a different format per service make that impossible without a log platform, and the log
platform may not be available in every environment. Logs are also a common place for secrets and
personal data to leak.

## Decision

We will write one JSON object per line in every component, using the shared schema. The fields
are `ts` (RFC3339 UTC), `level`, `msg`, `service`, `version`, `env`, `correlation_id`, `span_id`,
`event`, `duration_ms`, and `err.type`, `err.msg` and `err.stack`. Every component accepts an
inbound `X-Correlation-ID` or W3C `traceparent`, or mints an id, echoes it on the response, and
propagates it on every outbound call. The logger redacts deny-listed keys and secret-shaped values
before anything is written.

## Consequences

- One request can be followed across services with a single query (`logq --follow <id>`), from
  files alone if necessary.
- Every language needs a small logging shim. log-kit provides Python, Node, .NET, Java, PowerShell
  and sh versions.
- Redaction is a safety net, not a licence to log sensitive values. Code review still rejects
  logging of secrets and personal data.
- Revisit if an organisation-wide tracing standard (for example OpenTelemetry with an approved
  collector) becomes available. The correlation rule is compatible with it.

## Alternatives

- **Plain-text logs with a shared prefix:** cheap, but you cannot query them reliably, and every
  parser breaks on multi-line stack traces.
- **Full distributed tracing from day one:** it needs a collector and a backend that are not yet
  approved. The correlation id gives most of the diagnostic value now.
- **Leave the format to each team:** this guarantees the cross-service question cannot be
  answered during an incident.
