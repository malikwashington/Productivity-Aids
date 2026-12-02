# llmkit

Small building blocks for putting LLMs into data pipelines: fence untrusted text, validate what comes back, write results safely, call models, check generated text against its sources, watch a grader for drift, and audit the filters and dedupe in front of it. Standard library only (Python 3.9+, POSIX), with three optional dependencies, each imported only by the module that needs it: numpy for `embed` and `vecindex`, PyYAML for `cite.yaml_index`, gspread for the network helpers in `sheets`. `pip install -r requirements.txt` at the repo root installs all three.

Copy the `llmkit/` folder into a project, or put this repo on `PYTHONPATH`. Most modules stand alone. Anything that writes (`batching`, `manifest`, `runlog`, `promptcache`, `provenance`, `drift`, `pins`, `toolbudget`, `vecindex`) goes through `fsio`, so call `fsio.set_write_roots([...], base=project_root)` once at startup. Otherwise writes are refused, and `runlog` warns instead of recording.

| Module | Use it for |
|---|---|
| `untrusted.py` | Wrapping scraped or retrieved text before it goes into a prompt. `fence(text)` wraps it in `<<<U:tag>>> … <<</U:tag>>>` after rewriting any marker-shaped text inside it, so the document cannot close the fence and continue as instructions. Put `fence_spec(*markers_of(fenced))` in the prompt so the model knows the rule. `scan(text)` flags obvious "ignore your instructions" phrasing for a person to look at; it is advisory, not a filter. |
| `jsonschema_lite.py` | `validate(obj, schema)` returns a list of readable errors for model output against a strict schema. Covers `type` (including `["string", "null"]`), `enum`, `required`, `additionalProperties`, `minimum`/`maximum`, nested `properties`/`items`. A required field that is `""` or `None` counts as missing. |
| `fsio.py` | Atomic JSON/text writes (temp file + `os.replace`), `single_writer(path)` to stop two processes losing each other's read-merge-write, and a write allowlist. Call `fsio.set_write_roots(["out"], base=project_root)` once at startup; every write outside those roots and the temp dir raises before anything is created. |
| `cite.py` | Giving sources ids a judge can cite (`experience[0].bullets[2]`, `doc[17]`) and checking the citations by lookup: `tree_index`, `sentence_index`, `render`, `source_problems`. |
| `docmarkers.py` | Keeping generated sections of a README in step with code. Wrap a section in `<!-- BEGIN GENERATED: name -->` / `<!-- END GENERATED: name -->`, render the body from code, `splice` it in, and assert `is_current` in a test. |
| `runners.py` | `claude_cli(model=...)` returns `runner(prompt, label=...) -> str` that calls `claude --print` with no tools and no MCP servers. `extract_json(reply, "responses")` cuts the JSON object out of a reply that also has prose or code fences. Any callable with that signature can replace the runner. |
| `openai_compat.py` | Calling DeepSeek, Moonshot/Kimi, vLLM or any OpenAI-compatible endpoint with no SDK. `make_runner("deepseek", model, ledger_path=...)` returns a runner with the same signature as `claude_cli` and reads the key from the environment only. Build prompts with `join_prompt(stable_prefix, per_call_suffix)` so each call's prompt-cache outcome is recorded. The first prompt's prefix is treated as canonical, and a different one raises `PrefixChanged`, so use one runner per stable prefix, or pass `stop_on_prefix_change=False`. Pass `prices=pricing.load_prices(...)` to record `cost_usd` on every call; an unpriced model fails when the runner is built. |
| `promptcache.py` | Telling a prompt-cache defect from provider behaviour. `classify` names each call `HIT`, `MISS_PREFIX_CHANGED` (your bug: something volatile is in the prefix), `MISS_EVICTED` or `MISS_PARTIAL` (the provider's doing). `append`/`read`/`summarize` keep a JSONL ledger with hit rate and wasted prefill tokens, plus total `cost_usd` when the runner recorded costs. |
| `pricing.py` | Exact dollar cost per call. `load_prices(path)` reads and checks a table of USD per million tokens (`input`, `cached_input`, `output`, as decimal strings) with the `source` URL and the date each price was `read`. `cost(usage, price)` returns USD as a string, rounded half-even to the micro-dollar; cached input is billed at its own rate. `prices.example.json` shows the shape with placeholder models. Copy real prices from the provider's page and record the date. |
| `batching.py` | Fanning a worklist out to a judge. `split(worklist, batch_size=50, out_dir=...)` writes contiguous `batch_NNN.json` files. Shared context is written once, or inlined into every batch with `mode="self"`. Stale higher-numbered batches are refused unless you pass `prune_stale=True`. `plan(universe=, done=, launched=, now=)` is a pure LAUNCH/WAIT/DONE decision; `window_stats` meters work against a budget window. |
| `provenance/` | Checking generated text against the only sources it may use. See below. |
| `drift/` | Checking whether an LLM grader still grades the way it used to. `spread` turns per-pass scores into the grader's self-disagreement, for free on every run. `select` draws a seeded sample with an equal share per grade band. `check` re-grades it through your own `regrade(record)` callable and returns MATCH, DRIFT, EXPECTED_CHANGE or INCONCLUSIVE. Fingerprints (rubric, model, input hash, passes) decide what a moved grade means: a rubric or input change is expected, a model change is drift. `check` runs inside `shadow.guard`, which raises if the score store changed. CLI: `python3 -m llmkit.drift spread\|sample\|compare`. |
| `filtercheck.py` | Changing a rule-based filter without silently losing records. `capture(records, decide, id_key=..., input_keys=[...], source=[module])` stores each record's keep/drop decision with input and code hashes. `diff(before, after)` lists newly dropped, newly kept and reason-changed records, each marked as same input (a regression) or changed input. `token_weights(good, bad)` + `rank_dropped(...)` rank dropped texts by resemblance to ones a downstream judge graded well. That gives a lower bound on false negatives, not proof the filter is clean. |
| `dedupe.py` | Folding re-published duplicates. `fold(records, key_fn=..., body_fn=..., conflict_fn=..., protected_fn=..., target_fn=..., existing=prior_primaries)` folds a record only when the key matches, the bodies are near-identical (5-word shingle Jaccard >= 0.9) and no field conflicts. Folds a guard declined come back in `held`, so you can see what each guard costs. |
| `runlog.py` | Recording what a run did without ever breaking it. `ok/failed/error(stage, kind, data)` append to one JSONL journal under `$LLMKIT_RUNLOG_DIR` and never raise. `report(run_id)` returns markdown with every failure listed. Set `$LLMKIT_RUN_ID` to share one id across processes. |
| `manifest.py` | Fingerprinting a run and gating stages on it. `begin(run_id, inputs=..., policy=...)` records git rev and dirty flag, a sha256 of each input and the policy values, once. `require_stage()` raises unless a prerequisite stage is `ok`, and `diff(a, b)` names the fingerprint fields that changed between two runs. Unlike `runlog`, its writes raise on failure. `file_sha256(path)` caches a file's hash on size, mtime and inode, and does not cache a file written in the last 2 seconds, so a same-size rewrite within one timestamp tick is not missed. |
| `grounded.py` | Answers the model cannot make up. The reply is claims built from `{"text"}` parts and `{"ref": handle}` or `{"ref", "start", "end"}` parts that point at served evidence. `check` drops a claim that cites nothing, cites something never served, points outside the served text, or types a number or quotation in its own words; `render` fills every ref from the evidence, so figures and quotes are copied by code. `INSTRUCTIONS` and `REPLY_SCHEMA` give the model the format. `served(entries, payloads)` counts only evidence whose hash matches what the tool recorded serving. The preventive partner to `provenance/`. |
| `toolbudget.py` | A budget for an agent's tool calls, in SQLite. `open_session(...)` issues a key with caps on calls and on characters returned, and an expiry; `admit` refuses past them (`Refused(reason)`), `record` stores each payload once by sha256 and charges its length, `entries` lists every call with its payload hash for `grounded.served`. Arguments are logged truncated. |
| `embed.py` | Embeddings with no SDK: `OpenAIEmbedder` and `VoyageEmbedder` batch by count and characters, retry 429/5xx/network errors, refuse redirects so the key is not sent elsewhere, and check every returned vector. **They need an API key**, `OPENAI_API_KEY` or `VOYAGE_API_KEY`, read from the environment when the embedder is built; a missing key fails then, naming the variable. `FakeEmbedder` is a deterministic hashing embedder for offline tests. Needs numpy. |
| `vecindex.py` | A flat float16 vector index in one file. `build(items, path, embedder, source_fingerprint)` appends in batches and resumes after a crash, refusing to resume if the items changed. The header records the source fingerprint and the embedder, and `open_index` refuses a file built from other data or another embedder. `nearest(index, vector, groups=...)` scores by dot product, optionally within groups. Fine to a few million rows; it reads the file on every query. Needs numpy. |
| `retrieval.py` | Retrieval helpers: `cut_passages` (chunks ending at sentence ends, as offsets), `rrf_fuse` (reciprocal rank fusion of any number of ranked lists), `collapse` (fold exact and near-duplicate hits within a group), and evaluation with a chance baseline: `hit_at_k`, `chance_at_k(share, k)` and `summarise`. On a small corpus random picks can score well (a 20% relevant share gives 89% hit@10), so read the hit rate beside its chance column. |
| `pins.py` | Golden outputs that cannot be edited by hand. A pin table (JSON Lines, key to digest) is trusted only when its sha256 matches the last line of its append-only pin log; `pin(...)` is the one way to change it, and refuses to change or drop a pinned row without `replace=True`. `trusted(...)` raises `PinsNotTrusted` otherwise. For CI: `python3 -m llmkit.pins verify TABLE LOG [--jsonl FILE ...]`. |
| `sheets.py` | Google Sheets `batch_update` requests as plain dicts (checkboxes, widths, banding, filters, canvas reset), plus thin gspread helpers: `client(creds_path)`, `get_or_create_worksheet`, `write_columns`, `apply_requests`. |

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

Run from the repo root, or use `python3 devtools/run_tests.py llmkit/tests`, which also fails on test files discovery skipped and logs the run. 288 tests, all offline: models, HTTP, embedders and gspread are fakes. All pass on Python 3.14.8 and 3.9.6, with numpy installed; without it the 31 numpy tests are skipped. The "ERROR: blind terms…" line in the output is expected; a provenance test checks for it. `runners.claude_cli` was also checked once against the real CLI (`claude --print --tools "" --strict-mcp-config` replied normally).

## Limits

- `fsio` uses `fcntl`, so it does not run on Windows.
- The judge prompt is English and tuned for factual prose. Numbers and named entities are checked by the judge, not by code; for closed-vocabulary facts (an employer, a product name) a deterministic presence check is cheaper and stricter.
- `claude_cli` runs in an empty temp directory, so the project's CLAUDE.md is not loaded, but your user-level `~/.claude/CLAUDE.md` still is. `--bare` would skip it, but requires `ANTHROPIC_API_KEY` auth; pass it in `extra_args` if you use a key.
