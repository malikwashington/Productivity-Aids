# Consolidation (Phase 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use verified-subagent-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The 93 capabilities still in `new-v3/` become libs with their 20 known defects fixed, the money rule exists once, and every module lives in a folder named for what it does.

**Architecture:** Three parts, in this order. Part A runs the 16 tasks of the capability-consolidation plan that were never run, plus its close-out, so the ledger's final check passes and `new-v3/` is gone. Part B gives the cost rule one owner in `libs/pricing` and points agent-loop and llm-eval at it. Part C moves every module out of `new stuff/`, `new-new/` and the single-module root folders into the functional layout, one destination folder per commit, with `move_module.py`. Modules already find each other by registry name, so a move is `git mv`, a regenerated registry and text cleanup.

**Tech Stack:** Python 3.9+ standard library; `guardrails/registry` (`move_module.py`, `build_registry.py`, `path_lint.py`, `ci_matrix.py`); `new-v3/v3_ledger.py`; the CI workflow from Phase 2.

**Spec:** `next-steps_analysis.md` ("Recommended sequence" row 3; "Architecture and distribution"; "Use the test ledger to finish consolidation incrementally"). Procedure documents this plan uses and does not repeat: `docs/superpowers/plans/2026-12-25-capability-consolidation.md` (Part A's task text), `standards/MOVING-AND-RENAMING-MODULES.md` (Part C's procedure). Facts this plan was written from: `.superpowers/sdd/phase3-facts.md` in the verification worktree (not tracked).

**Done test (from the analysis):** "The migration ledger passes its final check. Registry, path and link checks pass after moves."

**Branch:** `refactor/consolidation`, cut from `ci/verification` after `fix/defects` (the known-defects plan, docs/superpowers/plans/2026-12-30-known-defects.md) has been merged into `ci/verification` locally. This plan is not executed before that. Line numbers below were taken before that merge; re-derive them after it.

## Decisions already made (Malik, 2026-12-30)

- **Layout:** the names in next-steps_analysis.md: `libs/ ai/ data/ finance/ governance/ delivery/ reporting/ scaffolding/ integrations/ standards/ examples/ docs/`. This supersedes the destinations of the 2026-12-19 migration plan's Part C and of the "Placement" section of NEW-MODULES-ANALYSIS.md. Their procedure and their rules stay: two levels deep at most; a module that fits two folders goes where it is mainly invoked; scaffolding parts stay in their module's folder.
- **The 20 capabilities with known defects** are fixed in Part A, each in the task that moves it, test-first. They are not fixed in place first.

## Decisions this plan proposes (rule on these when you read it)

Each has a default the plan is written against. Changing one changes a table row, not the plan's shape.

- **D1. The kit's own tooling keeps a `guardrails/` folder.** `registry` stays at `guardrails/registry` (its path is written literally in `.githooks/pre-commit`, `ci_matrix.py`, `check_all.py` and the workflow), and `integration`, `devtools` and `markdown-checks` join it. None of the twelve names fits them: they are what checks the kit, not something a client project uses. Cost: a thirteenth top-level folder. Alternative: `libs/` for all four.
- **D2. `llmkit` goes to `ai/`, `finkit` and `xlkit` to `finance/`.** They are imported packages, and the older analysis put them in `libs/`; by domain they belong with the tools that use them, and `finance/` is otherwise empty. Cost: anyone who put the repository root on `PYTHONPATH` to `import llmkit` must change it; nothing in the repository can detect that.
- **D3. The privacy tools go to `governance/` together:** `column-classify`, `redact`, `safe-extract`, `sanitize`, `mask-clone`, `tenant-isolation` (the members of `packs/privacy.json` that are tools). Alternative: `data/`.
- **D4. `reports/finance` becomes module and folder `finance-report`** under `reporting/`, so no module is called `finance` beside a top-level `finance/`. The old name stays an alias for one release.
- **D5. `utilities` is split.** Its four nested modules go to their own homes; what is left (`mdtable/`, `swatch/`, the tests) becomes `reporting/utilities`.
- **D6. `examples/` is not created.** No module is an example today.
- **D7. The money rule is llm-eval's rule** (table in Task B1). It is the stricter of the two and the one written on purpose; agent-loop's two kept behaviours survive because both are about what happens when a cost is unpriced under a limit.
- **D8. `notify` is renamed `msg-team`** in its move task (decided 2026-12-25, never done).

