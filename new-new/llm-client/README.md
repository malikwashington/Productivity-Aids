# LLM Client

One provider-neutral LLM call: stdlib HTTP, jittered retries, local cost and a budget, and mock, record and replay modes, so tests never touch the network.

**Technology:** Python 3.9+ standard library only (http.client, json, hashlib, hmac). No vendor SDKs.

## Why

Answers *"can I call a model from a locked-down box with nothing installed, and prove afterwards what
was sent, what it cost, and that CI never made a live call?"*.

In a new environment the first blocker is rarely the model. It is that nobody will approve another
SDK, the proxy breaks streaming, retries are missing or hammer the endpoint, and nobody knows what
last week cost. This client is one file you can read end to end. The same `Request` works on six
backends, and every billable call lands in a ledger.

## Usage

```bash
# offline smoke test (mock mode, echo responder)
python llm_client.py ask "hello" --config llm-client.example.json

# live call with a hard spend cap (refused once the ledger total reaches it)
python llm_client.py ask "Summarise: ..." --config llm-client.json --mode live --budget-usd 5

# record cassettes once, then replay forever in CI (a miss fails, it never goes live)
python llm_client.py ask "hello" --config llm-client.json --mode record
python llm_client.py ask "hello" --config llm-client.json --mode replay

python llm_client.py models --pricing pricing.json      # which models are priced
python llm_client.py cost --ledger out/ledger.jsonl     # spend so far
python llm_client.py hash "hello" --config llm-client.json   # the fixture key for a request
```

Library use (this is the interface the sibling modules use):

```python
from llm_client import Client, Request
client = Client.from_config("llm-client.json")
resp = client.call(Request(model="claude-sonnet-5-5",
                           messages=[{"role": "user", "content": "hi"}],
                           metadata={"actor": "svc-report", "purpose": "summary"}))
resp.text, resp.tool_calls, resp.usage, resp.cost_usd, resp.request_sha256
```

### Inputs

| Config key | Meaning |
|---|---|
| `provider` | `anthropic` \| `bedrock` \| `vertex` \| `azure-openai` \| `openai-compatible` \| `ollama` |
| `mode` | `live` \| `mock` \| `record` \| `replay` (default `mock`, so nothing goes live by accident) |
| `api_key_env` / `token_env` | the **name** of the env var holding the secret, never the value |
| `timeouts` | `connect_s` and `read_s`, applied separately |
| `retry` | `max_attempts`, `base_delay_s`, `max_delay_s`, `budget_s` (hard wall-clock cap across all attempts) |
| `pricing` | path to a pricing file (copy `pricing.example.json` and fill it in) |
| `budget_usd` / `--budget-usd` | refuse calls once the `ledger` total reaches this amount |
| `ledger` | JSONL spend ledger, one line per live or record call |
| `fixtures_dir` / `cassettes_dir` | mock fixtures and recorded cassettes, keyed by `request_sha256` |
| `cache_dir` | optional exact-match response cache (there is no semantic cache, on purpose) |
| `pre_send` | `"file.py:function"` that receives the `Request` before it is hashed or sent, e.g. `../redact` |
| `cassette_redact` | `"file.py:function"` that receives cassette JSON text and returns redacted text |
| `audit` | `{"path": "...", "content": "hash"}` to append every call to `../llm-audit` |
| `mock_default` | `"echo"` makes a mock miss echo the prompt instead of failing |

Provider adapters, each `<vendor>/adapter.py` with `build_request(Request, cfg) -> (url, headers, body)` and `parse_response(json) -> Response`:

| Folder | Endpoint | Auth |
|---|---|---|
| `anthropic/` | `POST /v1/messages`, `anthropic-version: 2023-06-01`. Tool use, and `cache_control` passed through on system and tools | `x-api-key` from env |
| `bedrock/` | `InvokeModel` `/model/<id>/invoke`, `anthropic_version: bedrock-2023-05-31` | SigV4, stdlib hmac |
| `vertex/` | `.../publishers/anthropic/models/<m>:rawPredict`, `vertex-2023-10-16` | bearer from env, or an argv `token_command` (no shell) |
| `azure-openai/` | `/openai/deployments/<deployment>/chat/completions?api-version=` | `api-key` header, or an Entra bearer from env |
| `openai-compatible/` | `<base_url>/chat/completions`, for gateways and vLLM | optional bearer |
| `ollama/` | `/api/chat`, `stream: false` | none (local) |

## Output

- `Response(text, tool_calls=[{id,name,input}], stop_reason, usage={input_tokens,output_tokens,cache_read,cache_write}, cost_usd, latency_ms, request_sha256, provider, model, raw)`.
- `request_sha256` is a canonical-JSON hash of provider, model, system, messages, tools, max_tokens, temperature and extra. Metadata is excluded, so the actor never changes the fixture key.
- Cassettes keep the URL, the non-secret headers, the request body and the response body. Any header or query parameter whose name matches `auth|key|token|secret|cookie|signature|credential|x-amz-` is dropped.

Exit codes: 0 ok, 1 the call failed, the budget refused it, or a replay or mock missed; 2 bad config.

## Notes

- **Retries** fire only on 408, 409, 429, 5xx and 529 (overloaded), and on connect or read failures. They use full-jitter exponential backoff and honor `retry-after` and `retry-after-ms`. Any other 4xx fails immediately.
- **Pricing is yours to fill in.** Every hosted price in `pricing.example.json` is a placeholder string, so those models are *unpriced*. An unpriced model reports `cost_usd: null`, and if a budget is set its calls are refused (fail closed). Partner platforms (Bedrock, Vertex) price separately.
- Mock and replay calls are not written to the ledger, because they cost nothing. A cache hit reports `cost_usd: 0`.
- If `audit` is configured and `../llm-audit` is missing, the client refuses to start. It does not quietly run without the trail.
- **Current Claude models:** `claude-opus-5-5` and `claude-sonnet-5-5` reject forced `tool_choice` (`any` or `tool`) and reject non-default sampling parameters. Leave `temperature` as `None` for them; the adapter omits it then. `../structured-output/anthropic` handles the tool-choice difference.
- On Bedrock, newer models may also be offered on the Messages-API ("Mantle") endpoint. This adapter targets `InvokeModel`, which works with any Anthropic model ID or inference-profile ID you put in `model_map`.
- The SigV4 signer is tested against the AWS published `get-vanilla` test-suite vector and the documented signing-key derivation example.
- The vendor folder is named `anthropic/`. If you also install the official `anthropic` SDK and run Python *from this folder*, `import anthropic` can resolve to this folder. The client itself never imports the SDK.
- Streaming is not implemented. Use a generous `read_s` for large `max_tokens`.
