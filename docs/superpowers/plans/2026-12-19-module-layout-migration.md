# Module Layout Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move every folder in the repo into `libs/`, `tools/`, `guardrails/`, `delivery/`, `scaffolding/` and `standards/` without any module silently losing a dependency, and ship scaffolding as an exportable flatpack.

**Architecture:** The plan runs in four parts.
- **Part A** first commits `registry.json`, the one place that records where each module lives, then the script that keeps it up to date, then a name resolver, a path lint and a whole-repo check.
- **Part B** switches every cross-module reference to resolve by name.
- **Part C** then moves folders. A move is a `git mv` plus a registry rebuild, so nothing else changes.
- **Part D** adds `forge pack` and per-module contribution tests.

Each part leaves the repo green and is mergeable on its own.

**Order of the whole effort (decided 2026-12-19):**
1. Fix the known defects on `fix/known-defects` and merge.
2. Run Parts A and B of this plan.
3. Do the folds. Their modules depend on each other by name, so they need `resolve()`. New modules such as `column-actions`, `data-classes`, `pricing` and `spend` are created directly in their final folders. The folds plan is `2026-12-25-folds.md`, written against Part A's interfaces; its tasks 21 and 25–32 need consolidation libs.
   The capability consolidation (`2026-12-25-capability-consolidation.md`, decided 2026-12-25) runs in this step too: it turns `new-v3/capabilities/` into `libs/ground-rules` plus 25 mechanism libs, created directly in `libs/`, and leaves six fold tasks (F1–F6) for the folds plan.
4. Run Part C.
5. Run Part D, with Task 13 generalised from one scaffolding flatpack to any pack defined in `packs/<name>.json`: privacy, AI and scaffolding.

**Tech Stack:** Python 3.9+ standard library only (registry tooling, forge, run_all); `unittest`; `devtools/run_tests.py`; git.

**Spec:** `NEW-MODULES-ANALYSIS.md`, sections "Structure", "Finding things by name", "Refactoring queue" and "Known defects", at commit 2092f37 on branch `docs/new-modules-analysis`. Merge that branch into master before starting, and work on a new branch `refactor/module-layout` off master.

## Global Constraints

- All new tooling is standard-library Python 3.9+. Exit codes: 0 clean, 1 finding or drift, 2 bad input or config (`new-new/CONVENTIONS.md`).
- Lookup is by module, not by file. The registry lists modules (folders with a `module.json`) and the files each module's manifest exports, and nothing else.
- `registry.json` is generated and never hand-edited. It is refreshed on commit and verified in CI.
- An unknown module name is an error. A dependency is optional only when the manifest declares it optional, and when an optional dependency is missing the resolver prints exactly one warning naming what runs instead.
- No helper file may shadow a standard-library module name (`CONVENTIONS.md`).
- Folders go at most two levels deep under each top-level folder (`tools/data/`, never `tools/data/quality/`).
- Scaffolding parts stay in their module's folder (decided 2026-12-19).
- The flatpack is an output: it is never edited and never committed, and it records the source commit it came from.
- Never run a real vendor CLI (`aws`, `az`, `gcloud`, `gh`, `terraform`, `kubectl`) in tests.
- Pattern-library updates go through a librarian agent, never by hand.
- No code fixes beyond the ones listed here. The defects in "Known defects" and the folds (report-contract into report-registry, masking-engine consolidation, llm-client under llmkit) are in `2026-12-25-folds.md`.

## Review Focus

1. **A seam or sibling test skips after a move instead of failing.** 24 `skipUnless`/`skipIf` guards in `new-new/_integration/tests` skip when a path is missing, and that is how today's stale paths hid. Expected: a missing required module fails the run. Pinned by Task 6 (`test_missing_required_module_fails_not_skips`) and Task 4 (`--fail-on-skip`).
2. **A module name appears twice** (for example two `notify` manifests, or `sql-scope-guard` in both old locations). Expected: the registry build exits 2 and names both paths. Pinned by Task 1 (`test_duplicate_name_is_rejected_with_both_paths`).
3. **A cross-module path written as a plain string** (`"../../Gates and Hooks/..."`, `KIT / "redact"`), which no registry change can fix. Expected: the path lint flags it. Pinned by Task 3 (`test_string_path_into_another_module_is_flagged`).
4. **`registry.json` committed stale**, because a hook was skipped or a branch merged. Expected: `check_all.py` fails with a one-line diff summary. Pinned by Task 1 (`test_check_mode_reports_stale_registry`).
5. **The flatpack works in the repo but not outside it.** Expected: the pack is tested from a temp directory with no repo above it. Pinned by Task 13 (`test_pack_runs_outside_repo`).