## Global Constraints

- Everything in the capability-consolidation plan's "Global Constraints" binds Part A. Its `check_all --fail-on-skip` step is replaced by the checks below.
- Python floor 3.9; standard library only; run Python with `-B`.
- Local checks are scoped (Malik, 2026-12-29: no whole-repo runs): the suites of the modules a task touches on python3.9 and python3.14; `python3 -B check_all.py --only registry path-lint links`; `python3 -B guardrails/registry/ci_matrix.py --check`; and, when a task moves or creates a module, `(cd <integration folder> && python3 -B -m unittest discover -s tests)`.
- The whole-repo gate is CI. A task is not finished until its commit is green in the `core`, `optional-deps`, `windows`, `node-reports` and `evidence` jobs. Pushing `refactor/consolidation` needs Malik's go-ahead once, at the start; nothing is merged to master by this plan.
- A new or moved suite that skips needs its `allowed-skips.txt` line in the same commit. A moved module keeps its name, so its lines keep working.
- Every file moves with `git mv`. A commit that moves a file does not also rewrite it: content changes that a move needs (a path literal, a README command) are limited to the lines that name the path.
- `registry.json` and `.github/workflows/ci.yml` are generated: `build_registry.py --write`, `ci_matrix.py --write`. Never edited by hand.
- A module is reached by `resolve("<name>")`, never by a path literal. Part C adds no path literal and removes the ones listed in Task C2.
- The ledger total stays 2,735. A row is `deleted` only with a note citing a decision by Malik.
- Pattern-library updates go through a librarian. The library cites this repository's paths in 366 files: after Part C a librarian is asked to update them (Task C13); nobody edits the library by hand.
- Commit messages: Part A as the consolidation plan says (`libs/<lib>: consolidate <n> capabilities; fix <defect ids>`); Part B `fix(money): …`; Part C `move(<folder>): …`.

## Review Focus

1. **A defect fixed in the lib but still reachable through an old import.** After a Part A task, nothing may import the capability from `new-v3/capabilities`. Test: each Part A task's `tests/test_contract.py` plus `v3_ledger.py check` (rule 1: a moved row's old id is gone from new-v3).
2. **A test that goes quiet instead of red when its file moves.** An expected-failure test that builds a path by hand fails with FileNotFoundError after a move and still counts as an expected failure. Test: Task C2 `test_no_expected_failure_test_reaches_a_sibling_by_path`.
3. **A `.gitattributes` or `.gitignore` line that names a path which no longer exists.** It stops applying without a word: CRLF fixtures are renormalised, or a secrets file becomes committable. Test: Task C1 `test_attribute_and_ignore_paths_exist`.
4. **A cost that one module prices and the other calls unpriced.** Test: Task B1 turns the 11 expected failures of `test_seam_money_rule.py` into passing tests and adds `test_both_modules_call_the_one_rule`.
5. **A user command in a README that still names an old folder.** Test: Task C12 `test_readme_commands_name_existing_paths`.

---

## Part A: finish the capability consolidation

Part A's task text is in `docs/superpowers/plans/2026-12-25-capability-consolidation.md`. Each task below is that plan's task of the same number, run from that file (`task-brief <that plan> <N>`), with the amendments in this section. That plan's "Tasks 2–25: the mechanism libs" preamble (its common steps 1 to 6) is part of every brief.

**Amendments that apply to every Part A task:**

- Step 5's `check_all --fail-on-skip` becomes this plan's scoped checks plus `python3 -B new-v3/v3_ledger.py check` (0 violations) and the lib's own suite on both interpreters.
- The task's commit also carries: the new lib's entry in `registry.json` (regenerated), any `allowed-skips.txt` line its suite needs, and the `golden-drift.json` members for its `_libpath.py` / `_kitpath.py` copies.
- Each defect in the task's block gets its named failing test first (`test_<defect-id>_<short>`), run and seen to fail against the unmoved capability's behaviour, then the fix. The 20 defects of README open question 9 are listed per task below so none is missed; a task block in the consolidation plan may name more, and all of them are fixed.
- A lib does not import another mechanism lib. A combination is a pack.

