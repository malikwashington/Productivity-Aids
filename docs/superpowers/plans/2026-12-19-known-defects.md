# Known Defects Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix every verified behavioural defect in `new-new/` and `new stuff/`. Each fix starts with a test that reproduces the defect.

**Architecture:** One task per module. Each task first writes the test that reproduces the defect and watches it fail, then makes the smallest fix that turns it green without changing the module's interface. Nothing moves, and no module is merged into another; folding and the layout move are separate plans.

**Tech Stack:** Python 3.9+ standard library; `unittest`; sqlite for database paths. Vendor CLIs are faked through each module's existing injected runner.

**Spec:** `NEW-MODULES-ANALYSIS.md`, section "Known defects" (items 2, 3, 6, 7), at commit 2092f37 on branch `docs/new-modules-analysis`. Work on a new branch, `fix/known-defects`, cut from that branch.

## Global Constraints

- Module conventions apply (`new-new/CONVENTIONS.md`): standard library only in root code; exit 0 for clean, 1 for a finding, 2 for bad input or config; preview by default; never print a secret value.
- Never run a real vendor CLI (`aws`, `az`, `gcloud`, `gh`, `terraform`, `kubectl`) or open a network connection in a test.
- Run every test with `python3 -B` so no `__pycache__` is written.
- Run each module's suite from inside its folder with `python3 -B -m unittest discover -s tests`.
- Stale `Gates and Hooks/` and other wrong paths are out of scope. The migration plan's Part B fixes them by switching to name lookup.
- Do not change a module's config keys or CLI flags except where a task says so. Where a task adds a flag or field, update that module's README and example config in the same task.
- After the last task, the pattern library is updated through a librarian agent, never by hand.

## Review Focus

1. **A fix that closes the reported case but leaves a sibling path open.** For example, `data-profile --sensitive` fixed for CSV but not for DB or `compile`. Each such task's tests cover every path named in the spec.
2. **A fail-closed fix that blocks the normal, configured case.** `deploy-promote` must still deploy when change-window is present, configured, and open. Pinned in Task 1 (`test_open_window_still_deploys`).
3. **A config that was valid before and is now rejected.** Existing example configs must still load. Each task re-runs the module's example in its final step.
4. **A lock or ledger fix that deadlocks a single writer.** `llm-audit` must still append when one writer holds a live lock and then releases it. Pinned in Task 6 (`test_single_writer_reacquires_after_release`).
5. **A partial write after a crash.** `workflow-runner` and `sql-migrate` must leave state that says exactly what happened. Pinned in Tasks 3 and 5.

---

### Task 1: deploy-promote. The change window fails open, and `approved_at` is invented

**Files:**
- Modify: `new-new/deploy-promote/deploy_promote.py`
  - `hook_change_window` at lines 260-276
  - the approvals block at lines 299-305
  - config validation
- Modify: `new-new/deploy-promote/promote.example.json`. Give `hooks` explicit change-window settings.
- Modify: `new-new/deploy-promote/README.md`
- Test: `new-new/deploy-promote/tests/test_deploy_promote.py`

**Interfaces:**
- Config: `hooks.change_window` is one of `"required"` (default) or `"optional"`; `hooks.change_window_args` is a list of strings.
- Behaviour:
  - Only exit 0 from change-window proceeds.
  - Exit 1 refuses.
  - Any other exit, or a missing script, refuses with exit 1 and the message `REFUSED: change-window check could not decide (<reason>)`, unless `change_window` is `"optional"`. In that case it prints one `note:` line and proceeds.
  - When `change_window` is `"required"`, `change_window_args` must contain `--config`; otherwise config load exits 2.
- Approvals: `--approved-by` accepts `NAME` or `NAME@<ISO-8601>`. The ledger field is renamed `approved_at` → `checked_at` (the gate time), and `approved_at` is written only when a time was supplied. Readers of the old field: update `deploy-evidence` and the seam test `test_seam_promote_evidence_sod.py` if they read it.

