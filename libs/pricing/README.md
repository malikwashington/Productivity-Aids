# pricing

Exact dollar cost of model calls, from token counts and a dated price table. Package `pricing`, no dependencies, standard library only.

| Name | What it does |
|---|---|
| `cost.load_prices(path)` | Reads and checks a table of USD per million tokens (`input`, `cached_input`, `output`, optional `cache_write`, `cache_write_1h`, as decimal strings) with the `source` URL and the date each price was `read`. |
| `cost.cost(usage, price)` | USD for one call as a string, rounded half-even to the micro-dollar. None rather than a guess when a call wrote to the cache and the entry has no write rate. |
| `cost.estimate_max(price, prompt_bytes=, max_tokens=, cache=)` | An upper bound before the call, rounded up to the micro-dollar. |
| `cost.embedding_cost`, `sum_costs`, `rollup`, `token_counts`, `validate_price`, `validate_table`, `price_for` | As their docstrings say. |

Usage shapes `cost` reads: llm-client's normalised `{input_tokens, output_tokens, cache_read, cache_write, cache_write_1h}` (`input_tokens` excludes cache reads; `cache_write_1h`, when reported, is the 1-hour part of `cache_write` and bills at `cache_write_1h`; recognised by its cache keys, before the others), Anthropic Messages, OpenAI Responses, and llmkit's `prompt`/`completion`/`cache_hit`/`cache_miss`.

`prices.example.json` shows the table shape with placeholder models; it holds no real prices. Copy real prices from the provider's page and record the date.

`cost._micro_dollars` owns the formatting of a call's cost (micro-dollar rounding, exact decimal arithmetic). Spend-side money helpers belong to `spend`, not here.

Consumers: llm-client (the price table and each call's cost) and llmkit (`agentloop`, through `llmkit/_kit.py`). `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`), the registry bootstrap.
