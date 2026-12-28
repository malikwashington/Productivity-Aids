# Reliability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use verified-subagent-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every check named in "What could lead to a wrong decision" stops reporting success after examining only part of the data, losing a source, or leaving out part of the cost. Each fix is pinned by a regression test that fails at f43e2ee.

**Architecture:**
- Fixes are made in place, one module per task.
- The one new shared piece is `libs/outbound-privacy`. It holds the privacy decision that `llm-client` already enforces (`_load_privacy`), moved out so that `llmkit.embed`, `llmkit.runners` and `llm-eval` enforce the same rule. This follows the folds rule: shared code becomes its own lib, reached by name through `_kitpath.resolve`.
- Every other task touches only its own module and that module's tests.

**Tech Stack:** Python 3.9+ standard library, `unittest`, the registry tooling (`build_registry.py`, `_kitpath.resolve`, `path_lint.py`, `check_all.py`). Task 4 edits a Forge template, and the Forge demo runs it.

**Spec:** `next-steps_analysis.md` (28 Dec 2026, f43e2ee), sections:
- "Recommended sequence" phase 1;
- "What could lead to a wrong decision";
- the first bullet of "What to change in the engineering workflow" (the `ci.py` empty stage).

**Where this sits:**
- Branch `fix/reliability` off master, in a worktree.
- Phases 2–6 are separate plans; see "Later plans" at the end.

## Global Constraints

- Python floor 3.9. Every task's tests pass on python3.9 (3.9.6) and python3.14 (3.14.8).
- Standard library only. A module's existing optional imports (numpy in `llmkit.embed`, openpyxl in report export) stay optional.
- Exit codes follow `libs/ground-rules`:
  - 0 means the check ran and passed;
  - 1 means the check ran and failed;
  - 2 means invalid or inconclusive input. A bad input must never look like a pass or a plain fail.
- Each defect gets a regression test that reproduces the old behavior, so it **fails on master**, and passes after the fix. Step 2 of every task records that failure.
- "A cap should never change the decision": a display or row limit may change what is written, never the exit code or the verdict.
- Run a module suite as `(cd <module> && python3 -B -m unittest discover -s tests -v)`.
- The whole-repo gate after each task is `python3 -B check_all.py`, with zero failed steps.
- A new lib registers through `python3 -B build_registry.py --write`, never by hand-editing `registry.json`.
- Pattern library: when a task's fix is verified, dispatch a librarian through the `pattern:pattern` skill. Give it:
  - the anti-pattern;
  - module, file and commit;
  - how the defect was caught ("next-steps analysis, 2026-12-28");
  - the fixing commit.

  Rows are marked `countered` only for what the test proves. Anything a task leaves open is `in part`, naming what is left.
- Commit messages: `fix(<module>): <what>`.

## Review Focus

These are failure modes the analysis implies but no single defect description pins. Each one's test is added to the task that owns the code.

1. **A limit or cap passed explicitly as 0.** A user expects "show none" and the same verdict. Tests: Task 2 `test_zero_limit_keeps_verdict`, Task 9 `test_zero_token_budget_never_calls`.
2. **A warehouse that returns the right column names in a different order, or in different case.** Expect a refusal for a different order. Case alone is not a difference. Test: Task 1 `test_reordered_columns_refused`.
3. **A rebuild that fails halfway.** The previously published index must still answer, unchanged. Test: Task 4 `test_failed_rebuild_keeps_old_index`.
4. **A privacy opt-out with a blank approval reference, given to the newly gated callers.** Expect a refusal, as `llm-client` already refuses. Tests: Task 5 `test_blank_approval_ref_refused` and Task 6 `test_cli_runner_blank_approval_ref_refused`.
5. **A judge or candidate call with no price.** The total must not quietly read as complete. Test: Task 10 `test_unpriced_judge_counted`.

---

### Task 1: report-registry. A certified report returns only its declared columns

**Files:**
- Modify: `reports/report-registry/server/report_core.py` (`_select` at 283–284, `run_report` and `export_report` at 319–350)
- Test: `reports/report-registry/tests/test_report_registry.py`

**Interfaces:**
- Consumes: `Binding.columns: tuple[str, ...]` from `report_contract.Report.resolve`, unchanged.
- Produces: `ReportCore._check_returned(r: dict, binding: Binding, cols: list[str], types: list | None) -> None`, which raises `ReportError`. `_select` no longer emits `SELECT *`.

