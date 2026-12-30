# Service Skeleton

The smallest production-shaped HTTP service, no framework, in five stacks that share one
operational contract.

**Technology:** Python 3.9+ (stdlib `http.server`), Node 18+ (`node:http`), ASP.NET Core 8 minimal
API (shared framework only), Java 17+ (`com.sun.net.httpserver`), Windows PowerShell 5.1
(`System.Net.HttpListener`)

## Why

Answers *"what is the least I can deploy that an operator, a load balancer and a smoke test will all
accept, on day one, before any framework is approved?"*. The thing that slows down a new service is
rarely the business endpoint. It is the operational surface around it, and everyone rebuilds it
slightly differently: health probes, readiness during deploys, build identity, correlation ids,
config that fails late, and shutdowns that drop in-flight requests.

This module fixes that surface once, as a **contract**, and implements it identically in every stack
you are likely to be handed. Probes, HEALTHCHECKs, `smoke-probe` and `contract-check` all rely on it.

### The contract

| Endpoint | Answer | Meaning |
|---|---|---|
| `GET /healthz` | `200 {"status":"ok"}` | the process is alive. Never checks dependencies, or a DB blip restarts every pod |
| `GET /readyz` | `200` or `503` `{"status":"ready\|not_ready","checks":[{"name","ok","ms","detail"}]}` | should this instance get traffic? HTTP code and `status` always agree |
| `GET /version` | `{"name","version","commit","build_time"}` | what exactly is running; stamped by CI from env |

Every response carries `X-Correlation-ID`. A sane inbound `X-Correlation-ID` is echoed. Otherwise
the trace id of a valid W3C `traceparent` is used. Otherwise one is minted. A malformed header is
never reflected. The machine-readable form is [`contract.openapi.json`](contract.openapi.json)
(OpenAPI 3.0), which also describes the example `/api/v1/items` resource.

## Usage

```bash
# Python reference (fully tested)
python service_skeleton.py serve --config service.json      # or: python python/service.py --config service.json
python python/service.py --check-config --config service.json  # validate config, print effective values

# Node
node node/service.js --config service.json

# PowerShell 5.1 (healthz/readyz/version only)
powershell -NoProfile -ExecutionPolicy Bypass -File powershell/service.ps1 -Port 8080

# .NET / Java (not compiled here)
cd dotnet && dotnet run -- --port 8080
cd java && java Service.java

# check ANY running service against the contract (exit 1 on a violation)
python service_skeleton.py conform --url http://127.0.0.1:8080 [--require-ready]
```

### Inputs

| Key / env var | Default | Meaning |
|---|---|---|
| `name` / `SERVICE_NAME` | `example-service` | lowercase, digits, `-` |
| `version`, `commit`, `build_time` / `SERVICE_VERSION`, `SERVICE_COMMIT`, `SERVICE_BUILD_TIME` | `0.0.0`, `unknown` | stamped by CI, surfaced by `/version` |
| `env` / `SERVICE_ENV` | `local` | added to every log line |
| `host`, `port` / `SERVICE_HOST`, `SERVICE_PORT` | `127.0.0.1`, `8080` | containers set `0.0.0.0` |
| `log_level` / `SERVICE_LOG_LEVEL` | `info` | `debug` shows successful probe hits |
| `request_timeout_s` | `10` | socket timeout per request. A stalled body gets `408` |
| `max_body_bytes` | `65536` | larger bodies get `413` before they are read |
| `drain_delay_s` | `0` | after SIGTERM, how long `/readyz` says `not_ready` before the listener stops. Set it to your balancer's probe interval × failure threshold |
| `shutdown_grace_s` | `10` | how long to wait for in-flight requests |

Copy `service-skeleton.example.json` to start. The placeholders in it fail validation on purpose,
and unknown keys are errors. Every config error is listed at once and the service exits 2. Env
overrides the file, so the same image runs in every environment.

## Output

- One JSON line per request, plus `startup`, `shutdown.begin` and `shutdown.end`. The fields are
  `ts, level, msg, service, version, env, event, correlation_id, span_id, method, path, status,
  duration_ms` and `err.*` on a 500, the same schema as `log-kit/SCHEMA.md`. Successful probe hits
  log at `debug`, so they don't drown everything else.
- The example resource: `GET /api/v1/items`, `GET /api/v1/items/{id}`, and `POST /api/v1/items`
  with `{"name": str 1..100, "quantity": int>=0, "tags": [str]}`. Unknown fields are rejected.
  Errors come back as `{"error", "errors": [...]}` with status 400, 404, 405 (with `Allow`), 413
  or 415.
- `conform` prints one PASS/FAIL line per assertion. Exit codes: 0 pass, 1 violation, 2
  unreachable or bad input.

### Folder map

| Folder | State |
|---|---|
| `python/` | reference implementation, `Dockerfile`; tested by `tests/` |
| `python/fastapi-variant/` | **optional** sketch for when a framework is approved; pinned `requirements.txt`; not run |
| `node/` | full contract + items, `Dockerfile`; tested by `node --test node/service.test.js` (also run from `tests/`) |
| `powershell/` | healthz/readyz/version only, `Dockerfile` (Windows container); conformance-tested from `tests/` |
| `dotnet/` | minimal API + items, `Service.csproj` (no PackageReference), `Dockerfile`; **not compiled here** |
| `java/` | full contract + items, single file, `Dockerfile`; **not compiled here** |

## Notes

- **Shutdown order matters.** SIGTERM first flips `/readyz` to 503. The service then waits
  `drain_delay_s` while the balancer stops routing to it, then stops accepting connections, then
  waits up to `shutdown_grace_s` for in-flight requests. If you skip the delay, requests that the
  balancer is still routing get a connection refused.
- **Readiness checks are plain functions.** Python takes `{"name": callable}`, where the callable
  returns `bool` or `(bool, detail)`. Node takes the same shape, and its functions may be async.
  .NET uses `IReadyCheck`, Java uses `Supplier<Check>`, PowerShell uses a scriptblock. If a check
  throws, it is reported as `ok:false` with the exception type, and the probe itself does not fail.
- **Keep `/healthz` dependency-free.** Liveness that checks the database turns one database outage
  into a restart storm across every instance.
- Dockerfiles pin the base image as `@sha256:<digest>`. Fill in the digest from your approved
  registry. Each HEALTHCHECK calls `/healthz` with an in-image tool (python, node, bash
  `/dev/tcp`, PowerShell), so no curl is added. The entrypoints use exec form, so SIGTERM reaches
  the process.
- The five `.dockerignore` files are identical on purpose: each stack folder is built as its own Docker context, so a file outside the folder is not visible to the build. They are the drift group `service-dockerignore` in `kit/system_tests_runner/golden-drift.json`.
- The Java variant carries a deliberately tiny JSON parser, because there is none in the JDK. It
  handles flat objects only, so swap in an approved library for real payloads.
- The PowerShell variant runs single-threaded, one request at a time. That is fine for a health
  sidecar in front of a Windows job, but it is not a general-purpose server. A non-localhost
  prefix (`http://+:8080/`) needs `netsh http add urlacl` or an administrator account.
