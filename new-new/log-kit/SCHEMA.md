# Log schema (log-kit v1)

One JSON object per line, UTF-8, `\n`-terminated. No pretty-printing, no multi-line records, and
stack traces go in a field. Every language variant in this module writes exactly this shape.

## Fields

| Field | Type | Required | Meaning |
|---|---|---|---|
| `ts` | string | yes | RFC3339 UTC with milliseconds: `2026-12-18T10:00:00.123Z` |
| `level` | string | yes | `debug` \| `info` \| `warn` \| `error` \| `fatal` |
| `msg` | string | yes | human sentence. Do not put data you will filter on here, use a field |
| `service` | string | yes | stable service name (`orders-api`), same as `/version.name` |
| `version` | string | yes | build version, same as `/version.version` |
| `env` | string | yes | `dev`, `test`, `prod`... |
| `correlation_id` | string | when in a request/job | joins every line of one unit of work across services |
| `span_id` | string | with correlation_id | 16 hex. One per service hop |
| `parent_span_id` | string | optional | the caller's span, taken from an inbound `traceparent` |
| `event` | string | recommended | dotted, low-cardinality name: `http.request`, `order.accepted`, `db.query` |
| `duration_ms` | number | for timed events | wall time in milliseconds, 2 decimals |
| `err.type` | string | on failure | exception class name |
| `err.msg` | string | on failure | exception message (redacted) |
| `err.stack` | string | on failure | full stack trace, one string (redacted) |

Any other key is an event-specific field (`status`, `method`, `path`, `order_id`...). Keep the
names `snake_case` and the values scalar where you can. The six core fields cannot be overwritten
by event fields. The `err.*` names are flat keys with a dot in them, not nested objects.

## Correlation-ID rule

1. **Accept.** Take inbound `X-Correlation-ID` if it matches `^[A-Za-z0-9._:-]{1,128}$`.
   Otherwise take the 32-hex trace id of a valid W3C `traceparent` (`00-<trace>-<span>-<flags>`,
   all-zero trace rejected), and its span becomes `parent_span_id`. Otherwise **mint** a 32-hex id.
   A malformed header is never reflected, because it would be a log-injection vector.
2. **Bind.** Hold the id in request-scoped context (`contextvars`, `AsyncLocalStorage`, `AsyncLocal`,
   `ThreadLocal`, a script variable) so every line logs it without passing it around.
3. **Echo.** Return it as the `X-Correlation-ID` response header.
4. **Propagate.** Every outbound call sends `X-Correlation-ID: <id>` and
   `traceparent: 00-<trace>-<this span>-01`. The trace is the id itself if it is 32 hex, otherwise
   the first 32 hex of sha256(id). The receiver prefers `X-Correlation-ID`, so a non-hex id
   survives every hop unchanged, and tracing systems still get a valid `traceparent`.

## Redaction

Applied by the logger, before the line is written:

- **Keys.** The key is lower-cased with `-`, `_` and spaces removed. If it *contains* any
  normalised deny term (`password`, `token`, `secret`, `authorization`, `api_key`, `cookie`,
  `session`...), the value becomes `"[REDACTED]"`. This applies at any depth. `allow_keys` are
  exact exceptions (`token_count`, `input_tokens`).
- **Values.** Substrings that match a secret-like pattern become `[REDACTED]`. The patterns cover
  bearer and authorization headers, JWTs, cloud access key ids, VCS and chat tokens, `sk-` API
  keys, PEM private keys, `password=...`-style pairs, and `scheme://user:pass@` credentials.
  Patterns are case-insensitive.
- The deny list and pattern list live in `log-kit.example.json` and are shared by every variant.
  `tests/redaction_cases.json` holds every variant to the same results.

Redaction is a safety net. The real control is to not log secrets in the first place.
