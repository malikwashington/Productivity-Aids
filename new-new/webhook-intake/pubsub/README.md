# Pub/Sub adapter notes (not executed)

`pubsub.preset.json` maps the intake verbs to `gcloud pubsub subscriptions` on a pull subscription:

| Intake verb | Pub/Sub equivalent |
|---|---|
| lease + visibility timeout | `pull` (the subscription's ack deadline is the visibility timeout) |
| ack | `ack --ack-ids` |
| nack with backoff | `modify-message-ack-deadline` (0 = redeliver now) |
| max attempts, then dead letter | dead-letter policy `--max-delivery-attempts` with a dead-letter topic |
| replay | `seek --time` (needs message retention), or republish from the dead-letter topic |
| idempotency key | `messageId`. Subscriptions can enable exactly-once delivery, but keep the handler idempotent anyway |

The message `data` arrives base64-encoded, so decode it before you write the payload file. For a
push subscription, use `serve` behind an authenticating proxy instead: Pub/Sub push sends an OIDC
token, not an HMAC, so verifying it is outside this module. These presets were not run here.
