# LLM Client

One provider-neutral LLM call: stdlib HTTP, jittered retries, a privacy step before anything is sent, and mock, record and replay modes, so tests never touch the network.

This module keeps the wire. Cost, the budget and prompt-cache outcomes come from three libs, found by name through `_kitpath` and loaded on first use:

| Lib | What llm-client takes from it |
|---|---|
| `pricing` | the price table (`cost.load_prices`, `validate_table`) and each call's cost (`cost.cost`) |
| `spend` | the budget: `ledger.LedgerSpend` reserves before a call and settles or releases after; `ledger_total`, `open_reserves`, `release_reserve` for the `cost` and `release` commands |
| `promptcache` | the `PrefixTracker` each `runner` owns, which names every call's cache outcome |

`redact` is optional, and becomes required once `privacy.policy` is set. A missing required module exits 2.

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

# live call with a hard spend cap (refused if it could take the ledger past it)
python llm_client.py ask "Summarise: ..." --config llm-client.json --mode live --budget-usd 5

# record cassettes once, then replay forever in CI (a miss fails, it never goes live)
python llm_client.py ask "hello" --config llm-client.json --mode record
python llm_client.py ask "hello" --config llm-client.json --mode replay

python llm_client.py models --pricing pricing.json      # which models are priced
python llm_client.py cost --ledger out/ledger.jsonl     # spend so far, plus open budget reserves
python llm_client.py release <reserve-id> --ledger out/ledger.jsonl [--apply]   # close a reserve a crash left open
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

