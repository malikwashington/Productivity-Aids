# promptcache

The stable-prefix rule and per-call prompt-cache outcomes. Package `promptcache`, no dependencies, standard library only. It does not import llmkit: a caller that wants writes checked passes `guard=fsio.assert_write_allowed`.

| Name | What it does |
|---|---|
| `outcome.classify(expected=, hit=, canonical=, observed=)` | Names a call `HIT`, `MISS_PREFIX_CHANGED` (the only defect: something volatile is in the prefix), `MISS_EVICTED` or `MISS_PARTIAL`; None when the provider reported nothing. |
| `outcome.prefix_hash`, `is_defect` | 16-hex SHA-256 prefix of the stable half; true only for a changed prefix. |
| `outcome.append(entry, path=, guard=None)`, `read`, `summarize` | The JSONL ledger. A failed write (or a guard that raises `OSError`) prints a warning and writes nothing. `summarize` gives hit rate, wasted prefill and exact `cost_usd`. |
| `prefix.join_prompt`, `split_prompt`, `PREFIX_MARKER` | Build a prompt as stable prefix, marker, per-call suffix. |
| `prefix.PrefixTracker(ledger_path=, run_label=, stop_on_prefix_change=, guard=)` | One run's state. `observe(prompt, usage, extra=)` reads llm-client's normalised `input_tokens` and `cache_read`, returns the outcome, appends one record per call, and raises `PrefixChanged` (a `RuntimeError`) on a defect when asked. Thread-safe. |

`PrefixChanged` derives from `RuntimeError`, not llmkit's `RunnerError`; nothing in the tree catches it as a `RunnerError`.

Consumers: llm-client (`Client.runner`) and llmkit (`llmkit.llm`, which re-exports the prefix rule), both through `_kit`-style resolution by name. `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`), the registry bootstrap.
