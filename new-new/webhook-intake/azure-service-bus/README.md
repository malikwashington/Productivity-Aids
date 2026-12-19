# Azure Service Bus adapter notes (not executed)

`az servicebus` manages namespaces and queues but cannot receive messages. The presets in
`service-bus.preset.json` use the Service Bus REST peek-lock API with `curl` and an Entra access
token from `az account get-access-token`. That needs no SDK, so every call can be reviewed.

| Intake verb | Service Bus equivalent |
|---|---|
| lease + visibility timeout | peek-lock `POST .../messages/head` (the queue `LockDuration` is the visibility timeout) |
| ack | `DELETE .../messages/{MessageId}/{LockToken}` (complete) |
| nack | `PUT .../messages/{MessageId}/{LockToken}` (unlock; redelivered at once, with no backoff) |
| max attempts, then dead letter | queue `MaxDeliveryCount`, then `<queue>/$deadletterqueue` |
| idempotency key | `MessageId`. Enable duplicate detection on the queue as a second line of defence |

The caller needs the role "Azure Service Bus Data Receiver" on the queue. These presets were not
run here.