# prompt in, text out, for llmkit-style callers; one promptcache PrefixTracker per runner
ask = client.runner("claude-sonnet-5-5", system="Be brief.", cache_ledger="out/cache.jsonl")
text = ask(prompt, label="case-7")
```

`runner(model=None, *, system=None, max_tokens=1024, cache_ledger=None, stop_on_prefix_change=True, temperature=None, response_format=None, extra=None, timeout=None, max_retries=None)` returns `run(prompt, *, label="")`, which sends one user message and returns the reply text. Each call's cache outcome is named from the prompt's `PREFIX_MARKER` and the reported `cache_read` (see `libs/promptcache`), and appended to `cache_ledger` when one is given. A changed prefix raises by default (`stop_on_prefix_change=True`; use one runner per stable prefix, or pass `False`). The cache ledger rows also carry the label, provider, model, token counts, retries, seconds and, when the config names a price table, `cost_usd`; a named table (even an empty one) that lacks the model raises `ConfigError` when the runner is built, and a named price file that does not exist raises `ConfigError` at construction. With no `pricing` key in your config nothing is checked. `temperature`, `response_format` and `extra` go into every body; `timeout` (read seconds) and `max_retries` replace the config's for this runner. A response over 8 MiB is refused. Errors from the call are `LLMError`, but not every error is: a timeout can surface as `TimeoutError`, a redaction failure as `RedactError`, a bad argument as `ValueError`, and a file problem (ledger, cache, cassette) as `OSError`. Catch those too.

`Client(..., write_guard=fn)` calls `fn(path)` on each path a billed call will write (ledger, exact cache, cassette) before the call is sent, and the runners pass it to promptcache for the cache ledger. llmkit passes `fsio.assert_write_allowed`. Without one, paths are not checked. The guard does not cover the `audit` path: the llm-audit trail is written by llm-audit itself, wherever the config points.

`concurrency_cap(preset, model)` is the account-level cap that preset's provider publishes for the model, from the adapter's `PRESETS` data (DeepSeek: 500 for `deepseek-v4-pro`, 2500 for `deepseek-v4-flash`; Moonshot 64; vLLM 256), so a caller can size its fan-out. llm-client does not rate-limit itself, and caps change: check the provider's docs. A name that is not a preset is a `ConfigError`.

The wire refuses what would corrupt or leak a call: a reply holding `NaN`, `Infinity` or a number too large for a float is `LLMError` (not JSON); redirects are never followed, so a 3xx is an error and the key header never goes to another host; `Request.extra` is merged into the body, so `{"output_config": {"effort": "low"}}` reaches Anthropic as written. These moved here from llmkit's two retired HTTP clients.

### Inputs

The Client copies its `privacy` value at construction: a later change to the caller's `privacy` dict is not seen by it, or by a copy of it; build a new Client to change it.

| Config key | Meaning |
|---|---|
| `provider` | `anthropic` \| `bedrock` \| `vertex` \| `azure-openai` \| `openai-compatible` \| `ollama` |
| `mode` | `live` \| `mock` \| `record` \| `replay` (default `mock`, so nothing goes live by accident) |
| `api_key_env` / `token_env` | the **name** of the env var holding the secret, never the value. The value must be printable ASCII (surrounding whitespace is trimmed); anything else is a config error that names the variable, never the value, and nothing is sent |
| `preset` | `openai-compatible` only: `deepseek`, `moonshot` or `vllm`. It supplies `base_url` (vllm's can come from `VLLM_BASE_URL`), `api_key_env` (`DEEPSEEK_API_KEY`, `MOONSHOT_API_KEY`, `VLLM_API_KEY`, the last one optional) and where the provider reports cache hits; `base_url`, `api_key_env`, `cache_hit_path` and `cache_miss_path` in the config win over it. An unknown preset is a config error |
| `timeouts` | `connect_s` and `read_s`, applied separately |
| `retry` | `max_attempts`, `base_delay_s`, `max_delay_s`, `budget_s` (hard wall-clock cap across all attempts) |
| `pricing` | a price table in `libs/pricing`'s format, as a path or inline: `{"<provider>/<model>": {"input", "cached_input", "output", "cache_write"?, "cache_write_1h"?, "source", "read"}}`. A model not in it is unpriced. llm-client's old shape (`per_million_tokens`, `cache_read` prices, `"<usd>"` placeholders) exits 2 naming the new keys |
| `privacy` | required for `live` and `record`: `{"policy": "<client policy file>", "approval_ref": "<decision id or who decided>"}`, or the explicit opt-out `{"policy": null, "approval_ref": "..."}`. See Privacy below |
| `budget_usd` / `--budget-usd` | refuse a call if its estimated maximum cost, added to what the `ledger` has spent and reserved, would pass this amount. Needs `ledger` |
| `ledger` | JSONL spend ledger, one line per live or record call, `cost_usd` as a decimal string. With a budget it also holds `reserve` and `release` lines |
| `fixtures_dir` / `cassettes_dir` | mock fixtures and recorded cassettes, keyed by `request_sha256` |
| `cache_dir` | optional exact-match response cache (there is no semantic cache, on purpose) |
| `pre_send` | `"file.py:function"` that receives the `Request` before it is hashed or sent, after the privacy step (so it sees the redacted request; in `live`/`record` the wire scan refuses a hook that puts back a value the detectors recognise) |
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
| `openai-compatible/` | `<base_url>/chat/completions`, for gateways, vLLM, DeepSeek and Moonshot (`preset`) | optional bearer |
| `ollama/` | `/api/chat`, `stream: false` | none (local) |

## Output

- `Response(text, tool_calls=[{id,name,input}], stop_reason, usage={input_tokens,output_tokens,cache_read?,cache_write?,cache_write_1h?}, cost_usd, latency_ms, request_sha256, provider, model, raw)`. A cache count is present only when the provider reported it, so promptcache can tell "not reported" from a real miss. `cache_write` counts every cache write and `cache_write_1h` its 1-hour part (Anthropic's `usage.cache_creation`); pricing bills the two at `cache_write` and `cache_write_1h`. Chat Completions providers report no cache writes.
- `request_sha256` is a canonical-JSON hash of provider, model, system, messages, tools, max_tokens, temperature and extra. Metadata is excluded, so the actor never changes the fixture key.
- Cassettes keep the URL, the non-secret headers, the request body and the response body. Any header or query parameter whose name matches `auth|key|token|secret|cookie|signature|credential|x-amz-` is dropped.

Exit codes: 0 ok, 1 the call failed, the budget refused it, a replay or mock missed, or the budget ledger holds a reserve it cannot read; 2 bad config, a missing required module, or a reserve id that cannot be released.

## Privacy

A mode that sends prompts to a provider (`live`, `record`) refuses to start without a `privacy` key (exit 2, naming the key). Sending unredacted is a decision someone has to make and record, so it is never the default.

- **With a policy.** `privacy.policy` is a client policy file (`libs/data-classes`), loaded through `redact`'s export, which re-exports data-classes' `load_policy`. At start the policy must give every class redact detects a rule for destination `llm`. Before each call, and before any user `pre_send`, the whole outgoing request fails closed: each part is redacted with `redact.redact_for(text, policy=..., destination="llm")` or the call is refused (exit 2).
  - Redacted: every string leaf of `system`, of every message's content blocks (`text`, `tool_use` inputs, which become `function.arguments` on Chat Completions providers, `tool_result` contents with their nested blocks, text documents, `search_result` blocks), of `tools` (descriptions, `input_schema` descriptions, `enum`, `default`, `examples`, server-tool fields such as `user_location`) and of `Request.extra` (`metadata`, `stop_sequences`, `tool_choice`, `response_format`, `prediction` ...). A number whose digits the detectors match is replaced by the redacted string; tuples are walked like lists.
  - Refused: an identifier the policy would rewrite (a tool's `name`/`type`, a `tool_use` `id`/`name`, a `tool_result` `tool_use_id`, any dict key); a block type other than `text`, `tool_use`, `tool_result`, `document`, `search_result` (so `image`, base64/URL/file documents, and `thinking`/`redacted_thinking`, which means multi-turn extended thinking with tools cannot run under a policy); a block key that type does not carry; `cache_control` with keys other than `type` and `ttl`; a text document whose `media_type` is not `text/plain`; a message that is not an object, has keys other than `role` and `content`, or a role other than `user`/`assistant`; a leaf that is not JSON (bytes, objects); and a `Request.extra` that sets `messages`, `system` or `tools`, which the adapter would send in place of the redacted fields.
  - Also checked: `model` (an identifier), `max_tokens` (an int) and `temperature` (a number), none of which may hold data the policy redacts. Numbers are checked unsigned, in the digits `json.dumps` sends.
  - **Wire scan.** In `live` and `record`, after the adapter has built the request and before anything is sent, the policy's detectors run over the part of the URL the request decides (what follows the configured `base_url` or `endpoint`, such as the azure deployment or the bedrock and vertex model segment; the configured host is not scanned, so an IP-addressed endpoint like `http://192.168.1.20:11434` works) and over every string, number and key of the body. A match, or a body value of a type the scan cannot read, refuses the call (exit 2, nothing sent). This catches an adapter that joins separately redacted pieces back into something the policy redacts (the Chat Completions and Ollama adapters join text blocks with `""`), in today's adapters and future ones. Detection is only as good as redact's detectors: a card written with dots, full-width digits, zero-width spaces or base64 is not recognised anywhere in this chain.
  - The caller's `Request` is not changed. A caller `pre_send` hook runs after redaction and receives the redacted request; whatever it returns is what the adapter builds from. In `live` and `record` the wire scan then runs on that, so a hook that puts back a value the detectors recognise (a plain card string, say) is refused, not sent. It does not catch what the detectors miss, and in `mock` and `replay` there is no wire scan, so configure a hook only if it is trusted to keep the redaction.