---

## Part A: Registry, update script, resolver, lint, whole-repo check

### Task 0: The registry file. Every later move is recorded here, once.

The registry is the single place a module's location lives. This task fixes its format and commits the first one. Task 1's script must then reproduce it byte for byte.

**Files:**
- Create: `guardrails/registry/FORMAT.md`, which specifies the format below.
- Create: `guardrails/registry/module.json` (name `registry`).
- Create a `module.json` for each folder that other code reaches into today, plus each top-level library:
  - `llmkit/`, `finkit/`, `xlkit/`, `devtools/`
  - `claude-hooks/` (exports `guard`, `gate`)
  - `claude-hooks/kit/sql-and-write-gates/` (name `sql-and-write-gates`, export `sql_guardrail`)
  - `claude-hooks/kit/secrets-scan/` (name `secrets-scan`, export `secrets_scan`)
  - `lineage graph/` (name `lineage`, export `build_lineage`)
  - `lineage graph/catalog-harvest/`
  - `reports/reference-compare/`, `reports/report-profile/`, `reports/report-registry/`, `reports/root-cause/`, `reports/finance/`, `reports/md2docx/`
  - `evidence-fetchers/`
  - `utilities/github-issues/`, `utilities/read-tabular/`, `utilities/markdown-checks/`, `utilities/glue-job-scaffold/`
  - each `new stuff/<module>/`
- Modify: every `new-new/*/module.json` whose code loads a sibling, to declare `depends_on` or `optional_depends_on`. The known edges are:
  - webhook-intake → workflow-runner
  - workflow-runner, rag-lite and injection-pack → llm-client
  - llm-eval → llm-client, structured-output, prompt-registry
  - llm-client and agent-loop → llm-audit
  - deploy-promote → change-window, deploy-evidence
  - artifact-attest → supply-chain-check
  - agent-loop, dq-assert and recon → sql-and-write-gates (optional)
  - git-hooks → secrets-scan (optional)
  - claude-project-bootstrap → claude-hooks

  Then grep for the rest: `HERE.parent`, `parents[`, `"../`.
- Create: `new stuff/sql-scope-guard/.registry-ignore`. That module is superseded and deleted by folds Task 12, not Task 8; until then it must not register a duplicate.
- Create: `registry.json` at the repo root.

**Interfaces:**
- Produces the `registry.json` format: `{"version": 1, "modules": {name: {"path": str, "exports": {key: str}, "depends_on": [str], "optional_depends_on": [str]}}}`.
  - Paths are POSIX and relative to the repo root, export paths are relative to the module, and keys are sorted.
  - It contains no timestamp, and is indented with 2 spaces and ends with a newline.
- The manifest fields it is built from, in each `module.json`:
  - `name` (required);
  - `exports` (optional; maps a key to a path relative to the module);
  - `depends_on` and `optional_depends_on` (optional; lists of names).

- [ ] **Step 1:** Write `FORMAT.md`: the format above, the manifest fields, the rule that the file is generated and never hand-edited after this task, and the folders that are skipped (`.git`, `out`, `node_modules`, `__pycache__`, and any folder holding a `.registry-ignore` file).
- [ ] **Step 2:** Add the manifests and the dependency declarations listed under Files.
- [ ] **Step 3:** Write `registry.json` from the manifests. A one-off, uncommitted command is fine; this file is the expected output that Task 1 must reproduce. Check by hand that every dependency edge listed above is present and that no name appears twice. Expected: 70 or more modules.
- [ ] **Step 4:** Commit with the message `registry: format, module manifests and the first registry.json`.

### Task 1: The script that updates the registry

**Files:**
- Create: `guardrails/registry/build_registry.py`
- Test: `guardrails/registry/tests/test_build_registry.py`

