# Log Kit

One JSON-lines log schema, implemented in six languages, with correlation-id propagation,
redaction, and a query tool that needs no log platform.

**Technology:** Python 3.9+ (stdlib), Node 18+ (`AsyncLocalStorage`), ASP.NET Core 8 (in-box JSON
console formatter), Java 17+ (`java.util.logging`), PowerShell 5.1+, POSIX sh + awk

## Why

Answers *"what happened to this request, across every service it touched, and did anything leak a
secret into the log?"*. Without one schema, every service logs differently. You can't join a web
tier's line to the worker that failed behind it. The first incident review then becomes
archaeology. A shared schema and a correlation-id rule fix that before the first deploy, not after
the first outage.

`logq.py` exists because a locked-down environment often has no log platform you can query. The
logs come to you as files. It answers *"show me this request's timeline"* and *"anything at error
level in this window?"* with nothing installed.

## Usage

```bash
# query: filters AND together
python logq.py --level warn logs/
python logq.py --where service=api --where status>499 --since 2h logs/ other.jsonl
python logq.py --follow 4bf92f3577b34da6a3ce929d0e0e4736 logs/        # one request, all files, in ts order
python logq.py count-by event --level error logs/
python logq.py slowest 10 --where event=http.request logs/
python logq.py --fail-on error --since 15m logs/                        # CI/deploy gate: exit 1 on any error
```

```python
import logging, log_kit                        # python/log_kit.py
log_kit.setup(service="orders-api", version="1.4.0", env="prod")
log = logging.getLogger(__name__)
with log_kit.bind(headers=request.headers):    # accept / mint correlation id
    log.info("order accepted", extra={"event": "order.accepted", "order_id": 42})
    with log_kit.timed(log, "db.query"):
        ...
    log_kit.http_request(url)                  # injects X-Correlation-ID + traceparent
```

```js
const lk = require('./node/log_kit');
const log = lk.createLogger({ service: 'orders-api', version: '1.4.0', env: 'prod' });
http.createServer(lk.httpMiddleware(log, async (req, res) => { log.info('hi', { event: 'x' }); res.end(); }));
```

```powershell
. .\powershell\LogKit.ps1
Initialize-JsonLog -Service nightly-export -Version 1.0.0 -Env prod -ConfigPath .\log-kit.example.json
[void](Set-LogCorrelation)
Write-JsonLog info 'export started' @{ event = 'export.start'; rows = 1200 }
```

```sh
. ./sh/log_json.sh; LOG_SERVICE=deploy-job; log_correlation "$INBOUND_ID" >/dev/null
log_json info "deploy started" event=deploy.start target=web
```

### Inputs

| Thing | Meaning |
|---|---|
| `log-kit.example.json` | service identity, level, and the **shared** `redaction` lists (`deny_keys`, `allow_keys`, `value_patterns`) read by Python (`Redactor.from_config`), Node (`Redactor.fromConfig`), PowerShell (`-ConfigPath`) and .NET (`LogKit:Redaction`) |
| `logq.py` paths | files, folders (recursive `*.log` `*.jsonl` `*.json` `*.ndjson`), or `-` for stdin |
| `--level` | minimum level |
| `--where` | `F=V`, `F!=V`, `F~REGEX`, `F>N`, `F<N`, `F?` (present). `F` may be flat (`err.type`) or a dotted path into nested objects or lists (`db.table`, `Scopes.0.correlation_id`) |
| `--since/--until` | RFC3339 or relative `30s` `15m` `2h` `7d` |
| `--grep` | regex over the raw line |
| `--json` / `--sort` | print raw lines / sort by `ts` |

## Output

Every variant writes records shaped as in [SCHEMA.md](SCHEMA.md). `logq` prints text lines by
default. `--follow` prefixes each line with `file:line` and prints a summary to stderr: services
touched, and end-to-end milliseconds. `count-by` prints `value<TAB>count`. `slowest` prints
duration, ts, service, event and correlation id.

Exit codes: 0 ok, 1 `--fail-on` matched, 2 bad input or a missing file.

### Folder map

| Folder | What | State |
|---|---|---|
| `python/log_kit.py` | `JsonFormatter`, `Redactor`, `bind()` on `contextvars`, `outgoing_headers()`, `http_request()`, `timed()` | tested |
| `node/log_kit.js` | `createLogger`, `withCorrelation` on `AsyncLocalStorage`, `httpMiddleware`, `fetchWithContext`, `timed` | tested (`node --test node/log_kit.test.js`) |
| `powershell/LogKit.ps1` | `Write-JsonLog`, `Set-LogCorrelation`, `Get-LogHeaders` | tested from `tests/` |
| `sh/log_json.sh` | `log_json`, `log_correlation`, `log_traceparent` | tested from `tests/` |
| `dotnet/` | `CorrelationMiddleware`, `CorrelationHandler` (HttpClient), `LogRedactor`, `appsettings.Logging.json` | **not compiled here** |
| `java/JsonLogFormatter.java` | JUL `Formatter` + `LogContext` (ThreadLocal, MDC-like, `wrap()` for executors) | **not compiled here** |

## Notes

- **The .NET variant uses the in-box JSON console formatter.** Its field names are
  `Timestamp`, `LogLevel`, `Message`, and `Scopes[]`, not SCHEMA.md's. That keeps the code free of
  third-party packages. Either map the fields at the collector, or query the nested names with
  `logq --where Scopes.0.correlation_id=<id>`. If schema-exact output matters more than staying
  in-box, write a custom `ConsoleFormatter`.
- **Key deny-listing matches substrings**, so `session` also redacts `session_id`. That is
  deliberate: over-redaction is cheap and a leaked secret is not. Add genuine exceptions to
  `allow_keys`.
- The `sh` variant covers a smaller value-pattern set (bearer, `key=value` secrets, URL
  credentials, access key ids, JWTs, `sk-` and VCS tokens). It runs one `awk` per line, which keeps
  it usable where process start-up is slow. It needs an awk with `{n,}` intervals: gawk, BSD awk,
  busybox, or mawk 1.3.4 or later.
- Context does not cross threads by itself in Python or Java. Use `contextvars.copy_context().run`
  in Python and `LogContext.wrap` in Java. Node's `AsyncLocalStorage` and .NET's `AsyncLocal`
  follow async flow without help.
- `logq --follow` matches `correlation_id` (or a `trace_id` field) exactly. It reads every file
  fully, so prefilter giant files with `--since`.
