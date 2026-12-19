# SQS adapter notes (not executed)

When the sender already publishes to SQS (often via SNS or EventBridge), pull from the queue
instead of exposing an HTTP endpoint. `sqs.preset.json` maps the intake verbs to the `aws` CLI:

| Intake verb | SQS equivalent |
|---|---|
| lease + visibility timeout | `receive-message --visibility-timeout` |
| ack | `delete-message --receipt-handle` |
| nack with backoff | `change-message-visibility` (sets when the message becomes visible again) |
| max attempts, then dead letter | queue redrive policy `maxReceiveCount`, pointing at a DLQ |
| replay | `start-message-move-task` from the DLQ back to the source |
| idempotency key | `MessageId`, or a FIFO `MessageDeduplicationId` |

SQS standard queues deliver at least once, so the handler must still honour the idempotency key.
The bridge loop (receive, then run the same `dispatch.argv`, then delete or change visibility) is
not in the core script, because it needs the `aws` CLI and credentials. These presets were not run
here.