**Interfaces:**
- Produces:
  - `build(root: Path) -> dict`. It returns `{"version": 1, "modules": {name: {"path": str, "exports": {key: str}, "depends_on": [str], "optional_depends_on": [str]}}}`. Paths are POSIX and relative to `root`, keys are sorted, and there is no timestamp, so the output is byte-stable.
  - `write(root: Path) -> bool` writes `root/registry.json` and returns True if the content changed.
  - CLI: `python build_registry.py [--root DIR] [--check | --write]`. `--check` exits 1 when the committed file differs from a fresh build, printing the added, removed and changed module names. Exit 2 means a duplicate name, an export pointing at a missing file, or a dependency on an unknown name.
- Consumes: the format and manifest fields from Task 0, and the skip rules in `FORMAT.md`. The scan is recursive from the root.

- [ ] **Step 1:** Write the failing tests:
  - `test_reproduces_committed_registry`: `build(<repo root>)` serialised exactly as `write` does equals the bytes of the committed `registry.json` from Task 0.

  The remaining tests each build a temp tree of `module.json` files:
  - `test_lists_every_manifest_recursively`: modules at depths 1 and 3 both appear, with correct relative paths.
  - `test_duplicate_name_is_rejected_with_both_paths`: two manifests named `notify`. `build` raises `RegistryError`, and the message contains both paths. The CLI exits 2.
  - `test_export_to_missing_file_is_rejected`
  - `test_unknown_dependency_is_rejected`
  - `test_output_is_byte_stable`: two builds give identical bytes.
  - `test_check_mode_reports_stale_registry`: write, then add a module. `--check` exits 1 and stdout contains `added: <name>`.
  - `test_ignored_folders_are_skipped`: a manifest under `out/` is not listed.
- [ ] **Step 2:** Run `python3 -B -m unittest discover -s guardrails/registry/tests`. Expected: FAIL, because the module does not exist yet.
- [ ] **Step 3:** Implement `build`, `write`, `RegistryError(ValueError)` and the CLI in `build_registry.py`.
- [ ] **Step 4:** Run the tests again. Expected: all pass.
- [ ] **Step 5:** Commit with the message `registry: the script that updates registry.json, with check mode`.

### Task 2: Baseline

Tasks 0 and 1 only added files, so a baseline taken now still describes the code as it was. The git-hooks `pwd -P` fix and the move of `RESULTS.md` to `out/` are done by Task 14 of the known-defects plan, so the baseline expects 0 git-hooks failures.

**Files:**
- Create: `docs/superpowers/plans/baseline-2026-12-19.md`.

- [ ] **Step 1:** Run every suite listed in the top-level README "Tests" section, and `python3 -B new-new/_integration/run_all.py`. Record pass, skip and fail counts per suite in `baseline-2026-12-19.md`. Expected: git-hooks shows 0 failures, and the integration run shows 2 skips (`test_kit_scans`, `test_seam_dag_lineage`).
- [ ] **Step 2:** Commit with the message `baseline: record suite counts`.

### Task 3: Resolver and path lint

**Files:**
- Create: `guardrails/registry/_kitpath.py`. This is the canonical copy; Task 5 copies it into modules.
- Create: `guardrails/registry/path_lint.py`
- Test: `guardrails/registry/tests/test_kitpath.py` and `guardrails/registry/tests/test_path_lint.py`

**Interfaces:**
- Produces:
  - `resolve(name: str, export: Optional[str] = None, *, start: Path, optional: bool = False, fallback: str = "") -> Optional[Path]`. It walks up from `start` to the first `registry.json` and returns the module folder, or the export file if `export` is given.
    - An unknown name, a missing `registry.json` or a missing export raises `LookupError`, unless `optional=True`.
    - With `optional=True`, it prints exactly one line to stderr, `note: optional module '<name>' not found; <fallback>`, and returns None.
    - Standard library only.
  - `lint(root: Path, registry: dict) -> List[Finding]`, where `Finding(path: str, line: int, text: str, reason: str)`.
  - CLI: `python path_lint.py [--root DIR]`. Exit 1 on any finding.
