# Consumer expectations

A minimal, broker-free stand-in for consumer-driven contracts: each consumer writes down **only the
fields it actually reads**. The provider runs `verify-consumer` in CI against its spec (static) and
against a running instance (`--live`).

**Technology:** JSON, checked by `../contract_check.py verify-consumer`

## Why

Answers *"which of my response fields can I change without breaking someone?"*. `diff` treats
every removed field as breaking, which is safe but noisy. Consumer files narrow that down to the
fields someone really reads, and they name the consumer that reads each one, which tells you who to
call before you ship.

## Usage

```bash
python ../contract_check.py verify-consumer --spec api.json --expectations consumer.example.json
python ../contract_check.py verify-consumer --spec api.json --expectations consumer.example.json --live --base-url http://127.0.0.1:8080
```

### Inputs

```json
{"consumer": "web-frontend", "provider": "items-api",
 "interactions": [
  {"name": "item detail page",
   "request":  {"method": "GET", "path": "/api/v1/items/1"},
   "response": {"status": 200, "fields": {"id": "integer", "tags[]": "string"}},
   "optional": []}
 ]}
```

| Key | Meaning |
|---|---|
| `request.path` | a **concrete** path; it is matched to the spec template (`/api/v1/items/{id}`) |
| `response.fields` | `path: type`. The path is dotted, and `[]` means every array element (`items[].id`). The type is `string`, `integer`, `number`, `boolean`, `object`, `array`, `null` or `any`. `number` accepts `integer` |
| `optional` | fields the consumer copes without. Otherwise the field must be `required` all along its path in the spec |

## Output

One PASS/FAIL line per interaction, with reasons. Static checks catch a field that is absent from
the schema, a field that is not guaranteed (not `required`), and a type the consumer can't take
(including `nullable`). Live checks catch a status mismatch, a missing field, or a wrong runtime
type in any array element. Exit codes: 0 all satisfied, 1 any failure, 2 bad input.

## Notes

- Keep one file per consumer in the provider repo (`contracts/<consumer>.json`), and have the
  consumer team own it through CODEOWNERS. That is the "broker".
- A request body in `request.body` is sent on `--live`, so you can cover POST interactions.
  Point `--live` at a test instance, never at production data.