- [ ] **Step 1:** Write the failing tests:
  - `test_missing_change_window_refuses_when_required`
  - `test_undecided_exit_refuses_when_required`: the fake change-window exits 2, so promote exits 1 and writes no ledger row.
  - `test_optional_change_window_missing_proceeds_with_note`
  - `test_open_window_still_deploys`
  - `test_required_without_config_arg_is_config_error`: exit 2.
  - `test_approval_time_recorded_only_when_given`: with `alice@2026-12-19T10:00:00Z` and plain `bob`, alice's row has `approved_at` and bob's does not, and both have `checked_at`.
- [ ] **Step 2:** Run the suite. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement the behaviour above.
- [ ] **Step 4:** Run the suite, then `python3 -B ../_integration/run_all.py --only deploy-promote deploy-evidence` or that module's seam tests. Expected: PASS.
- [ ] **Step 5:** Commit with the message `deploy-promote: change window fails closed; record approval time only when given`.

### Task 2: data-profile. `--sensitive` leaks values

**Files:**
- Modify: `new-new/data-profile/data_profile.py`
  - the CSV column summary at lines 283-304
  - `column_sql` at lines 405-408
  - `profile_db` at lines 457-461
  - the `compile` path
- Test: `new-new/data-profile/tests/test_data_profile.py`

**Interfaces:**
- For a sensitive column, `quantiles`, `patterns` and `length.histogram` are the string `"suppressed"`, and `length.min` and `length.max` are `"suppressed"`.
- `null`, `distinct` and `count` stay.
- No quantile, pattern or length SQL is generated for a sensitive column.

- [ ] **Step 1:** Write the failing tests:
  - `test_sensitive_csv_column_has_no_quantiles_patterns_or_lengths`: a 3-row CSV with a salary column marked sensitive. Assert that no real value appears anywhere in the JSON output, using `json.dumps` and a substring check for each value.
  - `test_sensitive_db_column_issues_no_quantile_sql`: sqlite, with captured statements.
  - `test_compile_omits_sensitive_value_sql`
- [ ] **Step 2:** Run the suite. Expected: FAIL.
- [ ] **Step 3:** Implement the suppression in all three paths.
- [ ] **Step 4:** Run the suite and the module's example. Expected: PASS.
- [ ] **Step 5:** Commit with the message `data-profile: --sensitive suppresses quantiles, patterns and lengths on every path`.

### Task 3: workflow-runner. The effect is recorded after dispatch, and a step with no key runs once ever

**Files:**
- Modify: `new-new/workflow-runner/workflow_runner.py`
  - the effects write around lines 594-615
  - the key derivation at lines 642-644
  - `resume` at line 479
  - `validate`
- Test: `new-new/workflow-runner/tests/test_workflow_runner.py`

**Interfaces:**
- An `effects` row is written with status `started` before dispatch, and set to `done` after.
- On resume, a step whose effect is `started` but not `done` gets status `needs_review`, and the run stops with exit 1 and the message `step <id>: side effect may have run; review then re-run with --force <id>`.
- `--force <step-id>` re-runs one such step.
- With no `idempotency_key`, the default key includes `run.id`, so each run executes the step again. An explicit key keeps its cross-run meaning.
- `validate` warns, but does not fail, on a write step with no key.

- [ ] **Step 1:** Write the failing tests:
  - `test_crash_between_dispatch_and_record_needs_review`: make the `done` update raise, then resume. The command ran once, the step is `needs_review`, and the exit is 1.
  - `test_force_reruns_one_step`
  - `test_keyless_write_step_runs_every_run`: 3 runs give 3 executions.
  - `test_explicit_key_still_dedupes_across_runs`
  - `test_validate_warns_on_keyless_write_step`
- [ ] **Step 2:** Run the suite. Expected: FAIL.
- [ ] **Step 3:** Implement the behaviour above.
- [ ] **Step 4:** Run the suite and the `webhook-intake` suite, which dispatches to workflow-runner. Expected: PASS.
- [ ] **Step 5:** Commit with the message `workflow-runner: record the effect before dispatch; default keys are per run`.

### Task 4: mask-clone. Its manifest is rejected by segregation-check