- Lint rules: in `.py`, `.sh`, `.ps1` and `.js` files inside a registered module, flag:
  - (a) a string literal containing `../` that climbs out of the module folder;
  - (b) `.parent` or `parents[N]` chains, or `KIT /`, `ROOT /` or `HERE.parent /`, that join a name belonging to a different registered module or a top-level folder;
  - (c) literal old-layout folder names: `Gates and Hooks`, `Lineage/`, `Reports/`, `Utilities/`, `Investigation Tools`.

  The rules ignore `_kitpath.py` itself and `registry.json`.

- [ ] **Step 1:** Write the failing tests:
  - `test_resolves_module_and_export_from_nested_start`
  - `test_unknown_name_raises_lookup_error`
  - `test_optional_missing_warns_once_and_returns_none`: capture stderr and assert exactly one `note:` line.
  - `test_no_registry_above_start_raises`
  - `test_string_path_into_another_module_is_flagged`: the strings `"../../Gates and Hooks/x.py"` and `KIT / "redact"` are both flagged.
  - `test_path_inside_own_module_is_allowed`: `HERE / "templates"` and `HERE.parent / "tests"` within the module are allowed.
  - `test_old_layout_name_is_flagged`
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement `_kitpath.resolve` and `path_lint.lint` with its CLI.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Run `python3 guardrails/registry/path_lint.py` on the repo. Expected: exit 1. Save the finding list to `out/path-lint-baseline.txt`; it is the worklist for Part B.
- [ ] **Step 6:** Commit with the message `registry: name resolver and cross-module path lint`.

### Task 4: Whole-repo check and pre-commit hook

**Files:**
- Create: `check_all.py` at the repo root (ROADMAP 6).
- Create: `.githooks/pre-commit` and `.githooks/README.md`.
- Test: `guardrails/registry/tests/test_check_all.py`

**Interfaces:**
- Produces `check_all.py [--fail-on-skip] [--only NAME ...]`. In order, it runs:
  1. `build_registry.py --check`
  2. `path_lint.py`
  3. `utilities/markdown-checks/check-body-links.py` over the repo. After Part C it is resolved through the registry as `markdown-checks`.
  4. Every registered module that has a `tests/` folder, through `devtools/run_tests.py --fail-on-resource-warning`.
  5. `run_all.py`

  It prints one summary table and exits 1 if any step fails, or with `--fail-on-skip` if any test was skipped.
- The pre-commit hook runs `build_registry.py --write` and `git add registry.json`, then `path_lint.py`. Install it with `git config core.hooksPath .githooks`; `.githooks/README.md` says so.

- [ ] **Step 1:** Write the failing tests:
  - `test_stale_registry_fails_check_all`
  - `test_skip_counts_as_failure_with_flag`: a temp module whose test calls `self.skipTest` makes `--fail-on-skip` exit 1.
- [ ] **Step 2:** Implement, then run the tests. Expected: PASS.
- [ ] **Step 3:** Run `python3 check_all.py`. Expected: exit 1, with path-lint findings only. Every suite count matches the baseline from Task 2.
- [ ] **Step 4:** Commit with the message `check_all: one command for the whole repo; pre-commit registry refresh`.

## Part B: Switch every reference to resolve by name

### Task 5: Module code resolves siblings through the registry

**Files:**
- Copy: `guardrails/registry/_kitpath.py` into each module that loads another module, as listed in `out/path-lint-baseline.txt`. Known files:
  - `agent-loop/agent_loop.py` and `agent-loop/tools/sql_read.py`
  - `artifact-attest/attest.py`
  - `deploy-promote/deploy_promote.py`, function `sibling()` at line 257
  - `injection-pack/injection_pack.py`
  - `llm-client/llm_client.py` and its adapters
  - `llm-eval/llm_eval.py`
  - `rag-lite/rag_lite.py`
  - `tenant-isolation/*`
  - `webhook-intake/webhook_intake.py`, around line 560
  - `workflow-runner/workflow_runner.py`, lines 413 and 430
  - `dq-assert/dq_assert.py:56` and `recon/recon.py:59`
  - `git-hooks/hook_runner.py:43`
  - `claude-project-bootstrap/claude_project_bootstrap.py:57`
  - `env-doctor/env_doctor.py:24`
  - `config-contract/config_contract.py`
  - in `new stuff/`: `column-classify`, `sql-scope-guard`
