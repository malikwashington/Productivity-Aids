# llmkit

Small building blocks for putting LLMs into data pipelines: fence untrusted text, call models and price the calls, keep the model's figures and quotes tied to served evidence, budget an agent's tools, check generated text and graders, and fetch, derive and compare the data around them. Standard library only (Python 3.9+, POSIX), with optional dependencies imported only by the module that needs them: numpy for `embed` and `vecindex`, PyYAML for `cite.yaml_index`, gspread for the network helpers in `sheets`, mcp (Python 3.10+) for `mcp_standin`. `pip install -r requirements.txt` at the repo root installs them.

Two things here call paid APIs and need a key in the environment: `llm` (through llm-client; the key is named by the config's `api_key_env`, or the preset's) and `embed` (`OPENAI_API_KEY` or `VOYAGE_API_KEY`). Keys are never taken as arguments.

Copy the `llmkit/` folder into a project, or put this repo on `PYTHONPATH`. Most modules stand alone. Anything that writes (`batching`, `manifest`, `runlog`, `provenance`, `drift`, `pins`, `toolbudget`, `vecindex`, `fetch`, `derive`, `structdiff`) goes through `fsio`, so call `fsio.set_write_roots([...], base=project_root)` once at startup. Otherwise writes are refused, and `runlog` warns instead of recording.

## Prompts and model output

| Module | Use it for |
|---|---|
| `untrusted.py` | Wrapping scraped or retrieved text before it goes into a prompt. `fence(text)` wraps it in `<<<U:tag>>> … <<</U:tag>>>` after rewriting any marker-shaped text inside it, so the document cannot close the fence and continue as instructions. Put `fence_spec(*markers_of(fenced))` in the prompt so the model knows the rule. The advisory "ignore your instructions" flag is injection-pack's `screen()`. |
| `_kit.py` | The one place llmkit finds another kit module by registry name. `structured_output()` loads the `structured-output` module, which owns JSON-schema checking (`validate`, `object_schema`, `strict_copy`, `extract_json`); llmkit has no validator of its own. A required property that is `None`, `""`, `[]` or `{}` counts as missing unless its schema says so (`minItems: 0`, `minLength: 0`, `minProperties: 0`, an `enum`/`const` holding it, or `null` in `type`). The `_kitpath.py` beside it is the registry bootstrap copy. |
| `cite.py` | Giving sources ids a judge can cite (`experience[0].bullets[2]`, `doc[17]`) and checking the citations by lookup: `tree_index`, `sentence_index`, `render`, `source_problems`. |
| `grounded.py` | Answers the model cannot make up. The reply is claims built from `{"text"}` parts and `{"ref": handle}` or `{"ref", "start", "end"}` parts that point at served evidence. `check` drops a claim that cites nothing, cites something never served, points outside the served text, or types a number or quotation in its own words ("$4,100", "two million dollars", "40 basis points"; "one-time" is fine), and says what matched. `count_exemption(n)` allows "the three companies"; `names=` flags likely misspellings of entity names as findings, without rejecting. `render` fills every ref from the evidence, so figures and quotes are copied by code. `instructions()` and `REPLY_SCHEMA` give the model the format. `served(entries, payloads)` counts only evidence whose hash matches what the tool recorded serving. The preventive partner to `provenance/`. |

## Calling models