- [ ] **Step 1: Write the failing tests** in `test_report_registry.py`, using the existing `FakeStatements`.
  - `test_omitted_columns_select_declared_set`: a run of `RPT-001` with `columns=None`. Assert that the SQL text names the three declared columns and does not contain `SELECT *`.
  - `test_extra_returned_column_refused`: the fake warehouse returns the three declared columns plus `extra_col`. Assert that `run_report` and `export_report(fmt='csv')` both raise `ReportError`, with `extra_col` in the message, and that no export file is created.
  - `test_reordered_columns_refused`: the same names in a different order raise `ReportError`. A returned `ID` matching a declared `id` is accepted.
  - `test_declared_type_mismatch_refused`: the fake reports type `STRING` for a column declared `INT`, and `ReportError` is raised. When the fake returns no types, the run is accepted.
- [ ] **Step 2: Run them and see them fail.** Run: `(cd reports/report-registry && python3 -B -m unittest tests.test_report_registry -v)`. Expected: the four new tests FAIL, the first one because the SQL contains `SELECT *`.
- [ ] **Step 3: Make the change in `report_core.py`.**
  - `run_report` and `export_report` pass `binding.columns`, not the caller's `columns`, to `_select`, so `cols` is never empty.
  - Both call `_check_returned` right after `_execute` and before building a `Result` or opening a file.
  - `_check_returned` compares names position by position, case-insensitively.
  - It compares types only where the contract column declares a `type` and the driver returned one, using `report_contract._base_type` on both sides.
  - Message: `Report {id}: the warehouse returned {got}, the contract declares {want}; the view has changed — refusing to label this result {basis}.`
- [ ] **Step 4: Run the tests and see them pass.** Run the Step 2 command, then `(cd reports/report-registry && python3 -B -m unittest discover -s tests -v)`. Expected: everything passes.
- [ ] **Step 5: Commit** with `fix(report-registry): project declared columns and refuse a changed view`, then dispatch the librarian.

### Task 2: reference-compare. `--max-diffs` limits what is written, never the verdict

**Files:**
- Modify: `reports/reference-compare/reference_compare.py:245–314`
- Test: `reports/reference-compare/tests/test_reference_compare.py`

**Interfaces:** CLI only. Exit codes are unchanged in meaning; they are now computed over every difference.

- [ ] **Step 1: Write the failing tests.** The fixture is the one in the analysis: actual `id,name` / `1,Alpha` / `2,Beta`, reference `1,Gamma` / `2,Delta`, `--keys id`, and a classified file tagging only the key-1 value difference as `timing`.
  - `test_limit_does_not_change_verdict`: for `--max-diffs` 1, 2 and 100000, exit 1 and stdout contains `RESULT: 1 unclassified differences`.
  - `test_zero_limit_keeps_verdict`: with `--max-diffs 0`, exit 1. The output CSV has no `value` rows, and stdout does not contain `RESULT: match`.
  - `test_all_classified_beyond_limit_passes`: with both differences classified and `--max-diffs 1`, exit 0 and stderr reports 1 difference not written.
- [ ] **Step 2: Run them and see them fail.** Run: `(cd reports/reference-compare && python3 -B -m unittest discover -s tests -v)`. Expected: limit 0 exits 0 and limit 1 exits 0, so the tests FAIL.
- [ ] **Step 3: Make the change.**
  - Collect every value difference in `diffs`, with no limit check in the loop.
  - Apply classifications to all of them.
  - Compute `kinds`, `by_class` and `unclassified` over the full list.
  - Only then select what is written: every non-`value` difference, plus the first `max_diffs` `value` differences, in their existing order. Write that to CSV.
  - The `[WARN]` line keeps its wording, and adds `; the verdict counts all {n:,}`.
  - `RESULT: match` is printed only when the full list is empty.
- [ ] **Step 4: Run the tests and see them pass.** Run the Step 2 command. Expected: everything passes.
- [ ] **Step 5: Commit** with `fix(reference-compare): count and classify every difference before limiting output`, then dispatch the librarian.

### Task 3: xlkit parity. A pass needs evidence, and a missing cache is not an empty string

**Files:**
- Modify: `xlkit/parity.py` (`Report` at 56–58, `check` at 143–191, `main`)
- Test: `xlkit/tests/test_parity.py` (fixtures built with `xlkit/tests/books.py`)

**Interfaces:**
- Produces:
  - `Report.uncached: list[str]` (a new field, default empty). It lists the `Sheet!Ref` of each formula cell in `cover` whose cached value is `None`.
  - A new `Result.status` value `"uncached"`, for a linked cell with a formula and a `None` cache.
  - `Report.ok` is false when `uncached` is non-empty or any result is `"uncached"`.
  - `counts()` gains the `"uncached"` key.
  - `check()` raises `ValueError("no links: nothing to compare")` when `links` is empty, so the CLI exits 2.