- Modify: `new-new/_integration/golden-drift.json`. Add group `kitpath` with canonical `guardrails/registry/_kitpath.py`, listing every copy.
- Note: the `read-classified` drift group is removed again by folds Task 5. Add `llmkit/_kitpath.py` and the fold libs' `_kitpath.py` copies to the `kitpath` group as they appear.
- Modify: `new-new/_integration/golden-drift.json`. Add the deferred group `read-classified`: `read_classified` in `new-new/recon/recon.py` duplicates the one in `reports/reference-compare/reference_compare.py`; register both (function-level, so either extract it to a shared copied file or add a function-scoped check).
- Modify: `new-new/golden-run/golden_run.py`'s drift check so that group paths can be registry names (`<module>:<relative file>`), not just `../` paths. Then convert the three existing groups.

**Interfaces:**
- Consumes: `resolve(...)` from Task 3.
- Each module's existing fallback stays. Only the lookup changes.
  - A dependency declared optional calls `resolve(name, export, start=HERE, optional=True, fallback="<what runs instead>")`.
  - A required dependency calls `resolve` without `optional` and lets `LookupError` exit with code 2.

- [ ] **Step 1:** For each file, write or extend one test in that module's `tests/` that runs it with the dependency present and asserts the dependency's code path ran. For example, `dq-assert` with sqlglot available must report that the guardrail was used. This proves the stale-path bug is gone: each of these tests FAILS today.
- [ ] **Step 2:** Run each module's suite. Expected: the new tests fail.
- [ ] **Step 3:** Replace the path lookups with `resolve`.
- [ ] **Step 4:** Run `python3 check_all.py`. Expected: those modules are clean in the path lint, the new tests pass, and the drift check passes with the `kitpath` group.
- [ ] **Step 5:** Commit with the message `modules resolve siblings by name; stale Gates and Hooks paths gone`.

### Task 6: forge, run_all and the seam tests resolve by name

**Files:**
- Modify: `new-new/project-forge/forge.py`.
  - `discover(toolkit: Path)` at line 150 becomes `discover(registry_path: Path) -> Tuple[Dict[str, Module], List[Tuple[str, List[str]]]]`. It reads `registry.json` and loads each listed module's `module.json`.
  - `--toolkit` (line 739) is replaced by `--registry`. By default it walks up from `HERE`.
- Modify: `new-new/_integration/run_all.py`.
  - `discover(only)` at line 52 iterates the registry instead of `KIT.iterdir()`.
  - `KIT / "golden-run"` at line 196 resolves `golden-run`.
- Modify: all 12 `new-new/_integration/tests/test_*.py`.
  - Replace `KIT / "<module>"` with `resolve("<module>", start=HERE)`.
  - Remove each `skipUnless(<path>.is_file())` that guarded a module. Keep skips for missing third-party packages (sqlglot, openpyxl).
- Modify: `new-new/_integration/tests/test_manifests.py` so it reads the manifest list from the registry.
- Test: `new-new/_integration/tests/test_registry_seams.py`

- [ ] **Step 1:** Write the failing tests:
  - `test_missing_required_module_fails_not_skips`: point a seam test at a registry copy without `redact`. The test errors with `LookupError` rather than skipping.
  - `test_forge_lists_modules_at_any_depth`: a temp registry with a module under `tools/data/x` appears in `forge.py list`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement the changes listed above.
- [ ] **Step 4:** Run `python3 check_all.py --fail-on-skip`. Expected: exit 0. The path lint is clean, and the integration run has 0 module skips; `test_kit_scans` and `test_seam_dag_lineage` now run. Suite counts are at least the baseline.
- [ ] **Step 5:** Commit with the message `forge and integration tests find modules by name; module skips become failures`.

### Task 7: Rename and move tool, and the written procedure

**Files:**
- Create: `guardrails/registry/move_module.py`
- Create: `standards/MOVING-AND-RENAMING-MODULES.md`. This is the procedure from "Refactoring queue" in the spec.
- Test: `guardrails/registry/tests/test_move_module.py`

