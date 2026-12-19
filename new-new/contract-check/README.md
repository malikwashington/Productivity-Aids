# Contract Check

API contract testing with the standard library. It validates responses against OpenAPI, diffs
specs for breaking changes, snapshots response shapes, serves a mock built from the spec's
examples, and verifies consumer expectations.

**Technology:** Python 3.9+ (stdlib only)

## Why

Answers *"will this API change break anyone, and does the running service still return what the
spec says?"*. The usual tools (Pact, Schemathesis, Prism, a contract broker) are a dependency
review, a server, and a day of setup each. In a locked-down environment you may never get them
approved. Five commands cover the questions that matter on day one:

| Command | Question it answers |
|---|---|
| `validate` | does this response (recorded file, or `--live`) match the spec? |
| `diff` | does the new spec break existing clients? Exit 1 gates the PR |
| `snapshot` / `verify` | has the *shape* of a response changed since we last looked, even where there is no spec? |
| `mock` | can the frontend, a demo or a consumer test run before the backend exists? |
| `verify-consumer` | are the fields each consumer actually reads still there? ([consumer/](consumer/README.md)) |

## Usage

```bash
# validate recorded responses listed in a cases file, or the same cases live
python contract_check.py validate --spec api.json --config contract-check.example.json
python contract_check.py validate --spec api.json --config contract-check.example.json --live --base-url http://127.0.0.1:8080
python contract_check.py validate --spec api.json --path "/api/v1/items/{id}" --method get --status 200 resp1.json resp2.json

# PR gate: old spec (from the main branch) vs new
git show origin/main:api/openapi.json > /tmp/base.json
python contract_check.py diff /tmp/base.json api/openapi.json           # --json for machine output

# shape drift
python contract_check.py snapshot --config cases.json --live --base-url http://127.0.0.1:8080 --out shapes.json
python contract_check.py verify   --config cases.json --live --base-url http://127.0.0.1:8080 --snapshot shapes.json

# the demo stage
python contract_check.py mock --spec api.json --port 8080 --latency-ms 200 --error-rate 0.1 --seed 1
curl -H "Prefer: code=404" http://127.0.0.1:8080/api/v1/items/1         # pick a documented response
curl -H "Prefer: example=created" -X POST ...                           # pick a named example

python contract_check.py verify-consumer --spec api.json --expectations consumer/consumer.example.json
```

In Git Bash, set `MSYS_NO_PATHCONV=1` first. Otherwise a bare `--path /api/...` argument gets
rewritten into a Windows path.

### Inputs

| Input | Meaning |
|---|---|
| `--spec` | OpenAPI 3.0 as **JSON**. The standard library has no YAML parser, so convert once and commit the JSON |
| `--config` | cases file (`contract-check.example.json`). Each case has a `name`, a recorded `file` (relative to the config), a concrete `request_path` for `--live`, the spec template `path` (inferred from `request_path` when omitted), `method`, `status`, and an optional `body` |
| `--live --base-url` | fetch the cases instead of reading files. GET unless the case has a `body` |
| `mock` switches | `--latency-ms` added to every response. `--error-rate 0..1` returns 503 with `X-Mock-Injected: true`. `--seed` makes the failures reproducible |

**Schema subset:** `type` (with OpenAPI `nullable`), `required`, `properties`,
`additionalProperties` (bool or schema), `enum`, `const`, `minimum` / `maximum` / exclusive
bounds, `minLength` / `maxLength`, `pattern`, `items`, `minItems` / `maxItems`, `oneOf` / `anyOf`
/ `allOf`, local `$ref`, and `format` for `date`, `date-time`, `email` and `uuid`.

## Output

- `validate` prints PASS/FAIL per response, with JSON-path errors (`$.items[0].status: "deleted"
  not in enum [...]`).
- `diff` prints a BREAKING list and a NON-BREAKING list, and exits 1 if anything is breaking.
  These count as breaking:

  | Change | Why it breaks |
  |---|---|
  | path or method removed | callers get 404 / 405 |
  | success response code removed, JSON body removed | parsers fail |
  | response field removed, or no longer `required` | consumers reading it get undefined |
  | response type changed, response enum **widened** | consumers' switch statements and parsers meet values they have never seen |
  | new required request field or parameter, request body now required | existing calls get 400 |
  | request type or enum **narrowed**, request `max*` lowered or `min*` raised | values that were valid yesterday are rejected |
  | parameter location changed (`query` → `header`) | the server stops seeing the value |

  Additions (paths, methods, optional parameters, response fields, response codes) and request
  widening count as non-breaking.
- `snapshot` writes `{name: {sha256, shape}}`. A shape keeps keys and types and drops values, and
  arrays collapse to the union of their element shapes. `verify` prints ok, CHANGED (with the
  changed paths), NEW or MISSING, and exits 1 on any drift.
- `mock` matches the most specific path template. It validates request bodies (400 with errors),
  answers 404 for unknown paths and 405 with `Allow` for unknown methods, and serves `example`, then
  the first or a named entry of `examples`, then a value synthesised from the schema.

Exit codes: 0 clean, 1 violation, breaking change or drift, 2 bad input.

## Notes

- `diff` compares schemas structurally and follows `$ref`. It does not prove semantic
  compatibility. A field that keeps its name and type but changes meaning passes, and that is
  what consumer files and ADRs are for.
- Response `additionalProperties: false → true` counts as non-breaking. Strict clients that
  reject unknown fields should say so in a consumer file.
- The mock is for demos and consumer tests, not load tests: it is single-process and keeps no
  state, so a POST does not make a later GET return the new item.
- `examples/api.v1.json` → `examples/api.v2.json` exercises every breaking class.
  `examples/responses/get_item_bad.json` fails seven different keywords.