**Files:**
- Modify: `new-new/mask-clone/mask_clone.py`. Manifest writer at lines 515-522; add CLI flags.
- Modify: `new-new/mask-clone/README.md` and `mask-clone.example.json`
- Create: `new-new/_integration/tests/test_seam_maskclone_segregation.py`
- Test: `new-new/mask-clone/tests/test_mask_clone.py`

**Interfaces:**
- `run` takes `--source-env ENV --target-env ENV`. Both are required with `--apply`; without them, exit 2.
- The manifest adds:
  - `"kind": "redaction-manifest"`
  - `"flow": {"source_env": ..., "target_env": ...}`
  - `"outputs": [{"table": <name>, "sha256": <hash>}]`

  It keeps the existing `tables` block. The shape matches `redact.py:580-588` and what `segregation_check.verify_redaction_manifest` requires (`segregation_check.py:69, 223-233`).

- [ ] **Step 1:** Write the failing tests:
  - in mask-clone: `test_manifest_has_kind_flow_and_outputs` and `test_apply_without_envs_is_config_error`.
  - the seam test `test_segregation_check_accepts_mask_clone_manifest`, plus a mismatched-env case that must be rejected. Use the same structure as `test_seam_redact_segregation.py`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the mask-clone and segregation-check suites and the new seam test. Expected: PASS.
- [ ] **Step 5:** Commit with the message `mask-clone: manifest segregation-check accepts; seam test`.

### Task 5: sql-migrate. An applied migration is left unrecorded

**Files:**
- Modify: `new-new/sql-migrate/sql_migrate.py`
  - the fallback history write at lines 436-453
  - `CliAdapter` at lines 545-555
  - `cmd_apply` at lines 651-654
- Test: `new-new/sql-migrate/tests/test_sql_migrate.py`

**Interfaces:**
- If the statements were committed but no history row could be written, `apply` exits **3** with the message `APPLIED BUT UNRECORDED: <version> - run 'sql_migrate.py baseline --version <version>' after checking the schema`.
  - Exit 3 is a new code. Document it in the README as "state needs repair".
- A history-insert failure is reported separately from a statement failure, so the message no longer reads "statement 2 of 1".
- `CliAdapter` appends to its JSON ledger only after a confirmed history write.

- [ ] **Step 1:** Write the failing tests:
  - `test_unrecorded_apply_exits_3_and_says_so`: a non-transactional `SqliteAdapter` with `_insert` failing.
  - `test_history_failure_message_names_history_not_statement`
  - `test_cli_adapter_ledger_not_written_on_history_failure`
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the suite and `sql-migrate verify` on the example. Expected: PASS.
- [ ] **Step 5:** Commit with the message `sql-migrate: an applied but unrecorded migration exits 3 and says so`.

### Task 6: llm-audit. The lock can be stolen

**Files:**
- Modify: `new-new/llm-audit/llm_audit.py`, the lock class at lines 140-164.
- Test: `new-new/llm-audit/tests/test_llm_audit.py`

**Interfaces:**
- The lock file holds `{"pid": int, "host": str, "token": str}`.
- A lock is broken only if `host` matches the current host and that `pid` is no longer alive (`os.kill(pid, 0)` raises `ProcessLookupError`). Age alone never breaks it.
- `__exit__` removes the file only if its `token` matches the holder's.
- Lock creation stays `O_CREAT | O_EXCL`.

- [ ] **Step 1:** Write the failing tests:
  - `test_old_lock_of_live_process_is_not_stolen`: age the mtime by 61 s while the holder's pid is alive. A second writer times out.
  - `test_lock_of_dead_process_is_broken`: a pid from a finished subprocess.
  - `test_release_does_not_remove_another_holders_lock`
  - `test_single_writer_reacquires_after_release`
- [ ] **Step 2:** Run them. Expected: FAIL (the first and third).
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the suite and `llm_audit.py verify` on a two-writer sequential run. Expected: PASS, and the chain verifies.
- [ ] **Step 5:** Commit with the message `llm-audit: lock broken only for a dead holder; release checks its token`.

### Task 7: prompt-registry. `mark-evaluated` needs no evaluation

