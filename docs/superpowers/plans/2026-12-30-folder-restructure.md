# Folder Restructure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use verified-subagent-development to implement this plan, one atom at a time. Each atom is a task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every module except the shared libraries, `new-v3/` and the leftover `utilities/` scripts lives in a folder named for what it does, and `new-new/`, `new stuff/`, `reports/`, `lineage graph/`, `evidence-fetchers/`, `claude-hooks/`, `devtools/`, `llmkit/`, `finkit/`, `xlkit/` and `guardrails/` no longer exist at the top level.

**Architecture:** Seven small prerequisite atoms remove the things that would break when folders move. Then 90 move atoms, one module each, with `move_module.py`; two rename atoms; four closing atoms. Modules already find each other by registry name, so a move is `git mv`, a regenerated registry, and edits to the few lines that name the old path. Nothing else changes: no defect is fixed, no code is consolidated.

**Tech Stack:** Python 3.9+ standard library; the registry tooling (`move_module.py`, `build_registry.py`, `path_lint.py`, `ci_matrix.py`); the CI workflow.

**Spec:** `next-steps_analysis.md`, "Architecture and distribution"; `standards/MOVING-AND-RENAMING-MODULES.md` (the move procedure); Malik's decisions of 2026-12-30, below.

**Branch:** `refactor/layout`, cut from `ci/verification`. Nothing is merged to master by this plan.

## Decisions (Malik, 2026-12-30)

- "Make the smallest change or changes needed to get to the folder restructure." The known-defects pass, the new-v3 capability consolidation and the single money rule are not prerequisites and are not in this plan.
- The layout, with a one-line meaning per folder:

| Folder | What lives there |
|---|---|
| `ai/` | Calling models, agents, evaluation, audit |
| `data/` | Checking, profiling, loading and comparing data |
| `privacy/` | Finding, masking and separating personal or tenant data |
| `security/` | Access, policy, secrets and supply-chain checks |
| `guardrails/` | Hooks that stop a bad action as it happens |
| `delivery/` | Getting a change released: CI entry, promote, evidence, versioning |
| `testing/` | Tools for writing and running tests |
| `orchestration/` | Deciding what runs next, taking events in and telling people |
| `reporting/` | Producing documents for people, and collecting the facts they cite |
| `finance/` | Finance tools, kept apart so a set can grow there |
| `scaffolding/` | Parts that go into a new project |
| `libs/` | Shared code other modules import (unchanged) |
| `kit/` | This repository's own tooling: the registry, the whole-kit test runner, the link checker |
| `utilities/` | Small scripts with no common theme (what is left) |

- `xlkit` is general: `data/`. The reports stay together in `reporting/`; the finance report generator is renamed `finance-report` ("I expect to have many base reports in that folder"). `finkit` goes to `finance/`.
- There is no `integrations/` folder: `webhook-intake` and `notify` go to `orchestration/` (flat, no subfolder), `api-pull` to `data/`, `evidence-fetchers` to `reporting/`, `github-issues` stays in `utilities/`.
- The whole-kit test runner (module `integration`, folder `new-new/_integration`) is renamed `system_tests_runner` and goes to `kit/`.
- `new-v3/` is left alone.
- `check_all.py` stays at the repository root.

## Out

- `libs/` (17 modules), `new-v3/` (1 module), `utilities/` with `github-issues` inside it (2 modules), and the three nested modules that move with their parents (`secrets-scan` and `sql-and-write-gates` inside `claude-hooks`; `catalog-harvest` inside `lineage`). With the 90 moved modules that is all 113.
- Fixing anything. A defect found while moving is recorded and left.
- Removing the aliases the two renames leave (`finance`, `integration`): a later plan, after one release.
- The pattern library outside this repository, which cites this repository's paths: its rows record what was true at the commit they cite, so they are not rewritten. A librarian is told the old-to-new table at close-out and decides what, if anything, to add.

## Later (not in this plan; the running list)

- Standardize exit codes across the tools (Malik: "add a future task to standardize exit codes"); it covers the rag-app indexer's exit 2 reported as 1 and redact's bad-input case.
- Python files should be snake_case (Malik, 2026-12-30: "Python files SHOULD be snake case"). Today several are not (for example `check-body-links.py`), and module names are kebab-case; the task is to list every Python file and package folder that is not snake_case, decide the rule for module names, and rename with the move tool.
- The known-defects pass: `docs/superpowers/plans/2026-12-30-known-defects.md` (version 3, its last revision not yet verified by a second agent). Its briefs name today's paths and must be re-pathed after this plan.
- The new-v3 capability consolidation and the single money rule: `docs/superpowers/plans/2026-12-30-consolidation.md`, to be rewritten as atomized plans (two independent reviews are in `.superpowers/sdd/phase3-review-*.md`).
- The `notify` to `msg-team` rename decided on 2026-12-25 and never done.
- Removing the two aliases this plan leaves.
- `integration` and `integrations` no longer collide; the test runner's snake_case name is the only one among kebab-case module names until the naming task above settles the rule.