- [ ] **Step 1: Write the failing tests.**
  - `test_empty_links_is_invalid`: `check(book, {}, [])` raises `ValueError`, and `main([...])` with a header-only links CSV returns 2.
  - `test_unlinked_formula_without_cache_is_uncovered`: a covered sheet has an unlinked formula cell with `value=None`. `report.ok` is False, `report.uncached == ["Sheet1!B2"]`, and `to_text()` has a line starting `uncached\tSheet1!B2`.
  - `test_formula_cached_empty_string_still_exempt`: the same cell with cached `""` stays out of `unmapped` and `uncached`, and `ok` is True.
  - `test_linked_formula_without_cache_not_a_match`: a linked formula cell with `value=None` and output `""` has status `"uncached"`.
- [ ] **Step 2: Run them and see them fail.** Run: `(cd xlkit && python3 -B -m unittest tests.test_parity -v)`. Expected: FAIL. The empty-links case currently passes.
- [ ] **Step 3: Make the change in `parity.py`.**
  - `check()` tells the two blanks apart with `value is None` (missing cache) versus `value == ""` (a formula known to return empty).
  - `_same` is unchanged.
  - `to_text()` prints `uncached` lines. Its summary line ends with `; {len(uncached)} formula cells without a cached value`.
  - `xlkit/README.md`'s parity section gains one sentence on `uncached`.
- [ ] **Step 4: Run the tests and see them pass.** Run: `(cd xlkit && python3 -B -m unittest discover -s tests -v)`. Expected: everything passes.
- [ ] **Step 5: Commit** with `fix(xlkit): parity requires a comparison and reports formulas without a cache`, then dispatch the librarian.

### Task 4: RAG. A withdrawn document leaves the index, and two roots cannot collide

**Files:**
- Modify: `new-new/rag-lite/rag_lite.py` (`build_index` at 492–535)
- Modify: `new-new/project-forge/templates/rag-app/scripts/build_index.py:33–45`
- Test: `new-new/rag-lite/tests/test_rag_lite.py`, `new-new/project-forge/templates/rag-app/tests/test_rag.py`

**Interfaces:**
- Produces: `build_index(...)` raises `ConfigError("two roots both contain {rel}: {root_a} and {root_b}")` when a relative source name repeats across `roots`. The `rel` source names stay as they are, so existing indexes keep their keys.
- `build_index.py` publishes `<out>/corpus` and `<out>/rag.sqlite` only after a complete, successful rebuild.

- [ ] **Step 1: Write the failing tests.**
  - In `test_rag_lite.py`, `test_same_relative_name_in_two_roots_refused`: two temp roots, each with `a.md`, give `ConfigError`, and the index file is unchanged.
  - In the template's `test_rag.py`, which runs inside the generated project:
    - `test_withdrawn_document_not_retrievable`: build, move `docs/source/retention.md` outside the tree, and rebuild. `out/corpus/retention.md` does not exist, the query `how long are request records retained` returns no hit whose source is `retention.md`, and the build output says `2 document(s)`.
    - `test_failed_rebuild_keeps_old_index`: build, then rebuild with `tools/redact/redact.json` replaced by invalid JSON. Exit 1, and `out/rag.sqlite` has the same sha256 as before the failed rebuild.
- [ ] **Step 2: Run them and see them fail.** Run `(cd new-new/rag-lite && python3 -B -m unittest discover -s tests -v)` and `python3 -B new-new/project-forge/demo.py rag-app`. If the demo takes no single recipe, use `--all`. Expected: FAIL. The withdrawn document is the top hit.
- [ ] **Step 3: Make the change.**
  - `rag_lite.build_index`: keep a `first_root: dict[rel, root]` while walking, and raise on a repeat before any write.
  - The template's `build_index.py`:
    - redact into a fresh `tempfile.mkdtemp(dir=out, prefix=".corpus-")`;
    - copy the existing `rag.sqlite`, if present, to `<out>/.rag.sqlite.tmp`;
    - index the fresh staging folder into the tmp copy with `--prune`;
    - on success, `os.replace` the tmp index over `rag.sqlite`, then swap the staging folder in for `corpus` (rename the old one aside, rename the new one in, then remove the old one);
    - on any failure, remove the staging folder and tmp file, and leave both published outputs untouched.
  - The script reports the count of files actually staged.
