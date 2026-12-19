# GitHub webhook preset

Use `github.example.json` with `scheme: "github"`.

| Item | GitHub behaviour | How intake handles it |
|---|---|---|
| Signature | `X-Hub-Signature-256: sha256=<hex HMAC-SHA256(secret, raw body)>` | verified with a constant-time compare against every secret in `secret_env` |
| Delivery id | `X-GitHub-Delivery` (a GUID, the same on a manual redeliver) | dedup key, so a redelivery from the GitHub UI is answered `200 duplicate` |
| Event type | `X-GitHub-Event` | the `{event_type}` placeholder, `accept_event_types` and `routes` |
| Timestamp | **not sent** | no skew window. Replay protection relies on delivery-id dedup, so keep the queue DB for as long as a replay could matter |
| Body cap | GitHub caps payloads at 25 MB | `max_body_bytes` 26214400 |
| Legacy `X-Hub-Signature` (SHA-1) | still sent | ignored on purpose |

Set up (in the repository or organisation webhook settings): set the content type to
`application/json`, use a random secret of 32 or more bytes, kept in the env var named by
`secret_env`, and point the URL at a reverse proxy that terminates TLS in front of `serve`.
`serve` speaks plain HTTP and binds to 127.0.0.1 by default.

Verified offline against the documented example from GitHub's "validating webhook deliveries" page:
secret `It's a Secret to Everybody`, body `Hello, World!` gives
`sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17`. See
`tests/test_webhook_intake.py`.

Not executed here: a live delivery from GitHub.