**Files:**
- Modify: `new-new/prompt-registry/prompt_registry.py`. `mark-evaluated` at lines 211-224; `verify` at lines 230-245.
- Modify: `new-new/prompt-registry/README.md`
- Test: `new-new/prompt-registry/tests/test_prompt_registry.py`

**Interfaces:**
- `mark-evaluated --id ID --by NAME --eval-run DIR`.
  - `DIR` holds llm-eval's `run.json` and `results.jsonl`.
  - The command refuses with exit 1 unless the sha256 of `results.jsonl` matches the `results_sha256` in `run.json`, at least one case for this prompt id passed, and none failed.
  - It stores `evaluation_ref = "llm-eval:<results_sha256>"`.
- `verify` re-checks that a stored `evaluation_ref` has the `llm-eval:<64 hex>` shape. It does not re-read the run directory.
- llm-eval's own `--mark-evaluated` path (`llm_eval.py:752-758`) keeps working. Update it to pass `--eval-run` if it shells out, or to call the same check if it imports.

- [ ] **Step 1:** Write the failing tests:
  - `test_mark_evaluated_without_eval_run_is_refused`
  - `test_mark_evaluated_with_tampered_results_is_refused`
  - `test_mark_evaluated_with_failing_case_is_refused`
  - `test_mark_evaluated_with_passing_run_records_ref`
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the prompt-registry and llm-eval suites. Expected: PASS.
- [ ] **Step 5:** Commit with the message `prompt-registry: mark-evaluated requires a passing llm-eval run`.

### Task 8: llm-eval. The baseline hashes are never re-checked

**Files:**
- Modify: `new-new/llm-eval/llm_eval.py`, `gate()` at lines 603-624.
- Test: `new-new/llm-eval/tests/test_llm_eval.py`

**Interfaces:**
- `gate()` recomputes `cases_sha256` and `results_sha256` from the baseline's files and refuses with exit 2 and the message `baseline does not match its recorded hashes (<which>)` on any mismatch.

- [ ] **Step 1:** Write the failing test `test_hand_edited_baseline_is_refused`, which flips one result in `baseline.json`'s results file.
- [ ] **Step 2:** Run it. Expected: FAIL. Implement it, then run the suite. Expected: PASS.
- [ ] **Step 3:** Commit with the message `llm-eval: gate verifies the baseline's recorded hashes`.

### Task 9: llm-client. Cost is under-billed and the budget can overshoot

The llm-client fold, decided 2026-12-19 in `NEW-MODULES-ANALYSIS.md`, later moves cost into a `pricing` module and the budget into a `spend` module. Do not wait for it: these tests describe behaviour, not where the code lives, so they move unchanged with the code and become the fold's acceptance tests. Keep the fix small, because it will be replaced.

**Files:**
- Modify: `new-new/llm-client/llm_client.py`
  - `compute_cost` at lines 228-242
  - the budget check before each call
  - the spend ledger
- Test: `new-new/llm-client/tests/test_llm_client.py`

**Interfaces:**
- Cost is computed with `decimal.Decimal` from the price strings.
  - When `usage` has cache-write or cache-read tokens and the row has no price for that kind, `compute_cost` returns None. The model then counts as unpriced, and a configured budget refuses the call, as it already does for placeholders.
  - The ledger stores cost as a decimal string.
- Budget: before sending, the client reserves the estimated maximum cost for the request in the ledger. That is input tokens at the input price, plus `max_tokens` at the output price. It settles the reserve to the actual cost afterwards and releases it on error.
  - The reserve and settle happen under a file lock, the same lock design as Task 6. Copy it, and add the copy to `_integration/golden-drift.json` as group `holder-lock` with canonical `llm-audit/llm_audit.py`. If that file mixes the lock with other code, extract the lock to `llm-audit/_holderlock.py` first and copy that.

- [ ] **Step 1:** Write the failing tests:
  - `test_missing_cache_write_price_makes_call_unpriced`
  - `test_cost_is_exact_decimal`
  - `test_parallel_calls_cannot_overshoot_budget`: two threads with mock transport and a budget for exactly one call. Exactly one is sent.
  - `test_reserve_released_on_error`
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the llm-client, llm-eval, rag-lite and workflow-runner suites, which all use llm-client. Expected: PASS.
- [ ] **Step 5:** Commit with the message `llm-client: decimal cost that refuses to guess; budget reserved before send`.

