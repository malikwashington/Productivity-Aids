# llmkit

Small building blocks for putting LLMs into data pipelines: fence untrusted text, validate what comes back, write results safely, call models, check generated text against its sources, watch a grader for drift, and audit the filters and dedupe in front of it. Standard library only (Python 3.9+, POSIX). The exceptions are `cite.yaml_index` (PyYAML) and the network helpers in `sheets.py` (gspread); both import lazily.

Copy the `llmkit/` folder into a project, or put this repo on `PYTHONPATH`. Most modules stand alone. Anything that writes (`batching`, `manifest`, `runlog`, `promptcache`, `provenance`, `drift`) goes through `fsio`, so call `fsio.set_write_roots([...], base=project_root)` once at startup. Otherwise writes are refused, and `runlog` warns instead of recording.

| Module | Use it for |
|---|---|
| `untrusted.py` | Wrapping scraped or retrieved text before it goes into a prompt. `fence(text)` wraps it in `<<<U:tag>>> … <<</U:tag>>>` after rewriting any marker-shaped text inside it, so the document cannot close the fence and continue as instructions. Put `fence_spec(*markers_of(fenced))` in the prompt so the model knows the rule. `scan(text)` flags obvious "ignore your instructions" phrasing for a person to look at; it is advisory, not a filter. |
| `jsonschema_lite.py` | `validate(obj, schema)` returns a list of readable errors for model output against a strict schema. Covers `type` (including `["string", "null"]`), `enum`, `required`, `additionalProperties`, `minimum`/`maximum`, nested `properties`/`items`. A required field that is `""` or `None` counts as missing. |
| `fsio.py` | Atomic JSON/text writes (temp file + `os.replace`), `single_writer(path)` to stop two processes losing each other's read-merge-write, and a write allowlist. Call `fsio.set_write_roots(["out"], base=project_root)` once at startup; every write outside those roots and the temp dir raises before anything is created. |
| `cite.py` | Giving sources ids a judge can cite (`experience[0].bullets[2]`, `doc[17]`) and checking the citations by lookup: `tree_index`, `sentence_index`, `render`, `source_problems`. |
| `docmarkers.py` | Keeping generated sections of a README in step with code. Wrap a section in `<!-- BEGIN GENERATED: name -->` / `<!-- END GENERATED: name -->`, render the body from code, `splice` it in, and assert `is_current` in a test. |
| `runners.py` | `claude_cli(model=...)` returns `runner(prompt, label=...) -> str` that calls `claude --print` with no tools and no MCP servers. `extract_json(reply, "responses")` cuts the JSON object out of a reply that also has prose or code fences. Any callable with that signature can replace the runner. |
| `openai_compat.py` | Calling DeepSeek, Moonshot/Kimi, vLLM or any OpenAI-compatible endpoint with no SDK. `make_runner("deepseek", model, ledger_path=...)` returns a runner with the same signature as `claude_cli` and reads the key from the environment only. Build prompts with `join_prompt(stable_prefix, per_call_suffix)` so each call's prompt-cache outcome is recorded. The first prompt's prefix is treated as canonical, and a different one raises `PrefixChanged`, so use one runner per stable prefix, or pass `stop_on_prefix_change=False`. |
| `promptcache.py` | Telling a prompt-cache defect from provider behaviour. `classify` names each call `HIT`, `MISS_PREFIX_CHANGED` (your bug: something volatile is in the prefix), `MISS_EVICTED` or `MISS_PARTIAL` (the provider's doing). `append`/`read`/`summarize` keep a JSONL ledger with hit rate and wasted prefill tokens. |
| `batching.py` | Fanning a worklist out to a judge. `split(worklist, batch_size=50, out_dir=...)` writes contiguous `batch_NNN.json` files. Shared context is written once, or inlined into every batch with `mode="self"`. Stale higher-numbered batches are refused unless you pass `prune_stale=True`. `plan(universe=, done=, launched=, now=)` is a pure LAUNCH/WAIT/DONE decision; `window_stats` meters work against a budget window. |
| `provenance/` | Checking generated text against the only sources it may use. See below. |
| `drift/` | Checking whether an LLM grader still grades the way it used to. `spread` turns per-pass scores into the grader's self-disagreement, for free on every run. `select` draws a seeded sample with an equal share per grade band. `check` re-grades it through your own `regrade(record)` callable and returns MATCH, DRIFT, EXPECTED_CHANGE or INCONCLUSIVE. Fingerprints (rubric, model, input hash, passes) decide what a moved grade means: a rubric or input change is expected, a model change is drift. `check` runs inside `shadow.guard`, which raises if the score store changed. CLI: `python3 -m llmkit.drift spread\|sample\|compare`. |
| `filtercheck.py` | Changing a rule-based filter without silently losing records. `capture(records, decide, id_key=..., input_keys=[...], source=[module])` stores each record's keep/drop decision with input and code hashes. `diff(before, after)` lists newly dropped, newly kept and reason-changed records, each marked as same input (a regression) or changed input. `token_weights(good, bad)` + `rank_dropped(...)` rank dropped texts by resemblance to ones a downstream judge graded well. That gives a lower bound on false negatives, not proof the filter is clean. |
| `dedupe.py` | Folding re-published duplicates. `fold(records, key_fn=..., body_fn=..., conflict_fn=..., protected_fn=..., target_fn=..., existing=prior_primaries)` folds a record only when the key matches, the bodies are near-identical (5-word shingle Jaccard >= 0.9) and no field conflicts. Folds a guard declined come back in `held`, so you can see what each guard costs. |
| `runlog.py` | Recording what a run did without ever breaking it. `ok/failed/error(stage, kind, data)` append to one JSONL journal under `$LLMKIT_RUNLOG_DIR` and never raise. `report(run_id)` returns markdown with every failure listed. Set `$LLMKIT_RUN_ID` to share one id across processes. |
| `manifest.py` | Fingerprinting a run and gating stages on it. `begin(run_id, inputs=..., policy=...)` records git rev and dirty flag, a sha256 of each input and the policy values, once. `require_stage()` raises unless a prerequisite stage is `ok`, and `diff(a, b)` names the fingerprint fields that changed between two runs. Unlike `runlog`, its writes raise on failure. |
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

Run from the repo root. 163 tests, all offline: models, HTTP and gspread are fakes. All pass on Python 3.14 and 3.9.6. The "ERROR: blind terms…" line in the output is expected; a provenance test checks for it. `runners.claude_cli` was also checked once against the real CLI (`claude --print --tools "" --strict-mcp-config` replied normally).

## Limits

- `fsio` uses `fcntl`, so it does not run on Windows.
- The judge prompt is English and tuned for factual prose. Numbers and named entities are checked by the judge, not by code; for closed-vocabulary facts (an employer, a product name) a deterministic presence check is cheaper and stricter.
- `claude_cli` runs in an empty temp directory, so the project's CLAUDE.md is not loaded, but your user-level `~/.claude/CLAUDE.md` still is. `--bare` would skip it, but requires `ANTHROPIC_API_KEY` auth; pass it in `extra_args` if you use a key.
