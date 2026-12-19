# Smoke Probe

Config-driven smoke checks for a fresh deploy: HTTP, TCP, command and `/version` digest probes, an uptime watch, and a small, capped load check.

**Technology:** Python 3.9+ (standard library only), plus a PowerShell 5.1 port of `run` for HTTP probes

## Why

Answers *"is the thing we just deployed actually up, answering correctly, fast enough, and running
the build we think it is?"*. "The pipeline went green" only tells you the deploy command exited 0.
A deploy can succeed and still leave the old pods serving traffic, a broken auth path, a database
port nobody opened, or a health endpoint that says `ok` while its dependencies are down.

One `probes.json` holds the checks. The same file is the post-deploy gate in CI, the scheduled
uptime check, and the quick "does it fall over at 20 rps" check. The `version` probe closes the loop
with `deploy-promote`: it fails unless the service reports the exact digest that was promoted.

## Usage

```bash
# post-deploy gate: exit 1 on any failure, JUnit for the CI test widget
python smoke_probe.py run --config probes.json --junit smoke.xml --json smoke.json

# only some probes; a private CA; an explicit proxy
python smoke_probe.py run --config probes.json --only health deployed-build \
    --ca-bundle ./internal-ca.pem --proxy http://proxy.example.com:8080

# uptime: one round a minute for an hour, one JSONL line per round
python smoke_probe.py watch --config probes.json --every 60 --count 60 --out uptime.jsonl

# smoke-level load: 10 rps for 30 s on one probe; fail on >1% errors or p95 > 500 ms
python smoke_probe.py load --config probes.json --probe health --rps 10 --duration 30 \
    --concurrency 4 --max-error-rate 0.01 --p95-ms 500

# bootstrap probes from an OpenAPI (JSON) spec: GET probes for parameterless paths
python smoke_probe.py from-openapi openapi.json --base-url https://svc.example.com --out probes.json

# Windows host with no Python: HTTP and version probes from the same file
powershell -NoProfile -ExecutionPolicy Bypass -File powershell/smoke.ps1 -Config probes.json -Json smoke.json
```

### Inputs

`probes.json`: copy `smoke-probe.example.json`. `defaults` apply to every probe unless the probe
overrides them.

| Key | Applies to | Meaning |
|---|---|---|
| `timeout_s` | all | per-attempt timeout (default 10) |
| `max_ms` | all | latency budget per attempt; slower is a failure (default 2000) |
| `retries`, `backoff_s` | all | retries after the first attempt; waits `backoff_s * 2^n` (defaults 2, 0.5) |
| `deadline_s` | defaults only | overall budget for the whole run; no retry starts after it (default 60) |
| `ca_bundle`, `proxy` | http | PEM bundle for TLS; explicit proxy. Without `proxy`, `HTTP(S)_PROXY` / `NO_PROXY` apply |
| `method`, `url`, `body` / `json_body` | http | request; `json_body` sets `Content-Type: application/json` |
| `headers` | http | static, non-secret headers |
| `headers_env`, `header_prefix` | http | `{"Authorization": "SMOKE_TOKEN"}` sends `$SMOKE_TOKEN`, prefixed by e.g. `"Bearer "` |
| `expect_status` | http | int or list (default 200) |
| `asserts` | http | `{"path": "$.a.b[0].c", "equals": v}`, `{"path", "exists": bool}`, `{"path", "regex"}`, `{"regex"}` on the raw body |
| `follow_redirects` | http | `false` lets you assert on a 3xx |
| `url`, `path`, `expect_digest` / `expect_digest_env` | version | GET, then `path` (default `$.digest`) must equal the expected digest |
| `host`, `port` | tcp | TCP connect check |
| `argv`, `expect_exit`, `stdout_regex` | command | list argv, run with no shell (a string is refused) |

JSONPath-lite supports `$`, `.key`, `['key-with-dash']` and `[index]`. No filters or wildcards: if
you need those, the assertion belongs in a test suite, not a smoke check.

## Output

```
PASS  health                           41.2ms  status 200
FAIL  deployed-build                   18.0ms  $.digest = sha256:9f1c... (want sha256:abc1...)
PASS  authenticated-read              120.4ms  status 200 after 2 attempts

2/3 probes passed
```

- `--json`: `{"ok", "at", "results": [{name, type, ok, ms, attempts, detail}]}`
- `--junit`: one `<testcase>` per probe, `<failure>` carrying the detail
- `watch --out`: one JSONL line per round: `ts`, `ok`, `passed`, `failed`, `failing`, per-probe `ms`
- `load`: `requests`, `errors`, `error_rate`, `achieved_rps`, `p50_ms`, `p95_ms`, `p99_ms`, `max_ms`, `breaches`

Exit codes: 0 all pass, 1 any probe failed (`run`, any round failed in `watch`, a budget breached in `load`), 2 bad input or config.

## Notes

- **Load ceiling.** `load` is a smoke-level check that answers "does it survive a modest, steady
  rate", not a load-test harness. The code refuses (exit 2) anything above **50 rps**, **16
  concurrent workers** or **300 seconds**. Requests are scheduled open-loop at `i / rps`. If the
  service is slower than `concurrency / rps`, achieved rps drops below target, and the summary shows
  that. Percentiles are nearest-rank. For capacity planning use a real load tool, run with the
  owner's agreement, against a non-production environment.
- **Secrets.** Header values come from environment variables named in the config. They are sent,
  never printed, and never written to `--json`, `--junit` or the watch log (a test checks this). A
  missing variable fails that probe with the variable *name*.
- **Command probes** run with `shell=False` from a list argv, so config cannot smuggle in shell
  syntax.
- **TLS.** `--ca-bundle` / `ca_bundle` replaces the default trust store for that run. Verification
  cannot be switched off; that is deliberate.
- **from-openapi** reads JSON specs only (no YAML parser in the standard library). It skips templated
  paths (`/items/{id}`) and operations with required parameters, and takes the first 2xx response as
  `expect_status`. Review the output before use, because a GET is not always safe to call.
- **Scheduling templates** live in `scheduled/`: `crontab.txt`, a hardened systemd
  `smoke-probe.service` + `smoke-probe.timer`, and `smoke-probe-task.xml` for Windows Task
  Scheduler (UTF-16, as `schtasks /Create /XML` expects). Each runs `watch --count 1` per tick.
  These templates have not been installed on a scheduler here.
- **PowerShell port** (`powershell/smoke.ps1`) covers `run` for `http` and `version` probes:
  status, asserts, `max_ms`, retries with backoff, the overall deadline, `headers_env`, the proxy and
  `--json`. It reports `tcp` and `command` probes as `SKIP`. TLS uses the Windows certificate store,
  because 5.1 has no CA-bundle option, so import a private CA there. It was checked with the
  PowerShell parser and run against a local 127.0.0.1 server.
- Tests start `http.server` on `127.0.0.1:0` in a thread and make no other network calls:
  `python -m unittest discover -s tests`.