### Task 10: structured-output. `True` is treated as `1`

**Files:**
- Modify: `new-new/structured-output/structured_output.py`. Every equality used for `enum` and `const`, and the `uniqueItems` comparison.
- Test: `new-new/structured-output/tests/test_structured_output.py`

**Interfaces:**
- `enum`, `const` and `uniqueItems` compare with a type-aware equality: bool never equals int or float; `1` equals `1.0`.
- A required `""` stays valid, because JSON Schema allows it.

- [ ] **Step 1:** Write the failing tests:
  - `test_true_is_not_in_enum_of_one`
  - `test_const_false_rejects_zero`
  - `test_unique_items_keeps_true_and_one_distinct`
  - `test_one_equals_one_point_zero_in_enum`, which must still pass.
- [ ] **Step 2:** Run them. Expected: the first three FAIL. Implement. Run the suite. Expected: PASS.
- [ ] **Step 3:** Commit with the message `structured-output: booleans never equal numbers in enum, const, uniqueItems`.

### Task 11: ci-entrypoint. A timeout leaves grandchildren running

**Files:**
- Modify: `new-new/ci-entrypoint/ci.py`, `run_step` at lines 227-256.
- Test: `new-new/ci-entrypoint/tests/test_ci.py`

**Interfaces:**
- On POSIX, steps start with `start_new_session=True`, and a timeout kills the group with `os.killpg(proc.pid, SIGTERM)`, then `SIGKILL` after 5 s.
- On Windows, steps start with `CREATE_NEW_PROCESS_GROUP`; on timeout, `taskkill /T /F /PID`.

- [ ] **Step 1:** Write the failing test `test_timeout_kills_grandchildren`. The step is a Python script that starts a sleeping child, writes the child's pid to a file, and sleeps past the timeout. Assert that the child's pid is gone within 6 s. Skip on Windows.
- [ ] **Step 2:** Run it. Expected: FAIL. Implement it, then run the suite. Expected: PASS.
- [ ] **Step 3:** Commit with the message `ci-entrypoint: timeouts kill the whole process group`.

### Task 12: recon and catalog-comments. A drifted carry-over, and a silent 0%

**Files:**
- Modify: `new-new/recon/recon.py`, lines 395-410. Replace its classified-diff reader with the semantics of `reports/reference-compare/reference_compare.py:read_classified`, around line 183:
  - tags key on `(kind, key, column, actual, reference)`;
  - an unknown classification is an error, exit 2.
- Modify: `new-new/catalog-comments/catalog_comments.py`, lines 87-92. When the input has no comment column, exit 2 with `no comment column found in <file> (looked for: <names>)` instead of reporting 0%.
- Test: `new-new/recon/tests/test_recon.py` and `new-new/catalog-comments/tests/test_catalog_comments.py`

- [ ] **Step 1:** Write the failing tests:
  - `test_tag_does_not_survive_value_change`
  - `test_unknown_classification_is_error`
  - `test_harvest_columns_without_comment_column_is_error`. Its input header is `table_schema,table_name,column_name`, as `lineage graph/catalog-harvest/harvest_pg_catalog.py:83` writes it.
- [ ] **Step 2:** Run them. Expected: FAIL. Implement. Run both suites. Expected: PASS.
- [ ] **Step 3:** Commit with the message `recon: carry-over matches reference-compare; catalog-comments refuses input with no comment column`.

### Task 13: The four defects in `new stuff/`, with their first tests

**Files:**
- Create a test file in each module:
  - `new stuff/report-contract/tests/test_report_contract.py`
  - `new stuff/report-pin/tests/test_report_pin.py`
  - `new stuff/column-classify/tests/test_column_classify.py`
  - `new stuff/param-template/tests/test_param_template.py`
- Modify:
  - `report_contract.py`: duplicate columns.
  - `report_pin.py`: the certified status is bound to the hashes.
  - `column_classify.py`: exit when there is no DDL.
  - `param_template.py`: placeholder replacement.