- [ ] **Step 4: Run the tests and see them pass.** Run the Step 2 commands, plus the reproduction in the analysis's "Withdrawn documents" block. Expected: everything passes, and `retention.md` is absent from the query result.
- [ ] **Step 5: Commit** with `fix(rag): rebuild into fresh staging, publish atomically, refuse colliding roots`, then dispatch the librarian.

### Task 5: `libs/outbound-privacy`, with llm-client moved onto it

**Files:**
- Create: `libs/outbound-privacy/module.json`, `libs/outbound-privacy/outbound_privacy.py`, `libs/outbound-privacy/README.md`, `libs/outbound-privacy/_kitpath.py` (copied from `libs/spend/_kitpath.py`), `libs/outbound-privacy/tests/test_outbound_privacy.py`
- Modify: `new-new/llm-client/llm_client.py:519–549` and the call sites at 625, 688–701, 825 and 991–1024; `new-new/llm-client/module.json` (`depends_on` gains `outbound-privacy`)
- Test: `new-new/llm-client/tests/test_llm_client.py`, which must pass unchanged

**Interfaces:**
- Produces, in `outbound_privacy.py`:
  - `class PrivacyConfigError(ValueError)`
  - `@dataclass(frozen=True) class Gate`, with fields `approval_ref: str`, `policy: object | None` and `_redact: object | None`, and these members:
    - `redact_text(self, text: str) -> str`, which returns `text` unchanged when `policy is None`;
    - `changes(self, text: str) -> bool`;
    - `profile(self) -> str`, which returns `"policy {version} {sha256}"` or `"opt-out ({approval_ref})"`.
  - `load(spec: dict | None, *, sends: bool, base_dir: Path, who: str) -> Gate | None`. It returns None only when `spec is None and not sends`. When `spec is None and sends`, it raises with today's wording, with `mode {mode}` replaced by `{who}`. The validation rules and messages are those of `_load_privacy` today.
- `module.json`: `{"name": "outbound-privacy", "depends_on": ["redact"], "exports": {"outbound_privacy": "outbound_privacy.py"}}`. `redact` is resolved lazily, only when a policy is set.

- [ ] **Step 1: Write the failing tests** in `test_outbound_privacy.py`.
  - `test_sending_without_spec_refused`;
  - `test_opt_out_passes_text_through`;
  - `test_blank_approval_ref_refused`, with `"  "` as the reference;
  - `test_policy_redacts_synthetic_email`, using `alice.synthetic@example.test`;
  - `test_unknown_key_refused`;
  - `test_mock_needs_nothing`, where `load(None, sends=False, ...)` is None.
- [ ] **Step 2: Run them and see them fail.** Run: `(cd libs/outbound-privacy && python3 -B -m unittest discover -s tests -v)`. Expected: an ImportError.
- [ ] **Step 3: Write the lib, then switch llm-client over.**
  - `llm_client._load_privacy` becomes a call to `outbound_privacy.load(spec, sends=self.mode in SENDING_MODES, base_dir=..., who=f"mode {self.mode}")`, loaded through `resolve("outbound-privacy")`. `PrivacyConfigError` is re-raised as `ConfigError` with the same text.
  - `self.privacy` becomes a `Gate`. Call sites use `gate.redact_text`, `gate.changes`, `gate.profile()` and `gate.approval_ref`.
  - Then run `python3 -B build_registry.py --write`.
- [ ] **Step 4: Run the tests and see them pass.** Run the Step 2 command, `(cd new-new/llm-client && python3 -B -m unittest discover -s tests -v)` with the existing tests unchanged, and `python3 -B check_all.py --only registry path-lint tests`. Expected: everything passes.
- [ ] **Step 5: Commit** with `refactor(llm-client): privacy decision moves to libs/outbound-privacy`. No librarian dispatch is needed, because this is not a defect fix.

### Task 6: llmkit. Embedders and every CLI runner pass through a privacy gate

**Files:**
- Modify: `llmkit/embed.py` (the HTTP embedder base `__init__` and `embed` at 222–250), `llmkit/runners.py` (module docstring, `__all__`, `claude_cli` at 27–57), `llmkit/provenance/cli.py:84–91`, `llmkit/module.json` (`depends_on` gains `outbound-privacy`)
- Test: `llmkit/tests/test_embed.py`, `llmkit/tests/test_runners.py` (create the second if it does not exist)