## Global Constraints

- **One module per move atom; one source file per prerequisite atom.** A move atom changes: the module's files by rename only; `registry.json` (regenerated); and the lines, in the files its Brief names, that spell the module's old path. Anything else stops the atom and is reported.
- **A move commit does not rewrite what it moves.** `git diff -M --stat` for the commit shows the module's files as renames at 100% similarity, except a file whose own text names its old path (listed in the report).
- **No agent verifies its own work** (Malik, 2026-12-30). The implementer's runs are a claim. The controller runs every check command itself. The reviewer and the adversary are different agents from the implementer and from each other. This plan was written by the controller and is verified by a different agent before pre-flight. The final review is done by an agent that took no earlier part.
- **Each atom has its own implementer, reviewer and adversary**, each given only that atom's Brief and that atom's diff.
- **Green or reverted.** A move atom gets one attempt and one fix round. If it is not green then, its commits are reverted with `git revert` (a move is a pure rename, so the revert restores the tree exactly), the module stays where it was, and the atom is listed as not done. A prerequisite atom gets two fix rounds, then is reverted the same way; the moves that depend on it are held.
- **What blocks:** anything the atom's diff broke (a suite's count changed, a path stopped resolving, a file stopped being ignored or lost its line-ending attribute, a README command names a path that no longer exists), shown by a command.
- `registry.json` and `.github/workflows/ci.yml` are generated (`build_registry.py --write`, `ci_matrix.py --write`); never edited by hand.
- Python floor 3.9; standard library only; run Python with `-B`; no whole-repo run locally.
- CI is the whole-repo gate: the branch is pushed after the prerequisites and after each folder group, and all six jobs must be green before the next group starts. Pushing needs Malik's go-ahead once.
- A librarian is sent every failure of a seat when it happens. The prerequisite atoms that fix a latent defect (P-01 to P-06) also get a librarian's review of the fix before they are closed.
- Commit messages: `move(<folder>): <module>`; `rename: <old> to <new>`; prerequisites `fix(<area>): <what> (<atom id>)`.

## Check commands

`PY314` is `python3`; `PY39` is `/usr/bin/python3`. `REG` is the registry tooling's folder: `guardrails/registry` until atom M-01 is green, `kit/registry` after.

- `SUITE(<path>)`: `python3 -B <devtools path>/run_tests.py "<path>/tests" -q --audit-dir "$(mktemp -d)" -t <top>` and the same with `/usr/bin/python3`, where `<top>` is `<path>/tests` when `<path>/tests/__init__.py` does not exist and the parent folder of `<path>` when it does (after P-01), and `<devtools path>` is `devtools` until M-04 is green and `testing/devtools` after. The line of interest is `Ran N tests` with its skip count.
- `GEN`: `python3 -B $REG/build_registry.py --check` exits 0, and `python3 -B $REG/ci_matrix.py --check` exits 0.
- `LINT`: `python3 -B check_all.py --only registry path-lint` exits 0.
- `LINKS`: `python3 -B check_all.py --only links`, run in a clean export of the commit (`git worktree add` in a temp folder outside the repository, removed after), exits 0.
- `STALE(<old path>)`: `git grep -n -F "<old path>/" -- . ':!docs/'` and the same for the URL-encoded form (a space as `%20`) print nothing. Mentions under `docs/` are history and are counted, not changed.
- `RENAMES`: `git show -M --stat --format= HEAD` lists the module's files as renames; `git show -M --format= HEAD | grep -c '^similarity index 100%'` equals the module's file count minus the files the Brief says name their own path.
- `IGNORED(<path>)`: `git check-ignore -q <path>` exits 0. `ATTR(<path>)`: `git check-attr text -- <path>` prints the value the Brief gives.

## Pre-flight (the controller, before the first atom, after this plan has been verified by another agent)

- [ ] Create the worktree and branch `refactor/layout` from `ci/verification`; the plan workspace; the trust boundary file (untrusted: command-line arguments, the files the tools read, the state of the checkout; trusted: maintainers who can commit, in-process objects).
- [ ] Baseline, saved to the workspace: for every module with tests, the `Ran N tests` line and skip count on both interpreters; `git ls-files | wc -l`; the output of `git check-ignore -v` for each path the `.gitignore` atoms name; `git ls-files --eol | grep -c 'w/crlf'`.
- [ ] Run each command of "Check commands" once at the base and record that it behaves as described.

## How one atom runs

