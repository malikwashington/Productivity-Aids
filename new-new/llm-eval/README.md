# LLM Eval

Regression-gated evaluation for prompts and models. Cases go in, a pass/fail gate comes out, and CI enforces it without calling a model on every pull request.

**Technology:** Python 3.9+ standard library only. Uses `../ground-rules` (found by name) for `engine_attestation`. Uses `../llm-client`, `../structured-output` and `../prompt-registry` when they are present.

## Why

Answers *"did this prompt, model or config change make anything worse, and can CI prove it?"*.

"It looked fine when I tried it" is how prompt regressions ship. This turns a folder of cases into
a gate:

- Cases run through `llm-client`: in **replay** mode on pull requests (recorded cassettes, no model traffic, no secret in the PR job) and **live** on a schedule, so model drift still gets caught.
- Deterministic scorers do most of the grading. An LLM judge covers what they cannot, under rules that keep it honest:
  - A different model must judge. The run refuses if the judge is the model under test.
  - Every criterion needs a verbatim evidence quote, and a "pass" whose quote is not in the output counts as a fail.
  - The judge samples k times and takes a majority.
  - `calibrate` measures judge-vs-human agreement before anyone trusts it.
- `gate` compares against a baseline that is **attributed** (`created_by`) and **pinned** (`results_sha256`, `cases_sha256`). After a passing gate it can mark the exact prompt shas as evaluated in `prompt-registry`.

## Usage

```bash
python llm_eval.py run  --config llm-eval.example.json --mock-responses mock-responses.example.json  # offline demo
python llm_eval.py run  --config evals/llm-eval.json --mode record     # once, with a key: records cassettes
python llm_eval.py baseline --config evals/llm-eval.json --by eval-owner
python llm_eval.py run  --config evals/llm-eval.json --mode replay     # every PR
python llm_eval.py gate --config evals/llm-eval.json                   # exit 1 on regression
python llm_eval.py gate --config evals/llm-eval.json --mark-evaluated --by eval-bot
python llm_eval.py diff --a old/results.jsonl --b out/results.jsonl
python llm_eval.py calibrate --config evals/llm-eval.json --labelled labelled.jsonl --min-agreement 0.8
```

CI templates (replay on PR, live on schedule):
- `ci/github-actions/llm-eval.yml`: SHA-pinned `actions/*`, `contents: read`, a timeout on every job, the live job in a protected environment.
- `ci/azure-devops/`, `ci/gitlab/`, `ci/jenkins/`: the same flow on those platforms.

### Inputs

| Config key | Meaning |
|---|---|
| `cases` | JSONL file. Each case has `id`, exactly one of `input` / `messages` / `prompt` (+`vars`), and optionally `expected`, `tags` and `scorers`. |
| `model_under_test` | the model being evaluated |
| `client_config` | an `llm-client` config. `--mode` overrides its mode. |
| `prompts_dir` / `prompt_lock` | the prompt-registry folder and lock, for cases that name a `prompt` |
| `judge` | `{model, k, client_config?, rubric?}`. The model must differ from `model_under_test`. |
| `gate` | `min_pass_rate` per tag (`*` means all cases), `max_new_failures` versus the baseline, `require_baseline` |

| Scorer | Spec |
|---|---|
| `exact` | `value` or `expected`; `ignore_case` |
| `contains_all` / `contains_none` | `values` (case-insensitive by default) |
| `regex` | `pattern`; `negate`, `ignore_case` |
| `json_schema` | `schema` (inline, or a path); needs `../structured-output` |
| `numeric_tolerance` | `expected`/`value`, `abs` or `rel`, optional `json_key` |
| `set_f1` | `expected` list, `min_f1` (default 1.0); the output is a JSON array or lines/commas |
| `citation_present` | `[id]` markers; `min`, `allowed`, `required` |
| `max_latency_ms` / `max_cost_usd` | `value`; an unpriced cost fails unless `allow_unpriced` |
| `judge` | `rubric: [{id, criterion, threshold}]`, `k` |