**Interfaces:**
- Consumes: `outbound_privacy.load` and `Gate` from Task 5.
- Produces:
  - `llmkit.runners.gated(runner: Runner, *, privacy: dict | None, who: str) -> Runner`.
    - It calls `outbound_privacy.load(privacy, sends=True, base_dir=Path.cwd(), who=who)` once, at wrap time, so a missing decision or a blank `approval_ref` raises before any prompt is sent.
    - The returned runner calls `runner(gate.redact_text(prompt), label=label)`. It carries `.argv` through when the inner runner has one, and sets `.approval_ref` and `.privacy_profile` (`gate.profile()`) for logs.
    - It is the one place a CLI or HTTP runner gets its privacy rule. Any runner added later (`codex_cli`, `agy_cli`, `kimi_cli`) is returned only through `gated(...)`. The module docstring states this.
  - `claude_cli(model=None, *, privacy: dict | None, ...)` builds the raw runner as today and returns `gated(raw, privacy=privacy, who="claude_cli")`. The raw builder becomes the private `_claude_cli_raw`, so no public path skips the gate.
  - The HTTP embedders' `__init__` gains a required keyword `privacy: dict | None`, loaded the same way with `who=type(self).__name__`, and `embed()` sends `gate.redact_text(text)` for every input. The local or mock embedders, which send nothing, are unchanged.
  - Adding Codex, agy or Kimi runners is out of scope (Phase 6). Their no-tools sandbox flags are unverified.

- [ ] **Step 1: Write the failing tests.**
  - `test_gated_without_privacy_refused`: `gated(fake, privacy=None, who="x")` raises.
  - `test_cli_runner_blank_approval_ref_refused`: `claude_cli(privacy={"policy": None, "approval_ref": "  "})` raises.
  - `test_gated_redacts_any_runner`: a plain fake runner `lambda prompt, *, label="": prompt` wrapped with a policy returns text without `alice.synthetic@example.test`. This proves the gate does not depend on which CLI sits behind it.
  - `test_claude_cli_redacts_prompt`: the fake `run` captures `input`, and the synthetic email is absent.
  - `test_claude_cli_without_privacy_refused`.
  - `test_http_embedder_without_privacy_refused`.
  - `test_embed_sends_redacted_text`: the fake `transport` captures the body. With a policy, the synthetic email is absent from the captured JSON.
- [ ] **Step 2: Run them and see them fail.** Run: `(cd llmkit && python3 -B -m unittest discover -s tests -v)`. Expected: the new tests FAIL, because `gated` is not defined.
- [ ] **Step 3: Implement as specified under Interfaces.**
  - Update every in-repo caller found by `grep -rn "claude_cli(\|Embedder(" --include=*.py .`. `llmkit/provenance/cli.py` gains `--privacy-policy PATH` and `--approval-ref ID` flags. With neither, it exits 2 with the outbound-privacy message.
  - Existing tests that build an embedder or a CLI runner pass `privacy={"policy": None, "approval_ref": "test"}`.
  - Update `llmkit/README.md` where it shows construction, with one paragraph on `gated`.
  - Run `build_registry.py --write`.
- [ ] **Step 4: Run the tests and see them pass.** Run the Step 2 command and `python3 -B check_all.py`. Expected: zero failed steps.
- [ ] **Step 5: Commit** with `fix(llmkit): every runner and embedder sends through one privacy gate`, then dispatch the librarian.

### Task 7: Retained outputs. llm-eval previews and dq-assert's ambiguous samples

**Files:**
- Modify: `new-new/llm-eval/llm_eval.py:544`, `new-new/dq-assert/dq_assert.py:378–388`
- Test: `new-new/llm-eval/tests/test_llm_eval.py`, `new-new/dq-assert/tests/test_dq_assert.py`

**Interfaces:**
- llm-eval config gains `"retain_output_preview": bool`, default false.
  - When false, each result has `output_preview: null`. `output_sha256` stays.
  - When true, the preview is `out.text[:300]` passed through the client's privacy gate, or through `outbound_privacy.load(cfg.get("privacy"), sends=True, ...)` when the eval has no gate of its own. So turning it on without a privacy decision raises a `ConfigError`.
- dq-assert hides a sample column when any of these holds:
  - `classes.rows_for(c, obj)` has classes, which is what happens today;
  - `obj` is None and `classes.rows_for(c, None)` has classes on any object;
  - `obj` is set, no row of `classes` names `(c, obj)`, and `c` is classified on another object.

  A column the classifications positively mark as unclassified on `obj` is shown.

- [ ] **Step 1: Write the failing tests.**
  - `test_preview_not_retained_by_default`: the mock output contains `alice.synthetic@example.test`, and the `results.jsonl` text does not.
  - `test_preview_opt_in_needs_privacy`.
  - `test_sample_hidden_when_classified_on_other_object`: `email` is classified on `customers`, and the check runs on `orders_view`, which has no classification row. The sample shows the tag, not the address.
  - `test_sample_shown_when_explicitly_unclassified_here`.
