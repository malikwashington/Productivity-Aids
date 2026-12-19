# Webhook Intake

Receive signed webhooks, queue them durably in SQLite, and dispatch each event once through a
lease/ack queue with retries, dead letters and replay.

**Technology:** Python 3.9+ (standard library only: `http.server`, `hmac`, `sqlite3`)

## Why

Answers *"did that event really come from the sender, did it arrive once, and did we act on it?"*

The usual first webhook handler checks nothing and does its work inside the request. Anyone who
can reach the endpoint can trigger the work. A slow job makes the sender time out and retry, so the
work runs twice. A crash loses the event for good. This module splits the job in two:

1. **`serve`** does only the cheap checks, all of which fail closed:
   - a body size cap;
   - an HMAC-SHA256 signature;
   - a timestamp-skew window;
   - delivery-id dedup.

   It then writes the event to SQLite and returns `202`, so nothing else happens inside the request.
2. **`work`** leases a job, which hides it from other workers for the visibility timeout. It then
   runs the dispatch command with the **event id as the idempotency key**, and acks the job. A
   failure is nacked with exponential backoff. Once `max_attempts` is exhausted, the job moves to a
   dead-letter table, where `replay` can requeue it after a fix.

The same verbs (lease, visibility timeout, ack, nack, dead letter, replay) map one-to-one onto
SQS, Service Bus and Pub/Sub. A design proven locally therefore carries over to a managed queue
unchanged. See the vendor folders.

## Usage

```bash
export WEBHOOK_SECRET=...            # the config names this variable; it never holds the value

python webhook_intake.py serve  --config intake.json            # 127.0.0.1:8787 by default
python webhook_intake.py work   --config intake.json            # PREVIEW: shows argv, leases nothing
python webhook_intake.py work   --config intake.json --apply    # drain the queue, then exit
python webhook_intake.py work   --config intake.json --apply --loop --poll 2   # long-running worker
python webhook_intake.py stats  --config intake.json --fail-on-dead            # monitor/CI: exit 1 on dead letters
python webhook_intake.py replay --config intake.json --job 7 --by ops-role     # or --all
python webhook_intake.py sign   --config intake.json --body sample.json        # headers for a curl test
```

Smoke-test a running `serve` with curl:

```bash
python webhook_intake.py sign --config intake.json --body sample.json > h.json
curl -sS http://127.0.0.1:8787/hooks/<source-name> --data-binary @sample.json \
  -H "Content-Type: application/json" \
  -H "X-Webhook-Signature: $(python -c "import json;print(json.load(open('h.json'))['X-Webhook-Signature'])")" \
  -H "X-Webhook-Timestamp: $(python -c "import json;print(json.load(open('h.json'))['X-Webhook-Timestamp'])")" \
  -H "X-Webhook-Delivery: $(python -c "import json;print(json.load(open('h.json'))['X-Webhook-Delivery'])")"
```

### Inputs

Copy `webhook-intake.example.json`.

| Key | Meaning |
|---|---|
| `scheme` | `generic`: `X-Webhook-Signature: sha256=hex(HMAC(secret, "<ts>.<body>"))` plus `X-Webhook-Timestamp` and `X-Webhook-Delivery`. `github`: `X-Hub-Signature-256` over the raw body, with `X-GitHub-Delivery` (see `github/`). Override individual header names with `scheme_overrides`. |
| `secret_env` | the env var **name**, or a list of names for rotation. Any listed secret verifies. A secret value is never printed or stored. |
| `max_skew_seconds` | timestamp window, both directions (default 300). It is ignored for schemes that send no timestamp. |
| `max_body_bytes` | size cap, checked against `Content-Length` before the body is read (default 1 MiB) |
| `require_delivery_id` | default `true`. When `false`, a delivery without an id is deduplicated by body sha256. |
| `accept_event_types` | allowlist. Other types get `200 ignored` and are recorded, but not queued. |
| `queue` | `db`, `spool_dir`, `visibility_timeout_seconds`, `max_attempts`, `backoff_seconds`, `max_backoff_seconds` |
| `dispatch` | `{"type":"cmd","argv":[...],"timeout_seconds":600}` or `{"type":"workflow","workflow":"<file>","runner":"<path>"}` |
| `routes` | optional per-event-type `dispatch` objects |