## Output

- `out/results.jsonl` has one line per case with `pass`, per-scorer `{scorer, pass, score, detail}`, `output_sha256`, `request_sha256`, latency, cost and the prompt id/sha.
- `out/EVAL.md` shows the pass rate by tag and every failure with its reasons.
- `out/run.json` is the run manifest. Its `cost` is `{candidate_usd, judge_usd, total_known_usd, unpriced_calls}`. `candidate_usd` and `judge_usd` are `null` when no call of that kind had a usable price (0.0 is a real price). `total_known_usd` is the sum of the known figures, 0.0 when neither is known, and `unpriced_calls` then says why. `unpriced_calls` counts candidate and judge calls together. For one release the top-level `cost_usd` stays, equal to `total_known_usd`; read `cost` instead. A manifest from the previous release has only `cost_usd` (candidate calls only, or `null`). When `eval_md` renders one, it shows that figure and says the breakdown is not available. `eval_md` reads every value of a manifest it renders through the same rules: a spend must pass the money rule and fit a float, and a count must be a non-negative int, not a bool. Anything else is shown as `invalid`, never as a figure. An absent field is shown as `not recorded`, and so is a manifest with no cost at all. A null `candidate_usd`, `judge_usd` or old `cost_usd` means `unpriced`. A `cost` that is not an object is shown as `invalid (cost is not an object)`. Each judge scorer row in `results.jsonl` carries `judge_cost_usd`, `judge_calls` and `judge_unpriced`. `EVAL.md` shows the three figures and the unpriced count.
- Money rule (the same as agent-loop's): a reported `cost_usd` counts only when it is a finite, non-negative number: an int (or another integral type, such as numpy's), a float, or a `decimal.Decimal`. It is converted exactly (a float through its repr) and summed as a `decimal.Decimal`, with no tolerance. A cost that is missing, negative, NaN, infinite, a bool or anything else (a string included, with or without spaces or a sign) makes the call unpriced. Such a call is counted in `unpriced_calls` and never added as 0. The cost is read from a dict, any other mapping, or an attribute of the reply object; a cost nested elsewhere (inside `usage`, say) is not found, so that call is unpriced. Exponents are bounded: a zero with any exponent is zero; a nonzero value below `1E-400`, or one that a float cannot hold and turns into 0.0 (such as `1E-330`), is unpriced (as a cost) or a config error (as a limit), so EVAL.md and run.json never disagree on it; a value beyond float range is refused as a total is. No figure is ever expanded digit by digit, so `0e-999999999999999999` is a limit of zero, not a MemoryError. Each real call is counted once, where its reply is received and before the reply is read. A judge reply that does not parse, or whose criteria, score (it must be a number from 0 to 1) or evidence (a string) have the wrong type, is an invalid sample, and its price still counts. A candidate reply whose text is not a string or whose latency is not a finite number fails its case, and its price still counts. A call that raised has no price to read, so it is unpriced. A failed candidate call is unpriced too, and it is not judged. A bad judge spec (k or max_tokens not a positive integer, a rubric item without a string id and criterion, a threshold outside 0 to 1) is a config error for the whole run before its first call. The per-case `cost_usd` in `results.jsonl` is the priced figure as a float, or null when the call was unpriced (it used to be the value as reported, so a NaN wrote a bare `NaN`), and `usage` keeps only string keys with non-negative int values. A reply that carries an error (an `Output.error`, or an `error` key or attribute) is a failed call on every path: the candidate case fails with the client's error string recorded as given (a non-string error is named by its type only), and a judge sample is invalid; either way its price counts. A judge sample is one reply, read whole: one bad criterion makes the whole sample invalid, as a reply that does not parse always did. Every output file and report (results.jsonl, run.json, baseline.json, calibrate's report) is serialised with `allow_nan=False` before any of a run's files is written, so a NaN or infinite number from any source is refused with exit 2 instead of written. `calibrate` reports its judge spend as `cost: {judge_usd, judge_calls, unpriced_calls}`, and checks every labelled row before its first judge call. The `max_cost_usd` scorer applies the same rule: a malformed cost is unpriced and fails unless `allow_unpriced` is set. Cost and limit are compared as exact Decimals, so a cost equal to its limit passes. The limit may be an int, a float or a numeric string, as before. A string is read only when `float()` reads it, so `1__0` is refused and `1_0` is 10. The limit is checked when the cases load and again each time a case is scored, including a case whose model call failed. A limit beyond float range (`1e400`, `1e999`) is a config error, as an overflowing total is. A limit that is missing, negative, NaN, infinite, a bool or anything else is a config error: the cases file is refused before any call, with exit 2. A finite cost total beyond float range has no JSON number, so the run is refused with exit 2 before anything is written, rather than recording Infinity. `EVAL.md` and the scorer detail print the exact figures (`$0.000000001`, never a rounded `$0.000000`).
- `baseline.json` holds `created_by`, `created_at`, `results_sha256`, `cases_sha256`, and the pass/fail and output hash of each case. `baseline` also saves `baseline.results.jsonl` and `baseline.cases.jsonl` beside it; `gate` recomputes both hashes from them and exits 2 (`baseline does not match its recorded hashes (...)`) on a mismatch. A baseline written before this has no snapshots and is not checked.