- [ ] **Step 2: Run them and see them fail.** Run the llm-eval and dq-assert suites. Expected: FAIL, because the address is present.
- [ ] **Step 3: Implement as specified under Interfaces.** Add `outbound-privacy` to `llm-eval/module.json` `depends_on`, then run `build_registry.py --write`.
- [ ] **Step 4: Run the tests and see them pass.** Run both suites and `python3 -B check_all.py --only integration`, because `test_seam_column_classify.py` covers dq-assert. Expected: everything passes.
- [ ] **Step 5: Commit** with `fix(llm-eval,dq-assert): withhold retained outputs and ambiguous samples by default`, then dispatch the librarian.

### Task 8: workflow-runner. An ambiguous failure on a write is not retried

**Files:**
- Modify: `new-new/workflow-runner/workflow_runner.py` (the retry loop at 655–707, `dispatch` at 725–768, the module docstring)
- Test: `new-new/workflow-runner/tests/test_workflow_runner.py`

**Interfaces:**
- Produces:
  - `class NotApplied(StepFailed)`, meaning a step says definitively that it changed nothing.
  - A step key `"dedupes": true`, meaning the destination deduplicates on the key the runner passes. It is added to the valid step keys.
  - The idempotency key is passed to the step as env `WORKFLOW_IDEMPOTENCY_KEY` for `cmd`, and as keyword `idempotency_key` for `python`, but only when the target function accepts it (checked with `inspect.signature`).
- Rule: for a `cached` step whose `effect_of(step) != "read"`, an exception that is neither `NotApplied` nor a non-zero `cmd` exit leads to `needs_review`, with the `started` effect kept and no retry. The exceptions are `"dedupes": true` steps, which keep today's retry. A `cmd` non-zero exit is retried as now.

- [ ] **Step 1: Write the failing tests.**
  - `test_lost_ack_not_redelivered`: the python step appends to a delivery list, then raises `RuntimeError`, with `retry.max=1` and an `idempotency_key`. Expected: one delivery, step status `needs_review`, and a non-zero run exit.
  - `test_not_applied_is_retried`: the step raises `NotApplied` once, then succeeds. Expected: one delivery and `succeeded`.
  - `test_dedupes_step_retried_with_same_key`: both attempts receive the same `idempotency_key`.
  - `test_recovery_after_review`: `--force <sid>` after a review runs the step again, and the run succeeds.
- [ ] **Step 2: Run them and see them fail.** Run: `(cd new-new/workflow-runner && python3 -B -m unittest discover -s tests -v)`. Expected: FAIL, with two deliveries.
- [ ] **Step 3: Implement the rule in the `except Exception` branch**, mirroring the `StepTimeout` branch. Document `NotApplied` and `dedupes` in the module docstring and README.
- [ ] **Step 4: Run the tests and see them pass.** Run the suite and `python3 -B check_all.py --only integration`. Expected: everything passes.
- [ ] **Step 5: Commit** with `fix(workflow-runner): ambiguous write failures go to review instead of retry`, then dispatch the librarian.

### Task 9: agent-loop. Spend is checked after every response, before completion or tool dispatch

**Files:**
- Modify: `new-new/agent-loop/agent_loop.py:438–498`
- Test: `new-new/agent-loop/tests/test_agent_loop.py`

**Interfaces:**
- Status values are unchanged.
- A response that takes spend past a limit gives `status="budget_exhausted"` with `reason="max_tokens 5 exceeded by step 1 (10 used)"`, or the matching `max_cost_usd` form. Its tool calls are not dispatched and are logged with `decision: "budget_stopped"`.
- Each request's `max_tokens` is `min(self.max_tokens, remaining_tokens)`. When `remaining_tokens <= 0`, the model is not called.

- [ ] **Step 1: Write the failing tests.**
  - `test_overspend_not_completed`: limits of 5 tokens and $1, against a fake response of 10 tokens and $2 with no tool calls. Expected: `budget_exhausted`, not `completed`.
  - `test_overspend_blocks_tool_dispatch`: the same response carries a tool call, and the tool's spy shows zero calls.
  - `test_request_capped_to_remaining_tokens`: the fake client records `req.max_tokens`.
  - `test_zero_token_budget_never_calls`.
- [ ] **Step 2: Run them and see them fail.** Run: `(cd new-new/agent-loop && python3 -B -m unittest discover -s tests -v)`. Expected: FAIL, because the status is `completed`.
- [ ] **Step 3: Make the change.**
  - Add `exceeded() -> Optional[str]`, which uses strict `>` against the limits and is checked right after usage and cost accumulate, before the refusal, completion and tool branches.
  - The existing pre-call `over()` stays.