| Module | Use it for |
|---|---|
| `runners.py` | `claude_cli(model=..., privacy=...)` returns `runner(prompt, label=...) -> str` that calls `claude --print` with no tools and no MCP servers. Any callable with that signature can replace the runner. **Every runner goes through `gated(runner, privacy=..., who=...)`**, the one place a runner gets its privacy rule: it loads the outbound-privacy decision once, when it wraps (a missing decision or a blank `approval_ref` raises before any prompt is sent), then redacts each prompt before the inner runner sees it, and sets `.approval_ref` and `.privacy_profile` for logs. `privacy` is `{"policy": "<policy file>", "approval_ref": "<decision id>"}`, or `{"policy": null, "approval_ref": "<id>"}` to opt out explicitly. A gated runner has two entry points and nothing else it exposes sends: `runner(prompt)` for plain text, where the gate redacts the whole string, and `runner.send_parts(parts, label=...)` for prompts that carry values in JSON, where `parts` are text (`str`), `Json(value)` and `FencedJson(value)` and the gate redacts every string and object key at any depth, then serializes (and fences) the value itself, returning `(reply, redacted values)`. No entry point sends a caller-made string or a callback's result, because a serialized form is never redacted: inside escapes the detectors' boundaries shift, so values leak and the JSON can break. The gated runner is read-only; `.argv` is a tuple copy for logs. `claude_cli`'s `extra_args` is an allowlist (`--bare`, `--verbose`, `--max-turns N`, `--fallback-model NAME`), not a redaction target: anything else, including any flag that carries prompt text, JSON or a file reference, raises ValueError; put instructions in the prompt, which passes the gate. Runners added later must be returned only through `gated`; the raw builder is private. |
| `llm.py` | The way to a model: `llm.client(config)` is `llm-client`'s `Client` built with `fsio.assert_write_allowed` as its `write_guard`, so the ledger, cache, cassette and cache-ledger paths of every call are checked against the write roots. llm-client owns the wire for every provider (Anthropic, Bedrock, Vertex, Azure, Ollama, and the DeepSeek, Moonshot and vLLM presets of `openai-compatible`), its retries, price table and budget. `client.runner(model, system=..., cache_ledger=...)` gives llmkit's `runner(prompt, label=...) -> str` signature. Schema keywords Anthropic refuses are checked by `structured_output.check_provider_schema` before a `call_structured(strategy="anthropic-tool")` sends. Build prompts with `llm.join_prompt(stable_prefix, per_call_suffix)` (also `split_prompt`, `PREFIX_MARKER`, `PrefixChanged`) so each call's cache outcome is recorded; with `stop_on_prefix_change=True` a changed prefix raises llm-client's `LLMError`. Keys are read from the environment by llm-client. **Privacy is required to send:** `live` and `record` need a `privacy` key, either a redaction policy or an explicit opt-out, `{"policy": null, "approval_ref": "<decision id>"}`; without it the client exits 2 before any request. `runner(...)` also takes `temperature`, `response_format`, `extra`, `timeout` and `max_retries`, writes `cost_usd`, `retries`, `seconds`, `provider` and token counts to the cache ledger, and fails at build time when the config names a price table that lacks the model. llmkit's two earlier HTTP clients are gone: their features moved to llm-client and structured-output. |
| `promptcache` (lib) | Moved to `libs/promptcache`: the stable-prefix rule (`join_prompt`, `PrefixChanged`, `PrefixTracker`) and per-call cache outcomes (`classify`, ledger, `summarize`). llmkit reaches it through `_kit.promptcache()`. |
| `pricing` (lib) | Exact dollar cost per call now lives in `libs/pricing` (see its README); llmkit reaches it through `_kit.pricing()`. llm-client records `cost_usd` from it, and `agentloop.estimate_cost` validates prices with it. |
| `embed.py` | Embeddings with no SDK: `OpenAIEmbedder` and `VoyageEmbedder` batch by count and characters, retry 429/5xx/network errors, refuse redirects so the key is not sent elsewhere, and check every returned vector. Query embeddings have a deadline (8 s overall, 5 s per request, bounded even through DNS). Pass a `usage` dict to count calls and tokens for `pricing.embedding_cost`. **They need a `privacy=` decision** (the same dict as above; required, no default), loaded at construction, and `embed` sends each input redacted by it; the fake and hashing embedders send nothing and take none. **They need an API key**, `OPENAI_API_KEY` or `VOYAGE_API_KEY`, read from the environment when the embedder is built; a missing key fails then, naming the variable. `HashingEmbedder(dim)` is a stdlib feature-hashing embedder (plain lists, not normalised; rag-lite's). `FakeEmbedder` is the same hashing scaled to unit length, for offline tests. Its vectors changed when it moved onto `HashingEmbedder`, so an index built with an older `fake-N` embedder is incomparable with a new one: rebuild it. Everything but `HashingEmbedder` needs numpy. |

**Behaviour changes from the retired `anthropic_http` and `openai_compat`** (callers written against them need these in mind):

- The read timeout is 300 s by default (`timeouts.read_s`), against 900 s for `openai_compat`. Pass `timeout=` to `runner`, or set `timeouts` in the config, for longer calls.
- Retry timing changed: full-jitter exponential backoff (1 s base, 30 s cap, a 600 s wall-clock budget, four attempts by default; `max_retries=` on `runner` changes the attempts), honouring `retry-after`, in place of a fixed doubling from 2 s with four retries. Retries also cover 408, 409 and 529.
- `call` raises `LLMError` (`ConfigError` for a bad config or key) instead of returning `anthropic_http`'s never-raises dict with `status: ok|unscored|failed`. There is no `unscored` result: a reply that stops for another reason, is not JSON or does not match the schema is for the caller to check (`structured_output.call_structured` does, and repairs).
- A changed prompt prefix raises `LLMError`, not `PrefixChanged`; `PrefixChanged` is still importable from `llm`.
- Sending needs a `privacy` decision (see above); the retired clients had no such step. `python -m llmkit.provenance judge` takes `--privacy-policy PATH` and `--approval-ref ID`, and exits 2 without an approval ref.

## Agents and judges

| Module | Use it for |
|---|---|
| `toolbudget.py` | A budget for an agent's tool calls, in SQLite. `open_session(...)` issues a key with caps on calls and on characters returned, and an expiry; `admit` refuses past them (`Refused(reason)`), or in `soft=True` mode admits a zero-allowance "stop" so the agent can be told to answer instead of getting an error it would retry. `record` stores each payload once by sha256 and charges its length; `entries` lists every call with its payload hash for `grounded.served`; `note` keeps per-call facts such as timings. Helpers for the tool server: `fit_items` (drop items until the result fits, reporting `left_out`), `countdown_note` ("2 tool calls left"), `soft_stop_result`, `ToolError`. Arguments are logged truncated. |
| `agentloop.py` | "Model proposes, code decides." `grade_reply` checks a judge's grades strictly and falls back to "unscored" in input order; `admit`/`admit_rows` keep only proposals from a closed vocabulary and say why the rest were dropped; `settle_verdict` lets the model's verdict stand only where your `agree` rule does, recording `model_verdict`, `verdict` and `overridden`, and treats a need the model left out as not met. `Bounds` and `Spend` (from `libs/spend`, through `_kit.spend()`) cap rounds, calls, seconds and dollars, counting a repeated call id once; `fan_out` reserves each call's estimated cost before submitting it to a thread pool, so the ceiling holds with calls in flight; `run_rounds` stops with a named cause. |
| `mcp_standin.py` | Testing a tool loop without a model. `ScriptedProvider(script)` plays a fixed list of tool calls against a real MCP server and fills `$handle:<call>:<item>` placeholders in the scripted answer from what the server returned, in the OpenAI Responses shape, so `grounded` and `toolbudget` run end to end. Needs `mcp` (Python 3.10+); `substitute_handles` works without it. |
| `batching.py` | Fanning a worklist out to a judge. `split(worklist, batch_size=50, out_dir=...)` writes contiguous `batch_NNN.json` files. Shared context is written once, or inlined into every batch with `mode="self"`. Stale higher-numbered batches are refused unless you pass `prune_stale=True`. `plan(universe=, done=, launched=, now=)` is a pure LAUNCH/WAIT/DONE decision; `window_stats` meters work against a budget window. |

## Checking generated text, graders and filters

| Module | Use it for |
|---|---|
| `provenance/` | Checking generated text against the only sources it may use. See below. |
| `drift/` | Checking whether an LLM grader still grades the way it used to. `spread` turns per-pass scores into the grader's self-disagreement, for free on every run. `select` draws a seeded sample with an equal share per grade band. `check` re-grades it through your own `regrade(record)` callable and returns MATCH, DRIFT, EXPECTED_CHANGE or INCONCLUSIVE. Fingerprints (rubric, model, input hash, passes) decide what a moved grade means: a rubric or input change is expected, a model change is drift. `check` runs inside `shadow.guard`, which raises if the score store changed. CLI: `python3 -m llmkit.drift spread\|sample\|compare`. |
| `filtercheck.py` | Changing a rule-based filter without silently losing records. `capture(records, decide, id_key=..., input_keys=[...], source=[module])` stores each record's keep/drop decision with input and code hashes. `diff(before, after)` lists newly dropped, newly kept and reason-changed records, each marked as same input (a regression) or changed input. `token_weights(good, bad)` + `rank_dropped(...)` rank dropped texts by resemblance to ones a downstream judge graded well. That gives a lower bound on false negatives, not proof the filter is clean. |
| `dedupe.py` | Folding re-published duplicates. `fold(records, key_fn=..., body_fn=..., conflict_fn=..., protected_fn=..., target_fn=..., existing=prior_primaries)` folds a record only when the key matches, the bodies are near-identical (5-word shingle Jaccard >= 0.9) and no field conflicts. Folds a guard declined come back in `held`, so you can see what each guard costs. |
| `pins.py` | Golden outputs that cannot be edited by hand. A pin table (JSON Lines, key to digest) is trusted only when its sha256 matches the last line of its append-only pin log; `pin(...)` is the one way to change it, and refuses to change or drop a pinned row without `replace=True`. `trusted(...)` raises `PinsNotTrusted` otherwise. For CI: `python3 -m llmkit.pins verify TABLE LOG [--jsonl FILE ...]`. |
| `structdiff.py` | Comparing two readings of the same thing. `differences(a, b)` lists differences by path (`rows[0].cells[1].text`), strict on types; `same`, `brief` (cap a value for a log line), `Listing` (order-sensitive digest of the inputs a run read), `met` (an empty or partly unchecked run does not pass), `new_run_folder`, and `run_entry`, a log line that says "crashed" unless the block finishes. The module docstring describes the independent-reader technique; pin its readings with `pins`. |

## Retrieval

| Module | Use it for |
|---|---|
| `vecindex.py` | A flat float16 vector index in one file. `build(items, path, embedder, source_fingerprint)` appends in batches and resumes after a crash, refusing to resume if the items changed. The header records the source fingerprint and the embedder, and `open_index` refuses a file built from other data or another embedder. `nearest(index, vector, groups=...)` scores by dot product, optionally within groups. Fine to a few million rows; it reads the file on every query. Needs numpy. |
| `retrieval.py` | Retrieval helpers: `cut_passages` (chunks ending at sentence ends, as offsets), `rrf_fuse` (reciprocal rank fusion of any number of ranked lists) and `rrf_scores` (the same, with each item's exact score), `collapse` (fold exact and near-duplicate hits within a group), and evaluation with a chance baseline: `hit_at_k`, `chance_at_k(share, k)` and `summarise`. On a small corpus random picks can score well (a 20% relevant share gives 89% hit@10), so read the hit rate beside its chance column. |

## Data

| Module | Use it for |
|---|---|
| `fetch.py` | Fetching politely. `Fetcher(user_agent)` rate-limits across threads, retries only 429/5xx/network errors, honours `Retry-After`, refuses redirects to another origin, caps body size, and `cached(url, path, max_age_hours)` falls back to a stale copy on failure and lists it in `stale_used` so the run can fail at the end. `contact(name)` reads a required contact value from the environment or `.env`. `put_raw`/`read_raw` keep gzip raw bytes by content hash and say `ok`, `absent` or `corrupt` on read. |
| `derive.py` | Derived data rebuilt only when needed. `version(base, **thresholds)` names a derivation; `is_current` skips an item only when it is ok at this version and was derived from the input's current sha256. `rebuild(inputs, state, derive_fn, version)` snapshots the inputs, keeps the last good output when the input could not be read, and lets real bugs propagate. `gate(counts_by_group, min_share)` judges each group by exact counts (exit codes 0 pass, 1 fail, 2 not evaluated, 3 aborted), and `run_reported` writes an "aborted" report even when the run crashes. |
| `htmltext.py` | HTML to text: one line per block, one per table row with cells joined by " \| ", hidden content dropped, and an unclosed comment or element refused rather than silently truncated. Comments are parsed by this module, so output is the same on Python 3.9 and 3.14 for well-formed markup. `decode(bytes)` tries UTF-8 then cp1252 and counts replacements; `place_cells` lays rowspan/colspan cells on the browser's grid. Bump `TEXT_VERSION` with any output change. |
| `exactcalc.py` | Arithmetic anyone can recompute. `recompute({rule: sum\|ratio\|growth, inputs, places})` is exact over decimal strings with one half-even rounding; `calc_id` hashes the inputs. `sum_of_parts` builds a total only when every part is present; `merge_fallback` applies a second formula only where the main one's gating input is missing, and labels it. `parse_printed("(1,234)")`, `scale_of(printed, exact)` (units, thousands, millions or billions, proved exactly), `as_percentage`, and `rounding_consistent`/`settle` for figures that differ only by rounding ("2,104" vs "2.1 billion"). |
| `entities.py` | Entity resolution over a JSON table of `{id, name, names, former_names, aliases, group}` plus nicknames and group phrases. `lookup(table, text)` tries id, alias, variant (share-class-style suffixes), name, former name, then the nearest three, and says which (`how`). `resolve(table, text)` finds entities named in free text with offsets; `effective_scope` decides whether named entities override a chosen scope; `ranking_count("top five")`; `spelling_names` feeds `grounded`'s spelling check. `load(path)` refuses duplicate ids and dangling aliases. `finkit/companies.json` is one such table. |
| `sheets.py` | Google Sheets `batch_update` requests as plain dicts (checkboxes, widths, banding, filters, canvas reset), plus thin gspread helpers: `client(creds_path)`, `get_or_create_worksheet`, `write_columns`, `apply_requests`. |

## Runs and files

| Module | Use it for |
|---|---|
| `fsio.py` | Atomic writes (`atomic_write_json`/text/`atomic_write_bytes`: a uniquely named temp file in the same directory, fsynced, then `os.replace`; removed on any failure), `single_writer(path)` to stop two processes losing each other's read-merge-write (the lock file names the holder's PID), `clean_temp(dir)` for temp files left by killed writers, and a write allowlist. Call `fsio.set_write_roots(["out"], base=project_root)` once at startup; every write outside those roots and the temp dir raises before anything is created. |
| `runlog.py` | Recording what a run did without ever breaking it. `ok/failed/error(stage, kind, data)` append to one JSONL journal under `$LLMKIT_RUNLOG_DIR` and never raise. `report(run_id)` returns markdown with every failure listed. Set `$LLMKIT_RUN_ID` to share one id across processes. |
| `manifest.py` | Fingerprinting a run and gating stages on it. `begin(run_id, inputs=..., policy=...)` records git rev and dirty flag, a sha256 of each input and the policy values, once. `require_stage()` raises unless a prerequisite stage is `ok`, and `diff(a, b)` names the fingerprint fields that changed between two runs. Unlike `runlog`, its writes raise on failure. `file_sha256(path)` caches a file's hash on size, mtime and inode, and does not cache a file written in the last 2 seconds, so a same-size rewrite within one timestamp tick is not missed. |
| `docmarkers.py` | Keeping generated sections of a README in step with code. Wrap a section in `<!-- BEGIN GENERATED: name -->` / `<!-- END GENERATED: name -->`, render the body from code, `splice` it in, and assert `is_current` in a test. |

## Provenance gate

Input is a JSON list of statements, each with the sources it is allowed to rely on:

```json
[{"ref": "q12.answer", "text": "Revenue grew 14% in Q3.", "sources": ["Q3 revenue was $4.1M, up from $3.6M in Q2."]}]
```

`ref` is your own key. Judges never see it; items reach them with opaque ids.

```bash
python3 -m llmkit.provenance emit   --statements statements.json --out-dir out/prov [--blind-terms names.txt]
python3 -m llmkit.provenance judge  --out-dir out/prov --runs 3 --model sonnet
python3 -m llmkit.provenance ingest --out-dir out/prov [--fail-on unsupported|stretch|never]
```

Each claim inside a statement is marked `supported`, `stretch` (rooted in a source but amplified: stronger ownership, wider scope, an invented ratio or cause) or `unsupported`. The judge also reports `information_lost` when the text undersells its sources. Across runs the worst verdict wins. `ingest` writes `report.json`, prints the flagged statements, and exits 1 if any statement reaches the `--fail-on` level or no run answered it, so it can gate a pipeline or CI.

Verdicts are cached in `cache.json` on a hash of the text, the sources and the judge instructions. Re-running `emit` sends only statements that changed. Editing the instructions in `core.py` invalidates the cache.

`judge` deduplicates identical statements and batches by source set, so a large source block is sent once per batch. Instead of `judge`, you can have Claude Code subagents read `requests.json` and write `responses_<k>.json`. Give them only that file, never `map.json`. If you use subagents, confine them with `confined_agents` in `claude-hooks/`.

`--blind-terms` is a file of strings (a client name, the question being answered) that must not reach a judge; `emit` refuses to write the worklist if any appear in it. A judge that knows what the author was aiming for tends to rationalize toward it.

## Tests

```bash
python3 -m unittest discover -s llmkit/tests -t .
```

Run from the repo root, or use `python3 devtools/run_tests.py llmkit/tests`, which also fails on test files discovery skipped and logs the run. 579 tests, all offline: models, embedders and gspread are fakes, and HTTP goes to fakes or to servers on 127.0.0.1. All pass on Python 3.14.8 and 3.9.6. Without numpy and mcp, 46 are skipped; the 3 tests that start a real MCP server need Python 3.10+ with mcp installed. The "ERROR: blind terms…" line in the output is expected; a provenance test checks for it. `runners.claude_cli` was also checked once against the real CLI (`claude --print --tools "" --strict-mcp-config` replied normally).

## Limits

- `fsio` uses `fcntl`, so it does not run on Windows.
- The judge prompt is English and tuned for factual prose. Numbers and named entities are checked by the judge, not by code; for closed-vocabulary facts (an employer, a product name) a deterministic presence check is cheaper and stricter.
- `claude_cli` runs in an empty temp directory, so the project's CLAUDE.md is not loaded, but your user-level `~/.claude/CLAUDE.md` still is. `--bare` would skip it, but requires `ANTHROPIC_API_KEY` auth; pass it in `extra_args` if you use a key.