- [ ] **Step 1:** the controller extracts the atom's block as its brief and records BASE.
- [ ] **Step 2: implementer** (its own agent). For a move: preview (`move_module.py … ` without `--apply`), read what it reports, apply, regenerate, edit the named lines, commit, write the report.
- [ ] **Step 3: checks**, run by the controller: every command on the atom's "check" line, on both interpreters where it is a suite, compared with the baseline.
- [ ] **Step 4: reviewer** (its own agent): the Brief, the report and the diff. Is the commit renames plus exactly the named lines; is every live mention of the old path gone; does anything in the moved files compute a path that the move changed (a fixed number of `.parent` hops, a literal folder name)?
- [ ] **Step 5: adversary** (its own Codex process): the Brief and the diff. It tries to show something that worked before the move and does not now.
- [ ] **Step 6: close.** `<ID>: green at <sha>` or `<ID>: reverted; <why>`.

## Prerequisite atoms

Each is one source file. They run first, in this order, and are pushed together for one CI run before any move.

### P-01: check_all runs a package-style test suite from the module's parent folder, not from the repository root
- **Brief.** module: (root)   source file: `check_all.py`   where: `test_command`
- tests: `guardrails/registry/tests/test_check_all.py` (new tests, written first by this atom's implementer and run at the base by the controller)
- now: for a module whose `tests/` folder is a package (has `__init__.py`), the suite is started with `-t <repository root>`, so its tests can import the module's package only while the module's folder sits directly in the root. Four modules are like this: `llmkit`, `finkit`, `xlkit`, `devtools`.
- wanted: such a suite is started with `-t <the module folder's parent>`. For a module at the root that is the same folder as today, so nothing changes now. A module two levels down (`<root>/<folder>/<pkg>/tests/__init__.py`, whose tests do `import <pkg>`) runs and passes. A suite whose `tests/` is not a package keeps `-t <tests folder>`.
- constraints: the four suites give the same `Ran N` and skip counts before and after on both interpreters. The docstring of `test_command` says what it does.
- check: `SUITE(guardrails/registry)`; `SUITE(llmkit)`, `SUITE(finkit)`, `SUITE(xlkit)`, `SUITE(devtools)` against the baseline; `LINT`.

### P-02: xlkit's tests find devtools through the registry
- **Brief.** module: xlkit   source file: `xlkit/tests/__init__.py`   (allowed second file: a byte-identical copy of an existing path helper, if the tests folder has none, added to the drift group it belongs to in `new-new/_integration/golden-drift.json`)
- tests: the xlkit suite itself
- now: five test files do `from devtools.testkit import …`, which works only because the suite is started from the repository root, where `devtools/` sits.
- wanted: the import works wherever `devtools` and `xlkit` live, because the tests package puts the folder that contains the `devtools` package on `sys.path`, found by registry name, before the test modules import. No test file's import line changes.
- constraints: same counts on both interpreters. After P-01, `SUITE(xlkit)` passes although `-t` is no longer the root (today both are the root; the controller also runs the suite from a temp copy in which `devtools` is moved to another folder and the registry regenerated, to show the lookup is by name).
- check: `SUITE(xlkit)`; the temp-copy run described above.

### P-03: finkit's optional llmkit test finds llmkit through the registry
- **Brief.** module: finkit   source file: `finkit/tests/test_companies.py`   where: the guarded `from llmkit import entities` at about line 96
- tests: `LlmkitTable` in the same file
- now: the import works only when `llmkit/` is beside `finkit/` on the import path; otherwise the class is skipped with "llmkit.entities not available".
- wanted: the test finds `llmkit` by registry name and runs wherever the two modules live; it still skips, with the same reason, when `llmkit` is not registered (finkit copied alone).
- constraints: same counts on both interpreters at the base (the class runs today; it must not become a skip after the moves, which CI would report as an unlisted skip).
- check: `SUITE(finkit)`; the controller's temp-copy run with `llmkit` moved.

### P-04: deploy-promote's two pinned tests find their sibling modules through the registry
- **Brief.** module: deploy-promote   source file: `new-new/deploy-promote/tests/test_deploy_promote.py`   where: about lines 923-926 and 962-968 (`root = MODULE.parents[1]`, then `root / "new-new/deploy-evidence/deploy_evidence.py"`, `root / "new-new/change-window/change-window.example.json"`, `root / "libs/holder-lock"`)
- tests: `test_f2_unterminated_ledger_is_not_certified_as_recorded` and the F2 test at about line 954; both are expected failures today and must stay expected failures for the same reason.
- now: both build paths to other modules by hand. After those modules move, the tests would fail with FileNotFoundError, which still counts as an expected failure: the pins would go quiet without anyone seeing.
- wanted: each path is found by registry name. With the expected-failure decorator's effect removed, each test fails with the assertion its docstring describes, not with a missing file (the controller runs this, before and after).
- constraints: no assertion changes; the decorators stay.
- check: `SUITE(new-new/deploy-promote)`; the controller's undecorated run of the two tests at BASE and HEAD, with the exception recorded.

### P-05: the check_all test that copies the test runner finds it through the registry
- **Brief.** module: registry   source file: `guardrails/registry/tests/test_check_all.py`   where: about line 507 (`REPO_ROOT / "new-new" / "_integration" / filename`)
- now: a literal path to the test runner's folder.
- wanted: the folder is found by registry name (`integration`, and after the rename by its new name or its alias), so the test passes wherever the runner lives.
- constraints: same counts; lines 76, 414 and 546 of the same file build `guardrails/registry` inside temporary fixture trees, which is fixture layout and stays.
- check: `SUITE(guardrails/registry)`.

### P-06: the utilities tests find the four nested modules through the registry
- **Brief.** module: utilities   source file: `utilities/tests/test_utilities.py`   where: about lines 19-23 (`ROOT / rel` for `github-issues/…`, `markdown-checks/…`, `read-tabular/…`, `glue-job-scaffold/…`)
- now: the tests load the four nested modules' scripts by a path relative to `utilities/`.
- wanted: each is found by registry name, so the tests pass after `markdown-checks`, `read-tabular` and `glue-job-scaffold` leave `utilities/`.
- constraints: same counts.
- check: `SUITE(utilities)`.

### P-07: the ignore rules cover every destination folder before anything moves
- **Brief.** module: (root)   source file: `.gitignore`
- now: `new-new/**/.env` and its sibling pattern, and `/new-new/_integration/out/`, name the old folder. When a module leaves `new-new/`, its `.env` file or the runner's `out/` folder stops being ignored, and a secrets file could be committed.
- wanted: for each of those patterns, an equivalent pattern exists for every destination folder of this plan (`ai/`, `data/`, `privacy/`, `security/`, `guardrails/`, `delivery/`, `testing/`, `orchestration/`, `reporting/`, `finance/`, `scaffolding/`, `kit/`), and `/kit/system_tests_runner/out/` is ignored. The existing lines stay until atom C-01.
- constraints: nothing that is tracked today becomes ignored (`git ls-files -ci --exclude-standard` prints nothing new). This atom has no tests; its check is the commands below, run by the controller.
- check: `IGNORED(<folder>/x/.env)` for each of the twelve folders and for the sibling pattern's form; `IGNORED(kit/system_tests_runner/out/RESULTS.md)`; `IGNORED(new-new/container-kit/compose/.env)` still holds; `git ls-files -ci --exclude-standard | wc -l` equals the baseline.

## Move atoms

Order: as numbered. A folder group is pushed and CI must be green before the next group starts.

The Brief of every move atom is its row below plus this text:

- **Brief (common part).** Move one module with the move tool, change nothing else. (1) Preview: `python3 -B $REG/move_module.py <module> --to <folder>` (add `--as <new folder name>` where the row gives one) and read every line it reports. (2) Apply the same command with `--apply`. (3) `python3 -B $REG/build_registry.py --write`. (4) In the files the row lists under "names the old path", change the old path to the new one, on those lines only; where the row lists `ci-profiles.json`, also run `python3 -B $REG/ci_matrix.py --write`. (5) Update the test command in the module's own README if it spells the old path. (6) Commit `move(<folder>): <module>`. Do not edit any other file. If the preview or a grep shows a live mention of the old path in a file the row does not list, stop and report it; do not fix it.
- check (every move atom): `RENAMES`; `GEN`; `LINT`; `STALE(<old path>)`; `SUITE(<new path>)` with the same counts as the baseline (where the module has tests); `SUITE` of each module the row lists under "used by" (they find this module by name); and for a row that lists `.gitattributes` or `.gitignore`, `ATTR`/`IGNORED` for each path those lines cover, with the value the baseline recorded.

| Atom | Module | From | To | Files | Has tests | Names the old path (live files; line numbers at the plan's commit) | Used by |
|---|---|---|---|---:|---|---|---|
| M-01 | registry | `guardrails/registry` | `kit/registry` | 17 | yes | `.githooks/pre-commit`:7,9; `README.md`:65,66,69; `standards/MOVING-AND-RENAMING-MODULES.md`:5,8,9,10,11,19,20,30; `check_all.py`:258 | - |
| M-02 | integration | `new-new/_integration` | `kit/system_tests_runner` | 27 | yes | `.gitignore`:28,29; `standards/ACTION-PINNING.md`:7 | - |
| M-03 | markdown-checks | `utilities/markdown-checks` | `kit/markdown-checks` | 3 | no | none found | - |
| M-04 | devtools | `devtools` | `testing/devtools` | 47 | yes | `check_all.py`:447; `.claude/agents/repo-miner-orchestrator.md`:68; `README.md`:14,45,51; `guardrails/registry/allowed-skips.txt`:21; `standards/ACTION-PINNING.md`:7 | - |
| M-05 | contract-check | `new-new/contract-check` | `testing/contract-check` | 13 | yes | none found | - |
| M-06 | golden-run | `new-new/golden-run` | `testing/golden-run` | 7 | yes | none found | - |
| M-07 | agent-loop | `new-new/agent-loop` | `ai/agent-loop` | 13 | yes | none found | - |
| M-08 | injection-pack | `new-new/injection-pack` | `ai/injection-pack` | 19 | yes | none found | - |
| M-09 | llm-audit | `new-new/llm-audit` | `ai/llm-audit` | 8 | yes | none found | - |
| M-10 | llm-client | `new-new/llm-client` | `ai/llm-client` | 24 | yes | none found | llmkit |
| M-11 | llm-eval | `new-new/llm-eval` | `ai/llm-eval` | 16 | yes | none found | - |
| M-12 | llmkit | `llmkit` | `ai/llmkit` | 74 | yes | `guardrails/registry/ci-profiles.json`:5; `packs/ai.json`:9; `.claude/agents/repo-miner-orchestrator.md`:68; `README.md`:9,41 | agent-loop, rag-lite |
| M-13 | mcp-stdio | `new-new/mcp-stdio` | `ai/mcp-stdio` | 18 | yes | none found | - |
| M-14 | model-registry-drift | `new-new/model-registry-drift` | `ai/model-registry-drift` | 23 | yes | none found | - |
| M-15 | prompt-registry | `new-new/prompt-registry` | `ai/prompt-registry` | 12 | yes | none found | - |
| M-16 | rag-lite | `new-new/rag-lite` | `ai/rag-lite` | 19 | yes | none found | - |
| M-17 | structured-output | `new-new/structured-output` | `ai/structured-output` | 12 | yes | none found | agent-loop, llmkit, mcp-stdio |
| M-18 | read-tabular | `utilities/read-tabular` | `data/read-tabular` | 2 | no | none found | - |
| M-19 | api-pull | `new-new/api-pull` | `data/api-pull` | 7 | yes | none found | - |
| M-20 | backfill-plan | `new-new/backfill-plan` | `data/backfill-plan` | 9 | yes | none found | - |
| M-21 | catalog-comments | `new-new/catalog-comments` | `data/catalog-comments` | 12 | yes | none found | - |
| M-22 | catalog-diff | `new-new/catalog-diff` | `data/catalog-diff` | 14 | yes | none found | - |
| M-23 | data-profile | `new-new/data-profile` | `data/data-profile` | 11 | yes | none found | - |
| M-24 | dq-assert | `new-new/dq-assert` | `data/dq-assert` | 13 | yes | none found | - |
| M-25 | kb-id | `new stuff/kb-id` | `data/kb-id` | 3 | no | none found | - |
| M-26 | lineage | `lineage graph` | `data/lineage` | 62 | yes | `README.md`:16,46,56,3; `.gitattributes`:6,7,8,9,10; `.gitignore`:10,11,12,13,14 | - |
| M-27 | load-patterns | `new-new/load-patterns` | `data/load-patterns` | 17 | yes | none found | - |
| M-28 | query-profile | `new-new/query-profile` | `data/query-profile` | 12 | yes | none found | - |
| M-29 | recon | `new-new/recon` | `data/recon` | 14 | yes | none found | - |
| M-30 | restore-drill | `new-new/restore-drill` | `data/restore-drill` | 9 | yes | none found | - |
| M-31 | sanitize | `new-new/sanitize` | `data/sanitize` | 11 | yes | none found | - |
| M-32 | schema-contract | `new-new/schema-contract` | `data/schema-contract` | 7 | yes | none found | - |
| M-33 | sql-lint | `new-new/sql-lint` | `data/sql-lint` | 14 | yes | none found | - |
| M-34 | sql-migrate | `new-new/sql-migrate` | `data/sql-migrate` | 22 | yes | none found | - |
| M-35 | synth-data | `new-new/synth-data` | `data/synth-data` | 5 | yes | none found | - |
| M-36 | xlkit | `xlkit` | `data/xlkit` | 15 | yes | `README.md`:11,43 | - |
| M-37 | artifact-attest | `new-new/artifact-attest` | `delivery/artifact-attest` | 10 | yes | none found | - |
| M-38 | change-detect | `new-new/change-detect` | `delivery/change-detect` | 11 | yes | none found | - |
| M-39 | change-window | `new-new/change-window` | `delivery/change-window` | 8 | yes | none found | - |
| M-40 | ci-entrypoint | `new-new/ci-entrypoint` | `delivery/ci-entrypoint` | 21 | yes | `README.md`:106 | - |
| M-41 | deploy-evidence | `new-new/deploy-evidence` | `delivery/deploy-evidence` | 20 | yes | none found | - |
| M-42 | deploy-promote | `new-new/deploy-promote` | `delivery/deploy-promote` | 11 | yes | none found | - |
| M-43 | release-version | `new-new/release-version` | `delivery/release-version` | 10 | yes | none found | git-hooks |
| M-44 | smoke-probe | `new-new/smoke-probe` | `delivery/smoke-probe` | 10 | yes | `.gitattributes`:17 | - |
| M-45 | finkit | `finkit` | `finance/finkit` | 17 | yes | `.gitattributes`:16; `README.md`:10,42 | - |
| M-46 | claude-hooks | `claude-hooks` | `guardrails/claude-hooks` | 41 | yes | `.gitignore`:3,4,5; `README.md`:12,13,44,55,106; `new-new/README.md`:162; `guardrails/registry/ci-profiles.json`:5,7 | - |
| M-47 | git-hooks | `new-new/git-hooks` | `guardrails/git-hooks` | 12 | yes | none found | - |
| M-48 | dag-spec | `new-new/dag-spec` | `orchestration/dag-spec` | 11 | yes | none found | - |
| M-49 | notify | `new-new/notify` | `orchestration/notify` | 15 | yes | none found | - |
| M-50 | webhook-intake | `new-new/webhook-intake` | `orchestration/webhook-intake` | 15 | yes | none found | - |
| M-51 | workflow-runner | `new-new/workflow-runner` | `orchestration/workflow-runner` | 16 | yes | none found | - |
| M-52 | column-classify | `new stuff/column-classify` | `privacy/column-classify` | 7 | yes | none found | data-profile, dq-assert, mask-clone, redact, safe-extract, sanitize, tenant-isolation |
| M-53 | mask-clone | `new-new/mask-clone` | `privacy/mask-clone` | 11 | yes | none found | - |
| M-54 | redact | `new-new/redact` | `privacy/redact` | 6 | yes | none found | outbound-privacy |
| M-55 | safe-extract | `new-new/safe-extract` | `privacy/safe-extract` | 6 | yes | none found | - |
| M-56 | tenant-isolation | `new-new/tenant-isolation` | `privacy/tenant-isolation` | 11 | yes | none found | - |
| M-57 | evidence-fetchers | `evidence-fetchers` | `reporting/evidence-fetchers` | 16 | yes | `.gitignore`:9; `README.md`:15,47,57 | - |
| M-58 | finance | `reports/finance` | `reporting/finance-report` | 13 | no | `README.md`:18,58 | - |
| M-59 | handover-pack | `new-new/handover-pack` | `reporting/handover-pack` | 7 | yes | none found | - |
| M-60 | knowledge-pack | `new stuff/knowledge-pack` | `reporting/knowledge-pack` | 6 | yes | none found | - |
| M-61 | md2docx | `reports/md2docx` | `reporting/md2docx` | 6 | no | `README.md`:19,59 | - |
| M-62 | reference-compare | `reports/reference-compare` | `reporting/reference-compare` | 3 | yes | `README.md`:20,60 | recon |
| M-63 | report-pin | `new stuff/report-pin` | `reporting/report-pin` | 6 | yes | `new-new/CONVENTIONS.md`:18 | - |
| M-64 | report-profile | `reports/report-profile` | `reporting/report-profile` | 4 | yes | `.gitattributes`:11; `README.md`:21,60 | - |
| M-65 | report-registry | `reports/report-registry` | `reporting/report-registry` | 15 | yes | `.gitattributes`:12; `.gitignore`:15; `README.md`:22,60 | - |
| M-66 | root-cause | `reports/root-cause` | `reporting/root-cause` | 11 | no | `README.md`:17,58 | - |
| M-67 | glue-job-scaffold | `utilities/glue-job-scaffold` | `scaffolding/glue-job-scaffold` | 4 | no | `.gitattributes`:13 | - |
| M-68 | adr-log | `new-new/adr-log` | `scaffolding/adr-log` | 11 | yes | none found | - |
| M-69 | ci-oidc-federation | `new-new/ci-oidc-federation` | `scaffolding/ci-oidc-federation` | 34 | yes | none found | - |
| M-70 | claude-project-bootstrap | `new-new/claude-project-bootstrap` | `scaffolding/claude-project-bootstrap` | 23 | yes | none found | - |
| M-71 | config-contract | `new-new/config-contract` | `scaffolding/config-contract` | 14 | yes | none found | - |
| M-72 | container-kit | `new-new/container-kit` | `scaffolding/container-kit` | 25 | yes | none found | supply-chain-check |
| M-73 | env-doctor | `new-new/env-doctor` | `scaffolding/env-doctor` | 7 | yes | none found | - |
| M-74 | feature-flags | `new-new/feature-flags` | `scaffolding/feature-flags` | 12 | yes | none found | - |
| M-75 | log-kit | `new-new/log-kit` | `scaffolding/log-kit` | 16 | yes | none found | - |
| M-76 | project-forge | `new-new/project-forge` | `scaffolding/project-forge` | 91 | yes | `standards/ACTION-PINNING.md`:5 | - |
| M-77 | repo-bootstrap | `new-new/repo-bootstrap` | `scaffolding/repo-bootstrap` | 26 | yes | none found | - |
| M-78 | secret-adapter | `new-new/secret-adapter` | `scaffolding/secret-adapter` | 10 | yes | none found | - |
| M-79 | service-skeleton | `new-new/service-skeleton` | `scaffolding/service-skeleton` | 26 | yes | none found | - |
| M-80 | tf-bootstrap | `new-new/tf-bootstrap` | `scaffolding/tf-bootstrap` | 31 | yes | none found | supply-chain-check |
| M-81 | access-policy-test | `new-new/access-policy-test` | `security/access-policy-test` | 9 | yes | none found | - |
| M-82 | access-review | `new-new/access-review` | `security/access-review` | 26 | yes | none found | - |
| M-83 | credential-rotation | `new-new/credential-rotation` | `security/credential-rotation` | 13 | yes | none found | - |
| M-84 | drift-watch | `new-new/drift-watch` | `security/drift-watch` | 10 | yes | none found | - |
| M-85 | egress-allowlist | `new-new/egress-allowlist` | `security/egress-allowlist` | 16 | yes | none found | - |
| M-86 | naming-tagging | `new-new/naming-tagging` | `security/naming-tagging` | 14 | yes | none found | - |
| M-87 | pipeline-lint | `new-new/pipeline-lint` | `security/pipeline-lint` | 17 | yes | `standards/ACTION-PINNING.md`:5 | devtools |
| M-88 | policy-check | `new-new/policy-check` | `security/policy-check` | 18 | yes | none found | drift-watch |
| M-89 | segregation-check | `new-new/segregation-check` | `security/segregation-check` | 45 | yes | none found | - |
| M-90 | supply-chain-check | `new-new/supply-chain-check` | `security/supply-chain-check` | 33 | yes | none found | artifact-attest |

Notes that are part of the Brief of the atoms they name:

- **M-01 registry.** The tooling moves itself: run the preview and the apply from the old path; every later command uses `kit/registry`. Its path is also written in `.githooks/pre-commit` (two lines), `guardrails/registry/ci_matrix.py` (the generated header and the run step: after the edit run `ci_matrix.py --write`), `check_all.py` (the fallback string in `registry_folder`), `standards/MOVING-AND-RENAMING-MODULES.md` and `README.md`. All are in this atom because the repository does not work between them. After it, `guardrails/` is empty until M-46.
- **M-02 integration.** `--to kit --as system_tests_runner`. The module's name is still `integration` after this atom (the rename is R-02). Its tests reach `packs/` with `HERE.parents[2]`: the depth is unchanged. `/new-new/_integration/out/` is covered by P-07.
- **M-04 devtools.** `check_all.py` finds `run_tests.py` by registry name. After this atom the `SUITE` command uses `testing/devtools`.
- **M-12 llmkit, M-36 xlkit, M-45 finkit.** Package-style suites: they depend on P-01 (and P-02, P-03). README test commands change `-t .` to `-t <folder>`.
- **M-26 lineage.** `--to data --as lineage` (the folder `lineage graph` loses its space; the nested `catalog-harvest` moves with it). `.gitattributes` and `.gitignore` each name five paths under it; `README.md` links it as `lineage%20graph`.
- **M-46 claude-hooks.** Its two nested modules move with it. `.gitignore` names three paths under it; `claude-hooks/README.md` gives install commands that spell the folder.
- **M-58 finance.** `--to reporting --as finance-report`; the module's name is still `finance` after this atom (the rename is R-01). `ci-profiles.json` has a `cd reports/finance` string.
- **The other `reports/` modules and M-57 evidence-fetchers:** `ci-profiles.json` holds `cd reports/root-cause`, `cd reports/md2docx` and five `cd evidence-fetchers` strings; `.gitattributes` and `.gitignore` name files under `reports/`.

## Rename atoms (after all moves)

### R-01: the finance report generator's module name becomes finance-report
- **Brief.** `python3 -B kit/registry/move_module.py finance --rename finance-report` (preview, then `--apply`); `build_registry.py --write`. The old name stays as an alias. Change each `depends_on` or pack entry that uses the old name. Commit `rename: finance to finance-report`.
- check: `GEN`; `LINT`; `python3 -B -c` resolving both names through the registry helper gives the same folder; `git grep -n '"finance"' -- '*.json'` shows only the alias line and unrelated keys (listed in the report).

### R-02: the whole-kit test runner's module name becomes system_tests_runner
- **Brief.** `python3 -B kit/registry/move_module.py integration --rename system_tests_runner` (preview, then `--apply`); `build_registry.py --write`. The old name stays as an alias. `check_all.py` names the module in the constant `INTEGRATION`: change its value to the new name. The check_all STEP called `integration`, the `integration` entries in the profiles' `steps` and the suite name `integration` in `allowed-skips.txt` are the step's name, not the module's, and do not change. Commit `rename: integration to system_tests_runner`.
- check: `GEN`; `LINT`; `SUITE(guardrails/…)` is gone: `SUITE(kit/registry)` and `SUITE(kit/system_tests_runner)` with baseline counts; `python3 -B check_all.py --only registry path-lint` prints no deprecated-name note.

## Closing atoms

### C-01: the old ignore and attribute lines are removed, and the old folders are gone
- **Brief.** source file: `.gitignore` (and `.gitattributes` if a line still names an old path). Remove the `new-new/…` patterns P-07 kept. Then show `git ls-files` has no path under `new-new/`, `new stuff/`, `reports/`, `lineage graph/`, `evidence-fetchers/`, `claude-hooks/`, `devtools/`, `llmkit/`, `finkit/`, `xlkit/`, `guardrails/`, except that `new-new/CONVENTIONS.md` and `new-new/README.md` remain until C-02.
- check: the `git ls-files` listing; `git ls-files -ci --exclude-standard | wc -l` equals the baseline; every `IGNORED` and `ATTR` value of the baseline still holds at its new path.

### C-02: the conventions document moves to standards/, and new-new/README.md is folded into the root README
- **Brief.** `git mv new-new/CONVENTIONS.md standards/CONVENTIONS.md`; change the nine files that name it; move the content of `new-new/README.md` that is still true into the root README's inventory and remove the file. After this `new-new/` does not exist.
- check: `LINKS`; `STALE(new-new)`.

### C-03: the documents say where things are
- **Brief.** source file: `README.md`. A "Layout" section with the folder table of this plan; every command in a fenced block names a path that exists. Then, one file per commit, each reviewed separately: `standards/MOVING-AND-RENAMING-MODULES.md` (its examples use `kit/registry`), `NEW-MODULES-ANALYSIS.md` (a dated note at the top: its "Placement" destinations were superseded on 2026-12-30 by this plan's table), `next-steps_analysis.md` (one line under "Architecture and distribution": done, with the commit, and what was left out: `new-v3/`).
- check: `LINKS`; a script the controller runs that extracts every path-shaped argument from the fenced `sh` blocks of the root README and each module README and reports the ones that do not exist (none).

### C-04: the windows profile and the generated workflow name what exists
- **Brief.** source file: `kit/registry/ci-profiles.json`. Every `cd` string and suite name refers to something that exists; `ci_matrix.py --write`.
- check: `GEN`; `python3 -B testing/…/pipeline_lint` on the workflow (the path the registry gives for `pipeline-lint`) reports nothing; CI green on the push.

## When a CI run is red

The atom whose commit the failure points at gets its one fix round or is reverted; the group is not closed and the next group does not start until all six jobs are green.

## Budget and stop rule

About 104 atoms (7 prerequisites, 90 moves, 2 renames, 4 closing, plus fix rounds): three agent runs each, a fourth for the six prerequisite atoms that get a librarian's review, so about 320 runs if nothing needs a fix round, and one CI run per group (14). The controller stops and reports after the prerequisites, after the `kit/` and `testing/` groups (the two that move the tooling everything else uses), and then after every third group. It stops inside a group when two atoms in a row are reverted.

## Final review

One whole-branch review by an agent that took no earlier part: its subject is what no single atom could see. Does every module resolve by name from every other module that uses it; does a fresh clone pass `LINT`, `GEN`, `LINKS` and the suites of ten modules chosen across the folders; are there live mentions of any old folder name anywhere outside `docs/`; do the README's commands run.

## Close-out

The controller writes the old-to-new path table to the workspace and sends it to a librarian. The branch is left pushed and unmerged; Malik decides the merge.

## Definition of done

`git ls-files` shows no tracked file under any of the eleven old top-level folders; `LINT`, `GEN` and `LINKS` pass in a clean export; every module's suite gives its baseline counts on both interpreters; CI is green on the branch head; every atom is green or listed as reverted with its reason.