- **Opted out.** `{"policy": null, "approval_ref": "..."}` sends the prompt as it is.
- Either way `approval_ref` must be a non-empty string. It goes into `Request.metadata["approval_ref"]` and onto every audit event. With a policy, the event also carries the per-label `redaction_counts` and a `redaction_profile` naming the policy's version and sha256, which replaces any caller-set value.
- `mock` and `replay` send nothing and need no `privacy`.


## Notes

- **Retries** fire only on 408, 409, 429, 5xx and 529 (overloaded), and on connect or read failures. They use full-jitter exponential backoff and honor `retry-after` and `retry-after-ms`. Any other 4xx fails immediately.
- **Prices are yours to add.** `pricing.example.json` lists no hosted model, so every hosted model is *unpriced*: it reports `cost_usd: null`, and if a budget is set its calls are refused (fail closed). Its two entries are self-hosted endpoints at `"0"`. Add an entry only with prices you have checked, with the page you read them from (`source`) and the day (`read`). Partner platforms (Bedrock, Vertex) price separately.
- **Cost comes from `pricing.cost.cost`.** It is a decimal string rounded half-even to the micro-dollar (`"0.003440"`), kept as that string in the ledger; `Response.cost_usd` is a float for callers. Cache reads bill at `cached_input`. Cache writes bill at `cache_write` (and `cache_write_1h`) only; if the entry lacks the rate, the call is unpriced rather than billed at the input price. Under a budget, a request that asks for caching (`cache_control`) is refused when the entry has no `cache_write`.
- **The budget holds across threads and processes.** It is `spend.ledger.LedgerSpend` over the `ledger`. Before sending, the client reserves `spend.ledger.budget_estimate` for the request: pricing's `estimate_max`, the prompt's UTF-8 byte length at the highest prompt rate the entry has plus `max_tokens` at the output rate. The reserve is settled with the call row afterwards and released on error. Reserve and settle happen under `<ledger>.lock` (the `holder-lock` lib, the same lock llm-audit uses). A budgeted call whose cost comes back unknown keeps its reserve as its cost, and so does a reserve left by a process that died mid-call. A reserve whose amount cannot be read refuses the call. The ledger lines keep the format earlier versions wrote.
- **Recovering a stuck reserve.** `cost` prints settled spend, what the budget counts, the total of open reserves, and each open reserve's id and when it was opened. A reserve that is old is not a call in flight: a process died, or the ledger could not be written after a paid call (the client then still returns the response and writes the audit record, and prints a warning naming the reserve). Check what the call cost, then run `release <reserve-id> --ledger <ledger>`: it previews, and `--apply` appends `{"kind": "release", "id": ...}` under the ledger lock. An unknown, settled or already released id exits 2 with `cannot release:` and the reason.
- A ledger lock that cannot be taken, or a ledger line that is not JSON, exits 2 with a message.
- Mock and replay calls are not written to the ledger, because they cost nothing. A cache hit reports `cost_usd: 0`.
- If `audit` is configured and `../llm-audit` is missing, the client refuses to start. It does not quietly run without the trail.
- **Current Claude models:** `claude-opus-5-5` and `claude-sonnet-5-5` reject forced `tool_choice` (`any` or `tool`) and reject non-default sampling parameters. Leave `temperature` as `None` for them; the adapter omits it then. `../structured-output/anthropic` handles the tool-choice difference.
- On Bedrock, newer models may also be offered on the Messages-API ("Mantle") endpoint. This adapter targets `InvokeModel`, which works with any Anthropic model ID or inference-profile ID you put in `model_map`.
- The SigV4 signer is tested against the AWS published `get-vanilla` test-suite vector and the documented signing-key derivation example.
- The vendor folder is named `anthropic/`. If you also install the official `anthropic` SDK and run Python *from this folder*, `import anthropic` can resolve to this folder. The client itself never imports the SDK.
- Streaming is not implemented. Use a generous `read_s` for large `max_tokens`.

Copied files:

- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds the libs, `llm-audit` and `redact` by name.