Exit codes: 0 ok or gate passed; 1 the gate failed, or calibration fell below `--min-agreement`; 2 bad config, including a judge that is the model under test.

## Notes

- A failed model call is a failed case with the error recorded. The run does not abort, so a flaky endpoint shows up as failures and never as a silently shorter run. A baseline case missing from the run also fails the gate.
- Judge samples differ only by a `(sample i of k)` line. That is what makes each one a distinct request for replay cassettes. In replay, all k samples are replayed exactly.
- `--mark-evaluated` passes the prompt sha recorded **at run time** as `--sha` to the registry. If someone edits the prompt between the run and the gate, marking is refused (exit 1). The registry also checks the run itself: it is given the folder holding the gated `results.jsonl` (so `run.json` must sit beside it; with `--mark-evaluated`, a `--results` file not named `results.jsonl` or without `run.json` beside it is refused, exit 2, before the gate runs), and refuses unless the results hash matches `run.json` and every case for that prompt passed.
- `--mock-responses` is a scripted client for demos and tests that needs no `llm-client`. Judge answers are keyed `judge:<case id>`. The example includes one sample with a fabricated quote, to show it being rejected.
- The GitHub Actions SHAs are written from known release tags. Verify each one against its tag before adopting, as for any pin.

## engine_attestation

`engine_attestation.py` (exported as `engine_attestation`; moved here from `libs/evidence` in folds Task 32) proves a run was served by the engine that was asked for, from the runner's own event stream and never from the model's reply.

- `audit_engine(event_lines, want_plugins=(), want_command=None, want_model=None)` returns `(exit_code, problems)`: 0 proven, 1 a finding, 2 no usable metadata. The first `init` record and the last `result` record win; an undecodable line is skipped; lines are read once and never held.
- A stream with an `init` record and no `result` record is the finding `no-result` (b1 D16). The served engine matches the wanted one exactly, or followed by one of `- @ : . _ [`, so `engine-a` does not match `engine-ab` (R92). An `init` record whose `plugins` is not a list is a finding, malformed record (R93).
- `verdict(code, problems)` maps the result through `VERDICT_OF`: proven is PASS, no metadata is INCONCLUSIVE, a finding is FAIL unless the only finding is the missing result record, which is INCONCLUSIVE. `served_engine(event_lines)` returns the billed or reported engine, or None.
- No kit runner emits `init`/`result` stream records yet, so nothing calls it; it is opt-in and `llm_eval.py` does not run it (Open question 13).