**Interfaces:**
- Produces `move_module.py <name> (--to DIR | --rename NEW) [--apply]`. It previews by default. With `--apply` it does the following:
  - On a move: `git mv` the folder.
  - On a rename: change `name` in `module.json`, and add `"aliases": ["<old>"]` there. The registry builder lists an alias as resolving to the same module, and `resolve` prints `note: '<old>' is a deprecated name for '<new>'`.
  - Then it rebuilds the registry and runs the path lint.
  - Finally it prints every remaining plain-text occurrence of the old path or name in `*.md`, `*.json`, `*.yml`, `*.yaml`, `*.py`, `*.sh` and `*.ps1`. That is step 4 of the procedure.
  - It exits 1 if the lint or the text search finds anything.
- Modify: `guardrails/registry/build_registry.py`, `_kitpath.py` and `FORMAT.md` to support `aliases`. Add tests for both: `test_alias_resolves_with_deprecation_note` and `test_alias_colliding_with_a_name_is_rejected`.

- [ ] **Step 1:** Write the failing tests:
  - `test_move_updates_registry_only`: after a move, `registry.json` differs only in that module's `path`.
  - `test_rename_keeps_old_name_as_alias`
  - `test_leftover_text_reference_is_reported`: a README naming the old path makes it exit 1, and the output lists that file.
  - `test_preview_changes_nothing`
- [ ] **Step 2:** Implement, then run the tests. Expected: PASS.
- [ ] **Step 3:** Run `python3 check_all.py --fail-on-skip`. Expected: exit 0.
- [ ] **Step 4:** Commit with the message `move_module: move or rename a module without drift; written procedure`.

## Part C: The moves

Before running Part C, apply the Part C and Part D items in "Changes to other plans" of `2026-12-25-folds.md` (Tasks 8, 10, 11, 12, 13 and 14 shrink because the folds already did that work).

Every task in Part C follows the same steps:
1. Run `move_module.py <name> --to <dest> --apply` for each module in the task.
2. Fix every text reference it reports.
3. Update each moved module's README test command.
4. Run `python3 check_all.py --fail-on-skip`. Expected: exit 0, with suite counts unchanged from the previous task.
5. Commit with one commit per task.

Destinations follow the spec's "Placement" list. Each task below names only its moves and anything specific to it.

### Task 8: guardrails/

- Move `claude-hooks/` to `guardrails/claude/`.
- Note: the `sql-scope-guard-tenant` move, its three-level exception and its `settings.example.json` step are done by folds Task 12, as `sql_scope_guard.py` inside sql-and-write-gates. The delete of `new stuff/sql-scope-guard/` is also done.
- Move `new-new/sql-scope-guard-tenant/` to `guardrails/claude/kit/sql-and-write-gates/sql-scope-guard-tenant/`.
  - That is three levels deep. It is allowed because it nests inside a moved module, but record the exception in `standards/` as part of this task.
  - Also add its entry to `guardrails/claude/kit/settings.example.json`, next to the `sql_guardrail.py` entry.
- Move `new-new/git-hooks/` to `guardrails/git/`.
- Move `pipeline-lint`, `policy-check`, `sql-lint`, `supply-chain-check`, `contract-check`, `naming-tagging` and `drift-watch` to `guardrails/ci/<name>/`.
- Delete `new stuff/sql-scope-guard/` (superseded) and its `.registry-ignore`.
- Commit with the message `move guardrails into guardrails/`.

### Task 9: delivery/

- Move `ci-entrypoint`, `change-detect`, `release-version`, `artifact-attest`, `deploy-promote`, `deploy-evidence`, `smoke-probe` and `change-window` to `delivery/<name>/`.
- Commit with the message `move delivery modules into delivery/`.

### Task 10: tools/

Before moving, add a smoke test to each `new stuff/` module, since they have none and `run_all` counts "no tests" as a failure.
- The test is `tests/test_<module>.py::test_help_and_example_run`. It asserts that `--help` exits 0 and that running the module's example config exits 0 or 1, never 2.
- Do not test the four known defects. They belong to the defects plan.