| Task | Lib | Pending rows | README-Q9 defects it must fix (capability: defect) |
|---|---|---:|---|
| A2 | `untrusted-input` | 91 | address_guard: NAT64 `64:ff9b::7f00:1` and IPv4-compatible `::127.0.0.1` pass under `allow_private=False` (b1 D9) |
| A3 | `disclosure` | 93 | public_projection: a field whitelisted `True` passes a nested dict or list whole (b2 D26); redact_or_fail: the placeholder is used as a regex template, and a blank token list returns the text unchanged (b2 D22) |
| A6 | `decisions` | 74 | decision_merge: a second merge destroys a decided row (b1 D2); gap_register: `open_item` drops the prefix and width (b1 D24); decide_number: supersede cycles, and one branch landed twice gets two numbers (b1 D10) |
| A7 | `effects` | 138 | submission_ledger: `confirm` overwrites a confirmed remote id (b3 14) |
| A9 | `verdicts` | 125 | attested_verdict: `floor=0` with 0 eligible is PASS (b1 D4) |
| A11 | `remote-truth` | 122 | freshness_window: a `newest` in the future is READY (b1 D23); hook_liveness: NaN reads LIVE and `ran_checks=0` is ok (b2 D2), `check_all` reports the heartbeat's own name (b2 D3) |
| A12 | `polling` | 91 | deploy_certify: certifies past the deadline and ignores a later terminal-bad observation (b1 D11); readiness: a forbidden-only rule is ready on an empty observation (b2 D21) |
| A14 | `destructive-guard` | 106 | blast_radius: `permitted` can exceed the population (b1 D7) |
| A15 | `monotonic` | 113 | loosening_audit: `\btimeout\b` matches `timeout-minutes`, numbers lose their sign (b2 D10); pointer_publish: `retained_prefixes` not de-duplicated, new prefix not checked against the live one (b2 D18) |
| A16 | `repo-hygiene` | 68 | none of the 20 |
| A18 | `reconcile` | 131 | none of the 20 |
| A19 | `doc-facts` | 125 | enumeration_anchor: `ADR-1:` and `ADR-1.` count as two (b1 D17); stale_comment: an inline trailing comment is compared with the next line (b3 1); supersession_sweep: a term with non-word edges never matches, `exempt_paths=[""]` exempts everything (b3 10) |
| A21 | `names` | 110 | none of the 20 |
| A22 | `params` | 91 | parameter_registry: with `as_of=None` a row valid from the future is in force, SQL NULL becomes `"None"` (b2 D15) |
| A23 | `ledgers` | 132 | none of the 20 |
| A25 | `compat`, `issue-codes` | 109 | issue_catalogue: a blocking ERROR without `http_status` gives `status_for` None, and `Issue.detail` shares one mutable `{}` (b2 D8) |

The rows sum to 1,719. Order: as numbered. The tasks are independent of each other (no lateral imports), so a stuck task does not hold the next.

### Task A26: Close-out (the consolidation plan's Task 26)

Run from that plan's Task 26 text, with these amendments:

- [ ] **Step 1:** `python3 -B new-v3/v3_ledger.py check --final`. Expected: exit 0; `pending 0`, `deleted 0`, moved + rewritten + inverted = 2,735. Save the summary line in the commit message.
- [ ] **Step 2:** The contract text goes to `standards/CAPABILITY-CONTRACT.md` (`standards/` exists).
- [ ] **Step 3:** `git rm -r new-v3/capabilities new-v3/v3_ledger.py`; delete `libs/ground-rules/tests/test_v3_ledger.py`; the TSV stays. `new-v3/pattern-library-seed.md` and `seed_pattern_library.py` move to `docs/reviews/2026-12-25-new-v3/` with `git mv`; `new-v3/` is then empty and gone. Remove `new-v3/mining/` from `.gitignore`.
- [ ] **Step 4:** Packs as that task says: `packs/privacy.json` gains `disclosure` and `untrusted-input`, `packs/scaffolding.json` gains `testgate`, and `packs/delivery.json` and `packs/review.json` are created.
- [ ] **Step 5:** `python3 -B -m ground_rules.contract --interpreters python3.9 python3 --all`. Expected: every lib conforms.
- [ ] **Step 6:** README open question 9 is removed; in `next-steps_analysis.md` the "Use the test ledger" bullet gets one line: `*Done in <sha> (consolidation plan Part A): 0 rows pending; the 20 capabilities' defects are fixed, each by a test named for its defect id.*`
- [ ] **Step 7:** Commit `consolidation: close out; the ledger's final check passes; new-v3 is removed`. A librarian is told which defect ids are now countered and by which tests.

