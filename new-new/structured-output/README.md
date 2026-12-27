# Structured Output

Gets JSON out of a model that actually matches a schema, or fails loudly with the exact reasons.

**Technology:** Python 3.9+ standard library only

## Why

Answers *"is this model output the shape my pipeline expects, and if not, can the model fix it
itself?"*.

Pipelines built on model output tend to fail the same way. The model wraps the JSON in prose or a
fence, adds a trailing comma, or invents a field, and the parser throws far from the cause. Or
worse, nothing validates the output and a wrong enum flows into a report. This module extracts
the JSON defensively and validates it against a schema with JSON-pointer error paths. Then it feeds
**those exact errors** back to the model, so the repair is targeted rather than "try again".

## Usage

```bash
python structured_output.py validate --schema schema.example.json output.json
python structured_output.py validate --schema schema.example.json --extract model-reply.txt
python structured_output.py extract model-reply.txt
```

```python
from structured_output import call_structured, validate, extract_json
result = call_structured(client, request, schema, max_repairs=2, strategy="text")
result.value, result.attempts, result.error_history
```

`client` is any object with `.call(request) -> response` that has `.text` and `.tool_calls`, such as `../llm-client`.

### Inputs

| Input | Meaning |
|---|---|
| `--schema` | a JSON Schema using the supported subset (below) |
| `file` | the JSON to check. With `--extract`, raw model text to extract it from first. |
| `strategy` | `text` (any provider) \| `anthropic-tool` \| `azure-json-schema` |
| `max_repairs` | re-asks after the first attempt (default 2, so at most 3 calls) |

Supported keywords: `type, required, properties, additionalProperties, enum, const, minimum, maximum, exclusiveMinimum, exclusiveMaximum, minLength, maxLength, pattern, items, minItems, maxItems, minProperties, uniqueItems, oneOf, anyOf, allOf`, local `$ref` (`#/$defs/...`). The CLI prints a `warning: not enforced:` line for any other keyword, such as `format` or `patternProperties`, so you never assume a check that is not there.

## Output

- `validate` prints one `<json-pointer>: <message>` line per error, or `valid`.
- `call_structured` returns `StructuredResult(value, attempts, responses, error_history)`, or raises `StructuredOutputError` carrying `.errors`, `.attempts` and `.last_text`.

Exit codes: 0 valid, 1 invalid, 2 bad input (an unreadable file, invalid JSON, or a bad schema).

## Notes

- **Empty required values are missing.** A required property whose value is `None`, `""`, `[]` or `{}` is reported as `missing required property 'k'`, unless that property's own schema explicitly accepts the value: an `enum` or `const` that contains it, `"null"` in `type` (for `None`), or `minLength: 0`, `minItems: 0` or `minProperties: 0` written in the schema. A bare `"type": "string"` does not accept `""`. There is no flag, so the rule is the same for model output and tool arguments. Validate against your own schema, not `strict_copy`'s output: `strict_copy` drops `minLength`/`minItems`/`pattern` for providers, and the acceptance lives in the original.
- `check_provider_schema(schema, provider)` lists the keywords `PROVIDER_UNSUPPORTED[provider]` names (for `anthropic`: `oneOf`, `allOf`, `not`, `$ref`, `$defs`, `prefixItems`, `if`, `then`, `else`), each with where it is. `call_structured(strategy="anthropic-tool")` raises `SchemaError` before `client.call` when it is non-empty, so inline any `$ref` first (the shipped `schema.example.json` has none). It took over `check_schema` from llmkit's retired Anthropic client.
- `object_schema(**props)` builds a closed object with every property required; `strict_copy(schema)` drops `STRICT_DROP` (`minLength`, `minItems`, `pattern`) for providers whose strict mode refuses them. They moved here from `llmkit/jsonschema_lite.py`, which is gone, as is `llmkit.runners.extract_json`.
- `extract_json(text, envelope_key="responses")` tries the balanced object starting at the first `{"responses"` before the other candidates, because the first `{` in a reply is often an echoed schema. A cut-off envelope is skipped, so the scan may return a smaller object inside it; check the shape you get back.
- `extract_json` tries, in order: fenced blocks, the whole text, then each balanced `{...}` / `[...]` span. The span scan is string-aware, so braces and escaped quotes inside strings do not confuse it. Then it repeats all of that with trailing commas stripped, also string-aware. It never evaluates code.
- **Vendor strategies are hints, not trust.** The root validator re-checks every vendor result.
  - `anthropic/tool_mode.py` passes the schema as one tool's `input_schema`. Models in `NO_FORCED_TOOL_CHOICE` (including `claude-opus-5-5` and `claude-sonnet-5-5`) reject a forced `tool_choice` with HTTP 400. For those it sends `tool_choice: auto` with `strict: true` (when the schema is an object with `additionalProperties: false`) plus an instruction to call the tool. If the model answers in text anyway, the text path takes over. Set `request.extra["tool_choice"]` to override.
  - `azure-openai/json_schema.py` sets `response_format: {"type": "json_schema", ...}`, strict only when the schema permits it.
- The tool-mode repair loop sends the errors back as an `is_error` `tool_result`, the shape the Messages API expects after a `tool_use`.
- A `$ref` cycle with no progress is caught after 64 levels of recursion and reported as a schema error.