Moves:
- `tools/ai/`: agent-loop, llm-client, llm-eval, llm-audit, structured-output, prompt-registry, rag-lite, mcp-stdio, injection-pack, model-registry-drift.
- `tools/data/`: data-profile, schema-contract, dq-assert, recon, synth-data, api-pull, load-patterns, sql-migrate, backfill-plan, dag-spec, query-profile, catalog-diff, catalog-comments, `new stuff/kb-id`, `new stuff/knowledge-pack`, `utilities/read-tabular`.
- `tools/privacy/`: redact, sanitize, safe-extract, mask-clone, `new stuff/column-classify`, tenant-isolation.
- `tools/audit/`: access-review, segregation-check, access-policy-test, credential-rotation, egress-allowlist, restore-drill, `evidence-fetchers/` (as `tools/audit/evidence-fetchers/`).
- `tools/reports/`:
  - everything in `reports/`
  - `new stuff/report-pin`
  - handover-pack
  - `new stuff/report-contract` and `new stuff/param-template`, as siblings of report-registry; the fold is a later plan. Note: they no longer exist (folds Task 11), nor does `new-new/sql-scope-guard-tenant`; `column-actions`, `data-classes`, `pricing`, `spend`, `promptcache`, `sql-text` and `holder-lock` are already in `libs/`.
- `tools/lineage/`: the contents of `lineage graph/`. Its name becomes `lineage`.
- `tools/ops/`: notify (renamed to msg-team in Task 15), webhook-intake, workflow-runner, env-doctor, `utilities/github-issues`, `utilities/markdown-checks`, `utilities/mdtable`, `utilities/swatch`.

Commit one commit per subfolder, with the message `move <group> into tools/<group>/`.

### Task 11: scaffolding/ and standards/

- Move `project-forge`, `_integration`, repo-bootstrap, claude-project-bootstrap, service-skeleton, container-kit, tf-bootstrap, ci-oidc-federation, config-contract, feature-flags, secret-adapter, log-kit and adr-log to `scaffolding/<name>/`. `_integration` becomes `scaffolding/integration/`.
- Note: `devtools/templates/pull_request_template.md` and `CONTRIBUTING.md` are gone (folds Task 7), so only `test-map`, `seam-tests`, `missing-tests`, `README.md` and `ci/` move to `scaffolding/templates/`.
- Move `devtools/templates/` to `scaffolding/templates/`, and `devtools/skills/` to `scaffolding/claude/skills/`.
- Move `utilities/glue-job-scaffold/` to `scaffolding/glue-job-scaffold/`.
- Move `new-new/CONVENTIONS.md` to `standards/CONVENTIONS.md`, rewritten to cover the whole repo, with the module.json fields from Task 0 added.
- Create these standards documents:
  - `standards/PLACEMENT.md`: the tie-break rule and the two-level rule with its one exception.
  - `standards/ACTION-PINNING.md`: one `actions/checkout` version, and an owner allowlist that includes `astral-sh`. Update the kit workflows and the devtools templates to match, and run `pipeline-lint` over them in this task. Note: `standards/ACTION-PINNING.md` exists and the pins are already unified (folds Task 6); drop that update step.
- Commit with the message `move scaffolding and standards`.

### Task 12: libs/, and removing the old top-level folders

**Files:**
- Move `llmkit/`, `finkit/`, `xlkit/` and `devtools/` (what remains of it) to `libs/<name>/`.
- Note: llmkit no longer holds `pricing.py`, `promptcache.py`, `jsonschema_lite.py`, `anthropic_http.py` or `openai_compat.py`, and `libs/` already holds the fold libs.
- `libs/ground-rules` and the 25 mechanism libs from the capability consolidation are already in `libs/`; nothing of `new-v3/` is left to move.
- Modify:
  - the `requirements.txt` comments;
  - every README test command: `-t .` becomes `-t libs`, and `PYTHONPATH=libs`;
  - `check_all.py`'s library suite invocation.
- Delete the now-empty `new-new/`, `new stuff/`, `utilities/`, `reports/`, `lineage graph/` and `evidence-fetchers/`.
- Modify the top-level `README.md`:
  - the table becomes one row per top-level folder;
  - the Tests section becomes `python3 check_all.py`.
- Modify the "Structure" section of `NEW-MODULES-ANALYSIS.md` to say the move is done and at which commit.

- [ ] **Step 1:** Run `python3 -c "import sys; sys.path.insert(0,'libs'); import llmkit, finkit, xlkit, devtools"`. Expected: no error.
- [ ] **Step 2:** Run `python3 check_all.py --fail-on-skip`. Expected: exit 0, with suite counts at least the baseline.
- [ ] **Step 3:** Run `git ls-files | grep -E '^(new-new|new stuff|utilities|reports|lineage graph|evidence-fetchers)/'`. Expected: no output.
- [ ] **Step 4:** Commit with the message `move libraries into libs/; remove old top-level folders`.