---

## Part B: one money rule

### Task B1: `pricing.exact_cost`, used by agent-loop and llm-eval

**Files:**
- Create: `libs/pricing/pricing/money.py`, `libs/pricing/tests/test_money.py`
- Modify: `libs/pricing/module.json` (export `money`), `new-new/agent-loop/agent_loop.py` (`_plain` :103, `_finite_decimal` :112, `_exact_cost` :120 removed; use at :209), `new-new/agent-loop/module.json` (`depends_on` gains `pricing`), `new-new/llm-eval/llm_eval.py` (`EXP_MIN`/`EXP_MAX`/`BEYOND` :147-148, `_money` :151, `_exact_cost` :167 removed; uses at :201 and :1050), `new-new/llm-eval/module.json` (`depends_on` gains `pricing`), `new-new/_integration/tests/test_seam_money_rule.py`
- (After Part C these paths are `ai/agent-loop` and `ai/llm-eval`; Part B runs before Part C.)

**Interfaces:**
- Produces: `pricing.money.exact_cost(value) -> Optional[decimal.Decimal]`. `None` means unpriced. `pricing.money.BEYOND = Decimal("1E+401")`.

The rule, input by input (D7; the 15 inputs the two copies already agree on keep their shared answer, listed in `test_the_two_copies_agree_on_every_ordinary_cost`):

| Input | `exact_cost` returns | agent-loop today | llm-eval today |
|---|---|---|---|
| `True`, `False` | `None` | 1, 0 | None |
| `nan`, `inf`, `-inf` | `None` | NaN, Infinity, -Infinity | None |
| `-1`, `-0.5` | `None` | -1, -0.5 | None |
| `Decimal("0.1")` | `Decimal("0.1")` | None | 0.1 |
| `10**400`, `10**5000`, `Decimal("1E+500")` | `BEYOND` | exact, exact, None | BEYOND |

agent-loop's two kept behaviours (audit inventory `t9-14`, rows 2 and 3) must still hold, and each has a test in this task: with `max_cost_usd` set, a call whose cost is unpriced stops the run with the existing "unpriced; stopping" result (so a negative or NaN cost cannot hide an overspend), and an infinite cost under a limit stops the run. What changes for agent-loop: with no limit set, a NaN, infinite, negative or boolean cost is reported as unpriced where it was reported as that number.

**From the known-defects plan.** Five atoms of that plan change how a cost value is read, so they were moved here; this task must close each one (its pinned test passes and loses its expected-failure decorator) or re-pin it (it stays an expected failure, and the report says why the one rule does not decide it):

| Atom | Pinned test (expected failure today) | What it wants |
|---|---|---|
| AL-S-06 | `new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_a_blank_cost_limit_does_not_stop_a_zero_token_run_from_reporting` | a blank `max_cost_usd` does not crash a zero-token run (`_cost_limit`) |
| AL-S-07 | `new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_non_numeric_cost_limit_is_a_config_error` | a non-numeric `max_cost_usd` is a ConfigError (exit 2), not a traceback |
| AL-S-08 | `new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_non_finite_float_limit_is_read_by_value` | an infinite float-subclass cost limit is read by its value, not its string |
| LE-C-02 | `new-new/llm-eval/tests/test_llm_eval.py :: CostGapsLeftOpen.test_a_rational_or_other_real_number_cost_is_a_price` | a Fraction (or other real-number) cost is a price |
| LE-C-03 | `new-new/llm-eval/tests/test_llm_eval.py :: ParkedAtTheRoundCapTask10.test_a_mapping_reply_with_cost_as_an_attribute_is_priced` | a Mapping reply that carries `cost_usd` as an attribute is priced (`_cost_of`) |