- [ ] **Step 4: Run the tests and see them pass.** Run the suite. Expected: everything passes.
- [ ] **Step 5: Commit** with `fix(agent-loop): enforce budgets on actual usage before completion or tool dispatch`, then dispatch the librarian.

### Task 10: llm-eval cost accounting, and a RAG evaluation through the serving path

**Files:**
- Modify: `new-new/llm-eval/llm_eval.py` (`run_judge` at about 398, the manifest at 548–553)
- Create: `new-new/project-forge/templates/rag-app/tests/test_serve_path.py`, registered in `recipes/rag-app.json` beside the other template tests
- Test: `new-new/llm-eval/tests/test_llm_eval.py`

**Interfaces:**
- `run_judge` returns its usage in the result dict, as `"judge_cost_usd": float | None` and `"judge_calls": int`, with `"judge_unpriced": int`.
- The manifest replaces `cost_usd` with:
  - `"cost": {"candidate_usd": float|None, "judge_usd": float|None, "total_known_usd": float, "unpriced_calls": int}`.
  - For one release, the top-level `cost_usd` stays equal to `total_known_usd`. Note that in the README.
- `eval_md` shows the three figures and the unpriced count.

- [ ] **Step 1: Write the failing tests.**
  - `test_judge_costs_in_manifest`: one candidate and three judge calls at $1 each give `cost.total_known_usd == 4.0`, `cost.judge_usd == 3.0`, and `cost_usd == 4.0`.
  - `test_unpriced_judge_counted`: one judge response with no cost gives `unpriced_calls == 1`.
  - `test_serve_path.py`, inside the generated project:
    - build the index;
    - call `rag_lite.answer(con, "How long are request records retained?", client=ScriptedClient())`. `ScriptedClient` replies citing the first `[chunk_id]` in the prompt and stating "30 days";
    - assert `ok` is True, the cited chunk's source is `retention.md`, and that chunk's text contains `30 days`, so the evidence supports the required claim.
    - A second case moves `retention.md` out and rebuilds. The same scripted reply now fails, either through `ok` or through the evidence check.
- [ ] **Step 2: Run them and see them fail.** Run the llm-eval suite and the rag-app demo. Expected: the cost tests FAIL ($1). The serve-path test fails on the second case, until Task 4 is in place.
- [ ] **Step 3: Implement as specified under Interfaces.**
- [ ] **Step 4: Run the tests and see them pass.** Run the llm-eval suite, `python3 -B new-new/project-forge/demo.py --all`, and `python3 -B check_all.py`. Expected: everything passes.
- [ ] **Step 5: Commit** with `fix(llm-eval): report judge and unpriced spend; rag-app evaluates the serving path`, then dispatch the librarian.

### Task 11: deploy-promote. Independent approval before deploy, and evidence as a separate result

**Files:**
- Modify: `new-new/deploy-promote/deploy_promote.py` (`evaluate` at 212–230, `hook_evidence` at 334–350, the end of `cmd_apply` at 465–479, the usage docstring)
- Test: `new-new/deploy-promote/tests/test_deploy_promote.py`, `new-new/_integration/tests/test_seam_promote_evidence_sod.py`

**Interfaces:**
- `evaluate(cfg, digest, to, approvers, who, version, committer="")`, where the excluded set is `{who, committer} - {""}`. The gate note names whichever was excluded.
- `hook_evidence(cfg, record) -> bool` returns True only when the record was written.
- `cmd_apply` prints `release: {result}; evidence: {recorded|incomplete|skipped (--no-hooks)}`, and returns:
  - 0 when the release is healthy and the evidence is recorded;
  - 1 when the release is not healthy;
  - 3 when the release is healthy but the evidence is incomplete. Add 3 to the docstring's exit codes.
  - With `--no-hooks`, evidence counts as `skipped` and a healthy release returns 0. That is explicit operator intent, and the record says so.

- [ ] **Step 1: Write the failing tests.**
  - `test_committer_cannot_approve`: prod requires 1 approval, `--committer dev-1 --approved-by dev-1`. Expected: gate refused, no deploy command run, and the ledger unchanged.
  - `test_failed_evidence_hook_exits_3`: point the evidence module at a script that exits 1. Expected: exit 3, and stdout contains `evidence: incomplete`.
  - In the seam test, change `test_self_approval_and_cross_env_identity_fail`. Its prod promote now expects a refusal (returncode 1), with no prod row in the ledger. The cross-env identity assertion moves to a promote whose approver is distinct.