## Part D: The exported flatpack and contribution tests

### Task 13: `forge pack`

Note: `packs/privacy.json` and `packs/ai.json` exist. `pack` reuses `forge.closure` from folds Task 1.

**Files:**
- Modify: `scaffolding/project-forge/forge.py`. Add the subcommand `pack --out DIR [--recipe NAME ...]`.
- Test: `scaffolding/project-forge/tests/test_pack.py`

**Interfaces:**
- Produces `pack(registry_path: Path, out: Path, recipes: List[str]) -> Path`. It copies into `out`:
  - `project-forge` and its recipes;
  - every module the chosen recipes name, plus their `depends_on` and `optional_depends_on`, transitively;
  - `_kitpath.py`.

  Then it writes a pack-local `registry.json` with flattened paths (`modules/<name>/`), and `PACK.json` containing `{"source_commit": <git rev-parse HEAD>, "dirty": bool, "recipes": [...], "modules": {name: sha256-of-folder}}`.
- It refuses to pack (exit 2) if the working tree has uncommitted changes under any packed module, unless `--allow-dirty` is given.

- [ ] **Step 1:** Write the failing tests:
  - `test_pack_runs_outside_repo`: pack into a temp directory with no repo above it, then run `python <pack>/project-forge/forge.py new --recipe api-python --name demo --out <tmp>/demo --apply --run-post`. Expected: exit 0.
  - `test_pack_records_source_commit`
  - `test_pack_includes_transitive_dependencies`: the `rag-app` recipe brings in llm-client and llm-audit.
  - `test_pack_refuses_dirty_tree`
- [ ] **Step 2:** Implement, then run the tests. Expected: PASS.
- [ ] **Step 3:** Commit with the message `forge pack: export scaffolding as a standalone flatpack`.

### Task 14: Per-module contribution tests

Note: the contribution test compares rendered files with `artifacts.generated_artifact.compare` (spec §5.3 F5).

**Files:**
- Modify: `scaffolding/integration/run_all.py`. Add a `contributions` phase.
- Test: `scaffolding/integration/tests/test_contributions.py`

**Interfaces:**
- For each module with `contributes`, the phase:
  1. Calls forge to render only that module into a temp project.
  2. Runs the module's `check` entrypoint on every contributed config, where the module has one.
  3. Runs its `post_steps`.
  4. Runs `pipeline-lint` over every contributed CI file.
  5. Reports per module, and exits 1 on any failure.

  `check_all.py` runs the same phase against the output of `forge pack`.

- [ ] **Step 1:** Write the failing test `test_contribution_drift_is_caught`. Corrupt a temp copy of one module's contributed config, so a key is renamed. Expected: the phase exits 1 and names that module.
- [ ] **Step 2:** Implement, then run `python3 check_all.py --fail-on-skip`. Expected: exit 0.
  - If a module's contributions fail today, record it in "Known defects" in `NEW-MODULES-ANALYSIS.md`, and mark that module `"contributions_known_broken": "<reason>"` in its `module.json`. The phase reports it as a known failure, not a pass.
- [ ] **Step 3:** Commit with the message `contribution tests guard scaffolding parts against drift`.

### Task 15: Close-out

- [ ] **Step 1:** Ask a librarian agent to update this repo's rows in the pattern library:
  - `components-resolved-by-name-through-a-generated-registry`: planned → adopted, citing `guardrails/registry/` at the Task 7 commit.
  - `standalone-bundle-exported-from-a-single-source`: planned → adopted, at the Task 13 commit.
  - `components-find-each-other-by-hard-coded-path` and `optional-sibling-at-a-stale-path-degrades-in-silence`: seen → countered, naming `path_lint.py` and `test_missing_required_module_fails_not_skips`.
  - `committed-results-file-stands-in-for-a-run`: seen → countered, at the known-defects Task 14 commit (`git-hooks: macOS-safe install; integration results are an output, not a committed file`), not this plan's Task 2.

  The librarian commits and pushes.
- [ ] **Step 2:** Rename `notify` with `move_module.py notify --rename msg-team` (name decided by Malik, 2026-12-25).