**Interfaces:**
- report-contract: a request with duplicate columns, such as `--columns a,a`, is refused with exit 2 and `duplicate column: a`. It is never labelled.
- report-pin:
  - A report is `certified` only if the pin file holds a certification whose hashes match the current SQL and view hashes.
  - A `status: certified` read from the definitions file without one is reported as `uncertified (status claimed in definitions, no certification)`, and `verify` exits 1.
- column-classify: when no DDL was read (no `--ddl-dir`, or an empty one), exit 2 with `no DDL read; cannot check gates`. Everything is no longer silently counted as `no_ddl` with exit 0.
- param-template: replacement matches whole placeholder names only, with a regex word boundary after the name. `:p_region` must not match inside `:p_region_code`. This applies in both bind and literal mode.

- [ ] **Step 1:** Write one failing test per defect: `test_duplicate_columns_refused`, `test_definitions_status_alone_is_not_certified`, `test_no_ddl_is_config_error`, `test_prefix_placeholder_not_replaced_inside_longer_one`. Also add `test_help_and_example_run` per module, which asserts that `--help` exits 0 and the example config does not exit 2.
- [ ] **Step 2:** Run each module's tests. Expected: the defect tests FAIL.
- [ ] **Step 3:** Fix each defect.
- [ ] **Step 4:** Run each module's tests. Expected: PASS.
- [ ] **Step 5:** Commit with the message `new stuff: first tests; fix duplicate columns, unbound certified status, vacuous pass, prefix placeholder`.

### Task 14: git-hooks on macOS, and the committed results file

**Files:**
- Modify: `new-new/git-hooks/install.sh`. Use `pwd -P` in both comparisons.
- Modify: `new-new/_integration/run_all.py`. Write results to `out/RESULTS.md`.
- Modify: `.gitignore` (add `out/`).
- Delete: `new-new/_integration/RESULTS.md`
- Modify: `docs/superpowers/plans/2026-12-19-module-layout-migration.md`, Task 2. Remove these two fixes from it, since this task now owns them; the baseline expects 0 git-hooks failures.

- [ ] **Step 1:** Run the git-hooks suite. Expected: 1 FAIL, the existing test for a relative `core.hooksPath`.
- [ ] **Step 2:** Apply the fix and re-run. Expected: PASS.
- [ ] **Step 3:** Move the results output, and run `python3 -B new-new/_integration/run_all.py`. Expected: `out/RESULTS.md` exists and `git status` shows it untracked-ignored.
- [ ] **Step 4:** Commit with the message `git-hooks: macOS-safe install; integration results are an output, not a committed file`.

### Task 15: deploy-evidence. Check the reported unlocked append

**Files:**
- Test: `new-new/deploy-evidence/tests/test_deploy_evidence.py`
- Modify `new-new/deploy-evidence/deploy_evidence.py` only if the test fails.

- [ ] **Step 1:** Write `test_concurrent_appends_keep_one_chain`: 8 processes append 25 entries each, then `verify` must pass with 200 entries.
- [ ] **Step 2:** Run it 5 times.
  - If it never fails, record "not reproduced" in `NEW-MODULES-ANALYSIS.md` under "Known defects" and commit only the test.
  - If it fails, add the holder lock from Task 6 around the append, add the copy to the `holder-lock` drift group, re-run 5 times (Expected: PASS), and commit with the message `deploy-evidence: appends hold the ledger lock`.

### Task 16: Close-out

- [ ] **Step 1:** Run every touched module's suite and `python3 -B new-new/_integration/run_all.py`. Expected: 0 failures. Skips are limited to the two stale-path tests, which the migration plan fixes.
- [ ] **Step 2:** Update `NEW-MODULES-ANALYSIS.md`, "Known defects": mark each fixed item with its commit.
- [ ] **Step 3:** Ask a librarian agent to update the pattern library. For each defect fixed here, the productivity-aids avoids row moves from `seen` to `countered` (or to `countered, in part`), naming the test that now prevents it. The adopt rows that were `adopted, in part` only because of these defects become `adopted`. Then the librarian commits and pushes.