The argv placeholders are `{event_id}`, `{idempotency_key}` (the same as `{event_id}`),
`{delivery_id}`, `{event_type}`, `{payload_file}`, `{job_id}`, `{attempt}` and `{python}`. An
unknown placeholder is a config error (exit 2). The handler also receives `WEBHOOK_EVENT_ID`,
`IDEMPOTENCY_KEY`, `WEBHOOK_EVENT_TYPE`, `WEBHOOK_PAYLOAD_FILE` and `WEBHOOK_ATTEMPT` in its
environment. The intake secret env vars are **removed** from the handler's environment. Commands
run without a shell, with the config folder as the working directory.

**Workflow dispatch** uses the optional sibling `../workflow-runner/workflow_runner.py`. It runs:

```
python workflow_runner.py run --workflow <file> --run-id <event_id> --by webhook-intake
       --param event_id=... --param event_type=... --param payload_file=...
```

Override this with `dispatch.argv`. If the runner is missing, `work` exits 2 with a clear message
**before leasing anything**.

## Output

| Response | When |
|---|---|
| `202 {"status":"queued","event_id"}` | verified and new |
| `200 {"status":"duplicate"}` | the delivery id was already seen. 200 makes the sender stop retrying. |
| `200 {"status":"ignored"}` | the event type is not in `accept_event_types` |
| `401` | missing or bad signature, missing timestamp, or timestamp outside the window |
| `400` | missing delivery id |
| `411` / `413` | no `Content-Length` / body over the cap (the body is never read) |
| `404` | wrong path. `GET /healthz` returns `200` |
| `500` | the enqueue failed, so the sender should retry |

Rejection responses are deliberately generic (`{"status":"rejected"}`). The reason goes to stderr
and to the `rejections` table, and `stats` reports it. The stored headers drop the signature and
`Authorization`.

`work` prints one line per job (`DONE`, `RETRY`, `DEAD` or `LOST`) and a summary. SQLite tables:
`events`, `jobs`, `dead_letters` (kept after a replay, stamped `replayed_at`/`replayed_by`) and
`rejections`.

Exit codes:
- **0**: clean;
- **1**: a job failed during `work --apply`, or dead letters exist under `stats --fail-on-dead`;
- **2**: bad config, a missing secret env, or a missing workflow-runner (fail closed).

## Notes

- **Delivery is at least once, not exactly once.** Suppose a job's lease expires while its
  handler is still running (because the handler outran `visibility_timeout_seconds`). Another
  worker can then run it again, and the late ack is refused (`LOST`). Handlers must honour
  `IDEMPOTENCY_KEY`. The workflow-runner sibling does this for you, because it caches
  side-effect steps by idempotency key.
- When a lease expires on the job's last allowed attempt, the job is dead-lettered. It is not
  silently retried forever.
- The signature is checked over the **raw bytes**, before any JSON parsing. Re-serialising the
  JSON first is the classic bug that breaks verification.
- With schemes that send no timestamp (GitHub), replay protection relies on dedup alone. Keep the
  queue DB, and do not prune `events` more aggressively than a replay could matter.
- `serve` speaks plain HTTP and binds to `127.0.0.1` by default. Put a TLS-terminating reverse
  proxy in front of it. It is a single process on `ThreadingHTTPServer`, which suits modest volume.
  For high volume, use a managed queue (see `sqs/`, `azure-service-bus/` and `pubsub/`) and keep
  this module's dispatch semantics.
- The workflow-runner exits 0 when a run is paused for approval, so the intake job is acked. The
  approval and resume then happen in workflow-runner (`approve` / `resume --run <event_id>`).
- Vendor folders: `github/` (scheme preset, tested offline against GitHub's documented signature
  vector). `sqs/`, `azure-service-bus/` and `pubsub/` hold CLI receive/ack presets and notes only,
  and are **not executed**.