Their blocks in the known-defects plan hold the constraints (the passing tests each must keep). That plan also holds AL-S-09 (max_tokens, max_steps and max_wall_s read by value), which stays pinned there; if it is ever released, its fix must not depend on `_plain`, which this task removes.

- [ ] **Step 1: Write the failing tests.**
  - `libs/pricing/tests/test_money.py`: `test_ordinary_costs` (the 15 agreed inputs, each with its present shared answer, copied from the seam test); `test_bool_is_unpriced`; `test_non_finite_is_unpriced`; `test_negative_is_unpriced`; `test_decimal_is_accepted`; `test_beyond_range_is_clamped` (the three inputs give `BEYOND`); `test_result_is_decimal_or_none` over all 26 inputs.
  - `test_seam_money_rule.py`: remove `@unittest.expectedFailure` from the 11 tests, changing no assertion; add `test_both_modules_call_the_one_rule` (neither module's source defines `_exact_cost` or `_money`; both resolve `pricing`).
  - agent-loop's suite: `test_unpriced_cost_under_a_limit_stops` for `nan`, `-1`, `-0.5`, `True`; `test_infinite_cost_under_a_limit_stops`; `test_unpriced_cost_without_a_limit_is_reported_unpriced`.
- [ ] **Step 2: Run and see them fail.** `(cd libs/pricing && python3 -B -m unittest discover -s tests)`: ERROR, no module `money`. `(cd new-new/_integration && python3 -B -m unittest tests.test_seam_money_rule)`: 11 failures.
- [ ] **Step 3: Implement `exact_cost` in `money.py`** as llm-eval's `_money` plus `_exact_cost` do today, then delete both copies and call the lib through `resolve("pricing")` as each module already loads its other libs.
- [ ] **Step 4: Run** the three suites (pricing, agent-loop, llm-eval) and the seam test on python3.9 and python3.14, then `python3 -B guardrails/registry/build_registry.py --write` and the scoped checks. Expected: all pass; the seam test reports 12 tests, 0 expected failures. Any agent-loop or llm-eval test that pinned a removed answer is listed in the report with its old and new expectation; it is changed only if the table above decides it.
- [ ] **Step 5: Commit** `fix(money): one cost rule in libs/pricing; agent-loop and llm-eval use it`.

---

## Part C: the functional layout

Procedure for every move: `standards/MOVING-AND-RENAMING-MODULES.md`, steps 1 to 5, with `move_module.py` (preview first, then `--apply`). One commit per destination folder. Aliases are removed in Task C13, not earlier.

### Where each module goes

| Destination | Modules (registry names) |
|---|---|
| `ai/` | agent-loop, injection-pack, llm-audit, llm-client, llm-eval, mcp-stdio, model-registry-drift, prompt-registry, rag-lite, structured-output, llmkit (D2) |
| `data/` | backfill-plan, catalog-comments, catalog-diff, dag-spec, data-profile, dq-assert, load-patterns, query-profile, recon, restore-drill, schema-contract, sql-lint, sql-migrate, synth-data, kb-id, read-tabular, lineage (folder `lineage graph` becomes `data/lineage`; `catalog-harvest` moves inside it) |
| `finance/` | finkit, xlkit (D2) |
| `governance/` | access-policy-test, access-review, credential-rotation, drift-watch, egress-allowlist, naming-tagging, pipeline-lint, policy-check, segregation-check, supply-chain-check, git-hooks, claude-hooks (with `secrets-scan` and `sql-and-write-gates` inside it), column-classify, redact, safe-extract, sanitize, mask-clone, tenant-isolation (D3) |
| `delivery/` | artifact-attest, change-detect, change-window, ci-entrypoint, contract-check, deploy-evidence, deploy-promote, golden-run, release-version, smoke-probe |
| `reporting/` | md2docx, reference-compare, report-profile, report-registry, root-cause, report-pin, handover-pack, knowledge-pack, finance (renamed `finance-report`, D4), utilities (what is left of it, D5) |
| `scaffolding/` | adr-log, ci-oidc-federation, claude-project-bootstrap, config-contract, container-kit, env-doctor, feature-flags, log-kit, project-forge, repo-bootstrap, secret-adapter, service-skeleton, tf-bootstrap, glue-job-scaffold |
| `integrations/` | evidence-fetchers, github-issues, api-pull, webhook-intake, workflow-runner, notify (renamed `msg-team`, D8) |
| `guardrails/` (D1) | registry (stays), integration (folder `_integration` becomes `guardrails/integration`), devtools, markdown-checks |
| `libs/` | unchanged: the 17 libs there today plus the libs Part A creates |
| `standards/` | `new-new/CONVENTIONS.md` becomes `standards/CONVENTIONS.md`; `new-new/README.md`'s content is folded into the root README's inventory |

That is every registered module. After Task C11 these top-level folders hold no tracked file: `new-new/`, `new stuff/`, `utilities/`, `reports/`, `lineage graph/`, `evidence-fetchers/`, `llmkit/`, `finkit/`, `xlkit/`, `devtools/`, `claude-hooks/`.

### Task C1: The move tool sees every file that names a path

**Files:**
- Modify: `guardrails/registry/move_module.py`, `guardrails/registry/path_lint.py`
- Test: `guardrails/registry/tests/test_move_module.py`, `guardrails/registry/tests/test_path_lint.py`

**Interfaces:**
- Produces: `move_module.py`'s text search also reads `.gitattributes`, `.gitignore`, and `*.tsv`, `*.js`, `*.txt` files, and also reports the URL-encoded form of the old path (a space written `%20`).
- Produces: `path_lint.py` reports, as findings, each `.gitattributes` line and each `.gitignore` line that names a literal path (no `*`, `?` or `[`) under which no tracked file and no file on disk exists. Finding text: `<file>:<line>: names '<path>', which does not exist`.

- [ ] **Step 1: Write the failing tests.**
  - `test_search_reads_gitattributes_and_gitignore`: a temp repo whose `.gitattributes` holds `"old dir/a.csv" -text` and whose `.gitignore` holds `old dir/secrets.json`; moving `old dir` reports both lines.
  - `test_search_reads_tsv_js_txt`.
  - `test_search_reports_url_encoded_path`: a README linking `old%20dir/README.md` is reported.
  - `test_attribute_and_ignore_paths_exist`: a `.gitattributes` line naming a missing path is a finding; a line with a glob is not; a `.gitignore` line naming an untracked file that exists on disk is not; one naming a path with no file is.
  - `test_the_repository_has_no_stale_attribute_or_ignore_path`: path-lint over the real root has no such finding.
- [ ] **Step 2: Run and see them fail.** `(cd guardrails/registry && python3 -B -m unittest tests.test_move_module tests.test_path_lint -v)`.
- [ ] **Step 3: Implement both.** If the real root has a stale line today, the report lists it and the line is corrected in this commit.
- [ ] **Step 4: Run** the registry suite on both interpreters and `python3 -B check_all.py --only registry path-lint`. Expected: pass.
- [ ] **Step 5: Commit** `move(tooling): the move tool and path-lint read .gitattributes, .gitignore, tsv, js and txt`.

### Task C2: Tests stop reaching siblings by path

**Files:**
- Modify: `new-new/deploy-promote/tests/test_deploy_promote.py` (:923-926, :962-968), `guardrails/registry/tests/test_check_all.py` (:507), `utilities/tests/test_utilities.py` (:19, :22-23), `new-new/_integration/tests/test_packs.py` (:11), `new-new/_integration/tests/test_seam_privacy_manifests.py` (:138)
- Create: `new-new/_integration/tests/test_no_sibling_paths.py`

**Interfaces:**
- Produces: each listed line finds the other module with `resolve("<name>")` (or the registry root for `packs/`), as the neighbouring tests in the same files already do.

- [ ] **Step 1: Write the failing test** `test_no_expected_failure_test_reaches_a_sibling_by_path`: over every registered module's `tests/*.py`, parse each function decorated `expectedFailure`; fail, naming file and line, when its body holds a string literal that starts with a current top-level folder name followed by `/`, or builds a path from `parents[<n>]` joined with such a literal. Add `test_no_test_copies_integration_by_path` for the `REPO_ROOT / "new-new" / "_integration"` form.
- [ ] **Step 2: Run and see it fail,** naming the two deploy-promote tests if they are still expected failures (known-defects atoms DP-07 and DP-08 may have closed them; a closed one is an ordinary test, which this check does not cover, but its lines are still changed in Step 3).
- [ ] **Step 3: Change the listed lines.** Each of the two deploy-promote tests (`RecheckT11Test.test_f2_unterminated_ledger_is_not_certified_as_recorded` and `test_a_ledger_rotated_while_the_record_is_written_still_counts_as_recorded`) keeps the state it has at the start of this task. One that is still an expected failure must still fail for its own reason: run it once with the decorator removed and record the exception in the report (it must be the assertion the docstring describes, not FileNotFoundError). One that already passes must still pass.
- [ ] **Step 4: Run** the suites of deploy-promote, registry, utilities and integration on both interpreters. Expected: pass, same counts as before.
- [ ] **Step 5: Commit** `move(tests): find sibling modules through the registry, not by path`.

### Tasks C3 to C11: one destination folder each

Each task moves the modules of one row of the table above. The steps are the same for all nine; the brief for each is this block plus its row.

| Task | Destination | Notes specific to the task |
|---|---|---|
| C3 | `guardrails/` | `integration` first: `move_module.py integration --to guardrails --as integration`. Its tests assume two levels below the root (`HERE.parents[2]`); the depth is unchanged. Then devtools, markdown-checks. `check_all.py` reaches all three by name. |
| C4 | `ai/` | llmkit keeps its folder name (`ai/llmkit`): agent-loop and rag-lite put its parent on `sys.path` through `resolve`. README test commands for llmkit change from `-t .` to `-t ai`. |
| C5 | `data/` | `move_module.py lineage --to data --as lineage` removes the space. `.gitattributes` has five `"lineage graph/…"` lines and `.gitignore` five; README links it as `lineage%20graph`. `read-tabular` leaves `utilities/`. |
| C6 | `finance/` | finkit and xlkit keep their folder names; README test commands change `-t .` to `-t finance`. `.gitattributes` names `finkit/tests/fixtures/dis-20251227.htm.gz`. |
| C7 | `governance/` | claude-hooks moves with its two nested modules; `.gitignore` has three `claude-hooks/…` lines; `claude-hooks/README.md` install commands name the folder. `column-classify` leaves `new stuff/`. |
| C8 | `delivery/` | deploy-promote's tests were fixed in C2. |
| C9 | `reporting/` | `move_module.py finance --to reporting --as finance-report`, then `--rename finance-report` (D4). `ci-profiles.json` has three `cd reports/…` strings: change them and run `ci_matrix.py --write`. `.gitattributes` names two `reports/…` files; `.gitignore` names `reports/report-registry/server/reports.json`. `report-pin` and `knowledge-pack` leave `new stuff/`. `utilities` (the remainder) moves last in this task, after C5, C10 and C11 have taken its nested modules: C9 runs after them. |
| C10 | `scaffolding/` | project-forge's templates and recipes name modules, not paths. `glue-job-scaffold` leaves `utilities/` (`.gitattributes` names `utilities/glue-job-scaffold/deploy_glue_jobs.py`). |
| C11 | `integrations/` | `ci-profiles.json` has five `cd evidence-fetchers` strings: change and regenerate. `.gitignore` names `evidence-fetchers/…`. `move_module.py notify --rename msg-team` (D8) after its move. `github-issues` leaves `utilities/`. |

Order: C3, C4, C5, C6, C7, C8, C10, C11, C9.

- [ ] **Step 1: Record the before state.** For each module in the row: `python3 -B devtools/run_tests.py "<path>/tests" -q --audit-dir "$(mktemp -d)" -t <top>` on python3.14, and keep the `Ran N tests` and skip counts (the command's own location changes after C3; use the registry path of `devtools`).
- [ ] **Step 2: Preview, then move.** For each module: `python3 -B guardrails/registry/move_module.py <name> --to <destination>` and read what it reports; then the same with `--apply`. Renames and `--as` forms are in the notes column.
- [ ] **Step 3: Regenerate and fix what the tool reported.** `python3 -B guardrails/registry/build_registry.py --write`. Fix every reported mention that is a live reference: `.gitattributes`, `.gitignore`, `ci-profiles.json` run strings (then `ci_matrix.py --write`), README and module README commands, markdown links. A mention in a dated plan or review under `docs/` is history and is left; the report lists how many were left.
- [ ] **Step 4: Check.** `python3 -B check_all.py --only registry path-lint links` exits 0 (run it from a checkout with no `.superpowers/` notes, or read past findings under `.superpowers/`). `python3 -B guardrails/registry/ci_matrix.py --check` exits 0. Each moved module's suite on python3.9 and python3.14: the same `Ran N` and skip counts as Step 1. The integration module's tests pass. `git status` shows renames only, plus the files Step 3 edited: `git diff --cached -M --stat` shows no moved file with content changes beyond those edits.
- [ ] **Step 5: Commit** `move(<destination>): <n> modules`, push, and wait for CI. Expected: all five jobs green. A job that is red because of the move is fixed before the next task.

### Task C12: The old folders are gone and the documents say where things are

**Files:**
- Modify: `README.md`, `NEW-MODULES-ANALYSIS.md`, `next-steps_analysis.md`, `standards/MOVING-AND-RENAMING-MODULES.md`, `requirements.txt` (comments), `.gitignore`
- Move: `new-new/CONVENTIONS.md` to `standards/CONVENTIONS.md`
- Create: `guardrails/integration/tests/test_readme_commands.py`

- [ ] **Step 1: Write the failing tests.**
  - `test_old_folders_are_empty`: `git ls-files` has no path under `new-new/`, `new stuff/`, `new-v3/`, `utilities/`, `reports/`, `lineage graph/`, `evidence-fetchers/`, `llmkit/`, `finkit/`, `xlkit/`, `devtools/`, `claude-hooks/`.
  - `test_readme_commands_name_existing_paths`: every path-shaped argument in a fenced `sh` block of the root README and of each module README (`-s <path>`, `cd <path>`, `python3 -B <path>.py`) exists.
  - `test_every_module_is_two_levels_deep_at_most` and `test_every_top_folder_is_a_layout_name` (the twelve names minus `examples`, plus `guardrails` and `packs`).
- [ ] **Step 2: Run and see them fail** on `new-new/CONVENTIONS.md`, `new-new/README.md` and the README commands.
- [ ] **Step 3: Make the changes.** `git mv` CONVENTIONS; fold `new-new/README.md` into the root README's inventory and remove it; the root README gets one section, "Layout", with the table of this plan in one line per folder; NEW-MODULES-ANALYSIS.md gets a dated note at the top saying its "Placement" destinations were superseded on 2026-12-30 and by what; the analysis's "Architecture and distribution" section gets `*Done in <sha> (consolidation plan Part C).*`; the moving standard's examples use current folders.
- [ ] **Step 4: Run** the scoped checks and the new tests on both interpreters. Expected: pass.
- [ ] **Step 5: Commit** `move: remove the old folders; documents name the new layout`, push, CI green.

### Task C13: Aliases, the library, and the done test

- [ ] **Step 1:** `python3 -B check_all.py --only registry path-lint links`. Expected: exit 0. This, with Task A26 Step 1, is the done test.
- [ ] **Step 2:** For `finance-report` and `msg-team`: `git grep` shows nothing resolves through the old name; remove the alias from each `module.json`; `build_registry.py --write`; the two modules' suites and the integration tests pass. Commit `move: remove the aliases of the two renamed modules`.
- [ ] **Step 3:** A librarian is given the old-to-new path table of this plan and asked to update the pattern library's source paths and re-pin its source notes for this repository. The controller reports the librarian's count of files changed and anything it could not map.
- [ ] **Step 4 (needs Malik):** the 28 worktrees and their branches predate the moves; any that is still wanted must be rebased by hand. The controller lists them and removes none.