- [ ] **Step 2: Run them and see them fail.** Run the deploy-promote suite and `python3 -B check_all.py --only integration`. Expected: FAIL, because promotion succeeds.
- [ ] **Step 3: Implement as specified under Interfaces.**
- [ ] **Step 4: Run the tests and see them pass.** Run the Step 2 commands. Expected: everything passes.
- [ ] **Step 5: Commit** with `fix(deploy-promote): exclude the committer from approvers; evidence completeness gates sign-off`, then dispatch the librarian.

### Task 12: ci-entrypoint. An empty stage is not a pass

**Files:**
- Modify: `new-new/ci-entrypoint/ci.py` (`validate` at 132–159, and the run path after `apply_os`)
- Test: `new-new/ci-entrypoint/tests/test_ci.py`

**Interfaces:**
- `validate` raises `ConfigError(f"stage {name!r} has no steps")` when a stage's `steps` is missing or `[]`.
- When `apply_os` leaves a selected stage with no steps on the current OS, `ci.py` exits 2, naming the stage and OS. To stop a stage running on one OS, remove it from that OS's event instead.
- `doctor` is exempt, because it is built in.

- [ ] **Step 1: Write the failing tests.**
  - `test_empty_stage_rejected`: a config with `"test": {"steps": []}` and `--stage test`. Expected: exit 2.
  - `test_os_override_to_empty_rejected`.
- [ ] **Step 2: Run them and see them fail.** Run: `(cd new-new/ci-entrypoint && python3 -B -m unittest discover -s tests -v)`. Expected: FAIL, with exit 0.
- [ ] **Step 3: Implement as specified under Interfaces.**
  - First run `grep -rn '"steps": \[\]' new-new/ci-entrypoint new-new/project-forge`. Any preset or template that relies on empty steps gets a real step or loses the stage, in this commit.
- [ ] **Step 4: Run the tests and see them pass.** Run the suite, `python3 -B new-new/project-forge/demo.py --all`, and `python3 -B check_all.py`. Expected: everything passes.
- [ ] **Step 5: Commit** with `fix(ci-entrypoint): a stage with no steps is invalid, not passed`, then dispatch the librarian.

### Task 13: Close the phase

- [ ] **Step 1:** On python3.9 and python3.14, run `python3 -B check_all.py`, `python3 -B new-v3/v3_ledger.py check` and `python3 -B new-new/project-forge/demo.py --all`. Expected: zero failed steps, zero ledger violations, and 6/6 recipes passing.
- [ ] **Step 2:** In `next-steps_analysis.md`, add one line under each finding: `Fixed in <sha> (reliability plan Task N).`
- [ ] **Step 3:** Commit with `docs: record reliability fixes against the analysis`. Then run a whole-branch review before merging.

---

## Later plans (not in this plan)

Each phase below gets its own plan, written when the previous phase is merged. The "done" test for each is the one in the analysis's "Recommended sequence".

| Phase | Plan scope | Depends on / decision needed |
|---|---|---|
| 2. Verification | A GitHub Actions matrix with:<br>• python 3.9 and the current Python;<br>• an optional-deps job (sqlglot, openpyxl, numpy, boto3);<br>• Windows PowerShell for `claude-hooks`;<br>• the Node report suites;<br>• evidence self-tests.<br><br>`check_all.py` learns an "expected suites" list and a skip-reason allowlist. The 12 entries in `guardrails/registry/known-resource-leaks.txt` are closed, then the file is emptied. | None. This plan's tests become the first gated suites. |
| 3. Consolidation | The remaining 1,719 pending ledger rows, and the 20 capabilities with known defects (including `freshness_window`, where a future timestamp counts as fresh). Then the functional layout (`libs/ ai/ data/ …`), using `standards/MOVING-AND-RENAMING-MODULES.md`. | README open question 9: whether to fix the defects during consolidation or one by one. |
| 4. Distribution | `forge export <module>…` writes a self-contained folder with its dependency closure and a minimal `registry.json`, tested from a clean temp dir (the llmkit → 8 modules case). A generated capability catalog replaces the hand-kept root README inventory, and each integration lists the command that last proved it. | Phase 3's layout, if done first; otherwise export uses the current paths. |
| 5. Integration | One qualified stack: a database, a model provider and a CI environment. Plus the end-to-end demonstration: classify, apply policy, run the pipeline, give a grounded answer and a certified report, then change a view so the report can no longer be certified. | Which database and provider to use. |
| 6. Expansion | Provider batch jobs, PDF and Word ingestion with durable citation locations, and more database adapters. Each one only when a use case exists. | Demand. |
