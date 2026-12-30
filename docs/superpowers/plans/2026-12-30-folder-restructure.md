# Folder Restructure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use verified-subagent-development to implement this plan, one atom at a time. Each atom is a task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every module except the shared libraries, `new-v3/` and the leftover `utilities/` scripts lives in a folder named for what it does. `new-new/`, `new stuff/`, `reports/`, `lineage graph/`, `evidence-fetchers/`, `claude-hooks/`, `devtools/`, `llmkit/`, `finkit/` and `xlkit/` no longer exist at the top level, and `guardrails/registry` is gone. `guardrails/` stays: it holds the two hook modules (`claude-hooks`, `git-hooks`).

**Architecture:** Eleven small prerequisite atoms remove the things that would break when folders move. Then 90 move atoms, one module each, with `move_module.py`; two rename atoms; six closing atoms. Code finds other modules by registry name, so for code a move is `git mv` and a regenerated registry. Documents, example configs, comments and one script name paths, from the root or relative (`../x`); each move atom corrects the lines that name the moved module's path, all listed in its row, so that every atom leaves the links, the generated files and the suites as they were. Nothing else changes: no defect is fixed except where a move needs it, no code is consolidated.

**Tech Stack:** Python 3.9+ standard library; the registry tooling (`move_module.py`, `build_registry.py`, `path_lint.py`, `ci_matrix.py`); the CI workflow.

**Spec:** `next-steps_analysis.md`, "Architecture and distribution"; `standards/MOVING-AND-RENAMING-MODULES.md` (the move procedure); Malik's decisions of 2026-12-30, below.

**Branch:** `refactor/layout`, cut from `ci/verification`. Nothing is merged to master by this plan.

## Decisions (Malik, 2026-12-30)

- "Make the smallest change or changes needed to get to the folder restructure." The known-defects pass, the new-v3 capability consolidation and the single money rule are not prerequisites and are not in this plan.
- "A scoped plan that is specific and atomized, so that each atom is a single task on a single file, and each can be given to its own execution agent, verification and adversarial verification agents responsible only for that atom." For a move, the unit is one module.
- "No agent can verify its own output/work."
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
- `new-v3/` is left alone. (Two link lines in `new-v3/capabilities/README.md` point into modules that move; M-11 and M-33 correct them, because the link check reads them. Nothing else in `new-v3/` changes.)
- `check_all.py` stays at the repository root.

## Out

- `libs/` (17 modules), `new-v3/` (1 module), `utilities/` with `github-issues` inside it (2 modules), and the three nested modules that move with their parents (`secrets-scan` and `sql-and-write-gates` inside `claude-hooks`; `catalog-harvest` inside `lineage`). With the 90 moved modules that is all 113.
- Fixing anything a move does not need. A defect found while moving is recorded and left.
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
- Recorded by this plan and left: after R-02, `ci_matrix.py`'s profile check still compares a profile's suites with `check_all.INTEGRATION` (the step's name), so a profile that listed `system_tests_runner` as a suite would pass `ci_matrix.py --check` and be refused only when `check_all.py --profile` runs; and `run_all.py` still labels its own result rows `_integration`.

## Global Constraints

- **One module per move atom; one source file per prerequisite atom.** A move atom changes: the module's files by rename; `registry.json` (regenerated), and `.github/workflows/ci.yml` (regenerated) where the row lists `ci-profiles.json` or the module is `registry`; and the lines its row lists, nothing else. A prerequisite atom changes its one source file; where it needs new tests, a test-writer agent (not the implementer) writes them first in the module's tests file, and the controller runs them at the base to show they fail. P-08 is the one prerequisite that names more than one file (it removes `new-new/README.md`, appends its true part to the root README and corrects the one link to it). Anything else stops the atom and is reported.
- **A move commit does not rewrite what it moves.** Inside the moved module, only the files the row marks "own" change, and only on the listed lines: the module's own text naming its old path, its own relative links and config paths to modules outside it, and its README's test commands. Every other moved file is a rename at 100% similarity; the row's "100%" column gives the count.
- **A relative link a move breaks is corrected on its own line, in that atom.** Every atom leaves the link check green. A relative path that still resolves after a move is left as it is, even where a shorter form now exists (one case: `promote.example.json`:22 keeps `../../delivery/change-window/…` after M-42).
- **No agent verifies its own work** (Malik, 2026-12-30). The implementer's runs are a claim. The controller runs every check command itself. The reviewer and the adversary are different agents from the implementer and from each other. This revision was written by an author agent from a rehearsal by a different agent, and is rehearsed again by an agent other than its author before pre-flight. The final review is done by an agent that took no earlier part.
- **Each atom has its own implementer, reviewer and adversary**, each given only that atom's Brief and that atom's diff.
- **Green or reverted, and closed before the next.** Each atom is verified and closed before the next atom starts, so the atom being judged is always the tip of the branch. A move atom gets one attempt and one fix round. If it is not green then, its commits are reverted with `git revert`; reverting the tip restores the tree exactly. The module stays where it was, and the atom is listed as not done. A prerequisite atom gets two fix rounds, then is reverted the same way; the moves that depend on it are held. A defect found later in an atom that is already closed (by a later atom's check, a CI run or the final review) is not reverted: reverting a closed move under later commits is neither exact nor free of conflicts (the rehearsal reverted M-64 after M-65 and M-67 and got conflicts in `.gitattributes` and `README.md`). It gets a forward fix atom, `F-<n>`: one file, its own implementer, reviewer and adversary, the same checks as the atom it repairs.
- **What blocks:** anything the atom's diff broke (a suite's count changed, a path or link stopped resolving, a file stopped being ignored or lost its line-ending attribute, a generated file is stale), shown by a command.
- `registry.json` and `.github/workflows/ci.yml` are generated (`build_registry.py --write`, `ci_matrix.py --write`); never edited by hand.
- Python floor 3.9; standard library only; run Python with `-B`; no whole-repo run locally (the whole-kit integration step runs in CI's core job at each group's push).
- CI is the whole-repo gate: the branch is pushed after the prerequisites and after each folder group, and all six jobs must be green before the next group starts. Pushing needs Malik's go-ahead once.
- A librarian is sent every failure of a seat when it happens. The prerequisite atoms that fix a latent defect (P-01 to P-06 and P-09) also get a librarian's review of the fix before they are closed.
- Commit messages: `move(<folder>): <module>`; `rename: <old> to <new>`; prerequisites `fix(<area>): <what> (<atom id>)`; forward fixes `fix(<area>): <what> (F-<n>, repairs <atom id>)`.
- Line numbers are those at `fc3e802`. Every edit this plan makes stays within its line, except P-01, P-02, P-03, P-06, P-09 and P-10, which add lines: P-02, P-03, P-06 and P-09 to files no row names; P-01 and P-10 to `check_all.py` and `test_check_all.py`, and for those two files the Brief quotes the text, and the implementer finds the line by it.

## Check commands

`PY314` is `python3`; `PY39` is `/usr/bin/python3`. `REG` is the registry tooling's folder: `guardrails/registry` until atom M-01 is green, `kit/registry` after.

- `SUITE(<path>)`: `python3 -B <devtools path>/run_tests.py "<path>/tests" -q --audit-dir "$(mktemp -d)" -t <top>` and the same with `/usr/bin/python3`. `<top>` is `<path>/tests` when `<path>/tests/__init__.py` does not exist. When it exists, `<top>` is the parent folder of `<path>` if `<path>` is itself a package (`<path>/__init__.py` exists: `devtools`, `finkit`, `llmkit`, `xlkit`), and the repository root otherwise (the 17 libs). `<devtools path>` is `devtools` until M-04 is green and `testing/devtools` after. The line of interest is `Ran N tests` with its status and skip count, compared with the baseline.
- `GEN`: `python3 -B $REG/build_registry.py --check` exits 0, and `python3 -B $REG/ci_matrix.py --check` exits 0.
- `LINT`: `python3 -B check_all.py --only registry path-lint` exits 0.
- `LINKS`: `python3 -B check_all.py --only links`, run in a clean export of the commit (`git worktree add` in a temp folder outside the repository, removed after), exits 0.
- `STALE(<old path>)`: `git grep -n -I -P '<pattern>' -- . ':!docs/' ':!registry.json' ':!.github/workflows/ci.yml' ':(exclude,glob)**/templates/**' ':!new-v3/' ':!NEW-MODULES-ANALYSIS.md' ':!ROADMAP.md' ':!next-steps_analysis.md'`, once per pattern:
  - an old path with a `/` in it (`new-new/x`, `new stuff/x`, `reports/x`, `utilities/x`, `guardrails/registry`): `(^|[^A-Za-z0-9_./-])(\.\./)*/?<old path>(?=[^A-Za-z0-9_-]|$)`;
  - an old path that is one top-level folder (`devtools`, `llmkit`, `finkit`, `xlkit`, `claude-hooks`, `evidence-fetchers`, `lineage graph`): `(^|[^A-Za-z0-9_./-])(\.\./)*/?<old path>/` and `cd <old path>(?=[^A-Za-z0-9_/-]|$)` (a trailing `/` is required, because these names are also module names and words in prose);
  - where the old path has a space, each pattern again with the space written `%20`.
  It passes when it prints exactly the lines the row lists under "Left as is" (for most rows, nothing). The pattern does not match the new path where it ends in the old one (`testing/devtools/`), and it does match `cd evidence-fetchers &&`, `"guardrails/registry"`, `/new-new/_integration/out/` and `../../new stuff/report-pin/`. The excluded places are not live: `docs/` is history; `registry.json` and `ci.yml` are generated and checked by `GEN`; a `templates/` folder describes the generated project's layout (the link check skips it too); `new-v3/` is left alone; the three analysis and roadmap documents are dated records (their links are still checked by `LINKS`, and the rows correct the ones a move breaks).
- `RENAMES`: `git show -M --stat --format= HEAD` lists the module's files as renames and no file the row does not list; `git show -M --format= HEAD | grep -c '^similarity index 100%'` equals the row's "100%" column.
- `IGNORED(<path>)`: `git check-ignore -q <path>` exits 0. `ATTR(<path>)`: `git check-attr text -- <path>` prints the value the baseline recorded (`text: unset` for the `-text` files).
- `RESOLVES(<file>, <relative path>)`: `test -e "$(dirname "<file>")/<relative path>"` exits 0. Used for a backticked path that holds a space, which the link check cannot read.

## Pre-flight (the controller, before the first atom, after this revision has been rehearsed by an agent other than its author)

- [ ] Create the worktree and branch `refactor/layout` from `ci/verification`; the plan workspace; the trust boundary file (untrusted: command-line arguments, the files the tools read, the state of the checkout; trusted: maintainers who can commit, in-process objects).
- [ ] Baseline, saved to the workspace: for every module with tests, the `Ran N tests` line, status and skip count on both interpreters (P-01 and P-10 add tests to the registry suite; atoms after P-10 compare it against its count after P-10); `git ls-files | wc -l`; the output of `git check-ignore -v` for each path the `.gitignore` lines in the rows name; `git check-attr text` for each path the `.gitattributes` lines name; `git ls-files --eol | grep -c 'w/crlf'`; `LINKS` (exit 0).
- [ ] Run each command of "Check commands" once at the base and record its output. This is a baseline record, not a verification: the rehearsal checks that the commands behave as described.

## How one atom runs

- [ ] **Step 1:** the controller extracts the atom's block (for a move: the common Brief, the atom's row and any note that names it) as its brief, and records BASE.
- [ ] **Step 2a (a prerequisite with new tests only): test-writer** (its own agent) writes the tests the Brief names and commits them; the controller runs them at that commit and records that the new ones fail.
- [ ] **Step 2: implementer** (its own agent). For a move: preview, read what it reports, apply, regenerate, edit the listed lines, commit, write the report. For a prerequisite: change the source file until the tests pass.
- [ ] **Step 3: checks**, run by the controller: every command on the atom's "check" line, on both interpreters where it is a suite, compared with the baseline.
- [ ] **Step 4: reviewer** (its own agent): the Brief, the report and the diff. Is the commit renames plus exactly the listed lines; is every live mention of the old path gone; does anything in the moved files compute a path that the move changed (a fixed number of `.parent` hops, a literal folder name); is every relative `../<folder>` mention the preview reported, and the row does not list, prose that is true again once both modules have moved (the table gives every module's destination)?
- [ ] **Step 5: adversary** (its own Codex process): the Brief and the diff. It tries to show something that worked before the atom and does not now.
- [ ] **Step 6: close.** `<ID>: green at <sha>` or `<ID>: reverted; <why>`. The next atom starts only after this line is written.

## Prerequisite atoms

Each is one source file (P-08: see its Brief). They run first, in this order: P-01, P-02, P-03, P-04, P-10, P-05, P-06, P-07, P-08, P-09, P-11. They are pushed together for one CI run before any move.

### P-01: check_all runs a package-style test suite from the module's parent folder when the module folder is a package
- **Brief.** module: (root)   source file: `check_all.py`   where: `test_command` (the line `top = root if (tests / "__init__.py").is_file() else tests`)
- tests: new tests in `guardrails/registry/tests/test_check_all.py`, written first by a test-writer agent (not this atom's implementer) and run at the base by the controller.
- now: for a module whose `tests/` folder is a package (has `__init__.py`), the suite is started with `-t <repository root>`, so a suite whose tests do `import <pkg>` can import it only while the module's folder sits directly in the root. 21 registered suites are package-style: the 17 libs, and `devtools`, `finkit`, `llmkit` and `xlkit`. Only the last four have a module folder that is itself a package.
- wanted: when the module folder itself is a package (has `__init__.py`), `-t` is the module folder's parent; otherwise `-t` stays the repository root. A suite whose `tests/` is not a package keeps `-t <tests folder>`. For the four package modules at the root, the parent is the root, so nothing changes now; two levels down (`<root>/<folder>/<pkg>/tests/__init__.py`) they run and pass. The 17 libs keep `-t <root>` (with `-t libs` 9 of them fail; the rehearsal measured it).
- constraints: all 21 package-style suites give the same `Ran N`, status and skip counts before and after on both interpreters; the registry suite gives its baseline count plus the tests this atom adds, all passing. The docstring of `test_command` says what it does.
- check: `SUITE(guardrails/registry)`; `SUITE` of the 21 package-style modules against the baseline; `LINT`; the controller's temp-copy run in which `llmkit` and `devtools` are moved two levels down and the registry regenerated (their suites pass; xlkit and finkit are covered by P-02's and P-03's temp-copy runs).

### P-02: xlkit's tests find devtools through the registry
- **Brief.** module: xlkit   source file: `xlkit/tests/__init__.py` (no second file: the lookup fits in this file)
- tests: the xlkit suite itself
- now: five test files do `from devtools.testkit import …`, which works only because the suite is started from the repository root, where `devtools/` sits.
- wanted: the import works wherever `devtools` and `xlkit` live, because the tests package puts the folder that contains the `devtools` package on `sys.path`, found by registry name (the nearest `registry.json` above it), before the test modules import. No test file's import line changes.
- constraints: same counts on both interpreters. After P-01, `SUITE(xlkit)` passes although `-t` is the module's parent (today both are the root; the controller also runs the suite from a temp copy in which `devtools` is moved to another folder and the registry regenerated, to show the lookup is by name).
- check: `SUITE(xlkit)`; the temp-copy run described above, in which `xlkit` is also moved two levels down (this covers xlkit for P-01's temp-copy run).

### P-03: finkit's optional llmkit test finds llmkit through the registry
- **Brief.** module: finkit   source file: `finkit/tests/test_companies.py`   where: the guarded `from llmkit import entities` at about lines 95-98
- tests: `LlmkitTable` in the same file
- now: the import works only when `llmkit/` is beside `finkit/` on the import path; otherwise the class is skipped with "llmkit.entities not available".
- wanted: the test finds `llmkit` by registry name and runs wherever the two modules live; it still skips, with the same reason, when `llmkit` is not registered (finkit copied alone).
- constraints: same counts on both interpreters at the base (the class runs today; it must not become a skip after the moves, which CI would report as an unlisted skip).
- check: `SUITE(finkit)`; the controller's temp-copy run with `llmkit` moved and `finkit` moved two levels down, the registry regenerated (this covers finkit for P-01's temp-copy run; `LlmkitTable` runs, no skip).

### P-04: deploy-promote's two pinned tests find their sibling modules through the registry
- **Brief.** module: deploy-promote   source file: `new-new/deploy-promote/tests/test_deploy_promote.py`   where: lines 923-926 and 962-968 (`root = MODULE.parents[1]`, then `root / "new-new/deploy-evidence/deploy_evidence.py"`, `root / "new-new/change-window/change-window.example.json"`, `root / "libs/holder-lock"`)
- tests: `test_f2_unterminated_ledger_is_not_certified_as_recorded` and the F2 test at about line 954; both are expected failures today and must stay expected failures for the same reason.
- now: both build paths to other modules by hand. After those modules move, the tests would fail with FileNotFoundError, which still counts as an expected failure: the pins would go quiet without anyone seeing.
- wanted: each path is found by registry name (the module's `_kitpath.py` serves the lookup). With the expected-failure decorator's effect removed, each test fails with the assertion its docstring describes, not with a missing file (the controller runs this, before and after).
- constraints: no assertion changes; the decorators stay. After this atom, these lines no longer name `new-new/deploy-evidence` or `new-new/change-window`, so M-39 and M-41 have nothing to change in this file.
- check: `SUITE(new-new/deploy-promote)`; the controller's undecorated run of the two tests at BASE and HEAD, with the exception recorded.

### P-10: check_all keeps the integration step's name apart from the runner's registry name
- **Brief.** module: (root)   source file: `check_all.py`   where: the constant `INTEGRATION = "integration"` (line 64) and the five places that use it as a module name: `read_allowed_skips` (`elif fields[1] not in registry:`, line 398), `runnable` (`return name != INTEGRATION and name in registry …`, line 469), `integration_step` (`tool(INTEGRATION, "run_all.py")`, line 530), `profile_setup` (`if s == INTEGRATION or s not in registry`, line 612), `main` (`[s for s in registry if s != INTEGRATION]`, line 698).
- tests: in `guardrails/registry/tests/test_check_all.py`, written first by a test-writer agent (not this atom's implementer): (a) the fixtures that register, stub or copy the runner by its registry name use `check_all.RUNNER` instead of the literal `"integration"`: line 128 (`("integration", "run_all.py")`), lines 136, 138 and 142 (`test_integration_suite_is_not_run_twice`), line 433 (the stub's `name == "integration"`), line 438 (`integration_root`'s `self.module("integration", …)`), line 501 (the folder list of the copy test) and line 508 (its target folder `root / "integration"`); (b) new tests: `read_allowed_skips` accepts a `* | integration | … ` line when no module named `integration` is registered; with `RUNNER` patched to another name, the tests step leaves out that module and runs a module named `integration`, and the integration step runs that module's `run_all.py`; a profile that lists `RUNNER` among its suites is refused. The fixtures' profile steps and allowed-skips lines that say `integration` are the step's name and stay.
- now: one constant is both the step's name (the `steps` entry in `ci-profiles.json`, the suite field of the ten `* | integration |` lines in `allowed-skips.txt`, the step's result rows) and the runner's registry name. `read_allowed_skips` requires the suite field to be a registered module. Renaming the module (R-02) by changing the constant makes every `--profile` run and `ci_matrix.py --check` exit 2 with "unregistered suite 'integration'", and the registry suite fails (rehearsal, D4).
- wanted: a second constant, `RUNNER = "integration"`, the runner's registry name, used at lines 469, 530, 612 and 698. `INTEGRATION` stays the step's name and the allowed-skips key, used where it is now at lines 366, 574, 584 and 708. `read_allowed_skips` accepts the suite `INTEGRATION` without a registry entry (`elif fields[1] != INTEGRATION and fields[1] not in registry:`). The comments say which constant is which. With `RUNNER` still `"integration"`, behaviour does not change.
- constraints: the registry suite gives its baseline count plus the tests this atom adds, all passing, on both interpreters; later atoms compare the registry suite against its count after P-10. `ci_matrix.py --check` exits 0. `ci_matrix.py`:170 (`suite == check_all.INTEGRATION`) is another file and is left (recorded in "Later").
- check: `SUITE(guardrails/registry)`; `GEN`; `python3 -B check_all.py --profile core --only registry` exits 0; `LINT`.

### P-05: the check_all test that copies the test runner finds it through the registry
- **Brief.** module: registry   source file: `guardrails/registry/tests/test_check_all.py`   where: line 508 (`shutil.copy(REPO_ROOT / "new-new" / "_integration" / filename, …)`)
- now: a literal path to the test runner's folder.
- wanted: the folder is found by the registry name `check_all.RUNNER` (P-10), so the test passes wherever the runner lives and whatever its name.
- constraints: same counts. Lines 77, 415 and 547 build `guardrails/registry` inside temporary fixture trees, following the fallback at `check_all.py`:258; line 515 (`REPO_ROOT / "guardrails" / "registry" / "build_registry.py"`) is the real tool. M-01 changes all four; this atom changes none of them.
- check: `SUITE(guardrails/registry)`.

### P-06: the utilities tests find the four nested modules through the registry
- **Brief.** module: utilities   source file: `utilities/tests/test_utilities.py`   where: lines 19-23 (`ROOT / rel` for `github-issues/…`, `markdown-checks/…`, `read-tabular/…`, `glue-job-scaffold/…`)
- now: the tests load the four nested modules' scripts by a path relative to `utilities/`.
- wanted: each is found by registry name, so the tests pass after `markdown-checks`, `read-tabular` and `glue-job-scaffold` leave `utilities/`. (How `gen_docs.py` itself finds `mdtable` is P-09.)
- constraints: same counts.
- check: `SUITE(utilities)`.

### P-07: the ignore rules cover every destination folder before anything moves
- **Brief.** module: (root)   source file: `.gitignore`
- now: `new-new/**/.env` and `new-new/**/.env.local` (lines 25 and 26) name the old folder. When a module leaves `new-new/`, its `.env` file stops being ignored, and a secrets file could be committed.
- wanted: for each of those two patterns, an equivalent pattern exists for every destination folder of this plan (`ai/`, `data/`, `privacy/`, `security/`, `guardrails/`, `delivery/`, `testing/`, `orchestration/`, `reporting/`, `finance/`, `scaffolding/`, `kit/`): 24 lines, appended at the end of the file so that no line number the rows give moves. The existing lines stay until atom C-01. The runner's `out/` line (line 29, `/new-new/_integration/out/`) is not touched here: M-02 changes it, so no duplicate line is left.
- constraints: nothing that is tracked today becomes ignored (`git ls-files -ci --exclude-standard` prints nothing new). This atom has no tests; its check is the commands below, run by the controller.
- check: `IGNORED(<folder>/x/.env)` and `IGNORED(<folder>/x/.env.local)` for each of the twelve folders; `IGNORED(new-new/container-kit/compose/.env)` still holds; `git ls-files -ci --exclude-standard | wc -l` equals the baseline (0).

### P-08: the new-new README's true part moves to the root README, and the file goes
- **Brief.** module: (root)   files: `new-new/README.md` (removed), `README.md` (a new section appended at the end), `next-steps_analysis.md`:67 (the one link to the removed file).
- now: `new-new/README.md` links every `new-new` module by a relative path (69 links). Every move out of `new-new/` breaks one, and the link check, which CI runs, goes red from M-02 on. `next-steps_analysis.md`:67 links it as the "vendor validation notes".
- wanted: what in `new-new/README.md` is still true (what the kit is for, how to start, the module groups, "Segregation, sanitation and quality", "What was NOT executed here") is in a new section at the end of the root README, so that no earlier line of the root README moves (the rows give its line numbers). The section names modules by registry name only: no path into a module folder and no link into one, so no later move touches it. The vendor-validation part has its own heading, and `next-steps_analysis.md`:67 links to it by anchor (`README.md#<anchor>`). `new-new/README.md` is removed.
- constraints: `git diff` of the root README shows only added lines after the last existing line. The reviewer compares the removed file with the new section: nothing true is lost, nothing false is carried.
- check: `LINKS`; `STALE(new-new)` prints no line of the new section (the lines of `README.md` after line 107); `git diff --stat` shows the three files.

### P-09: glue-job-scaffold's gen_docs finds mdtable through the registry
- **Brief.** module: glue-job-scaffold   source file: `utilities/glue-job-scaffold/gen_docs.py`   where: line 14 (`sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mdtable"))`) and the docstring's line 7 ("Tables come from ../mdtable").
- tests: the utilities suite (`GenDocsTest` runs the script).
- now: it finds `mdtable` as a sibling folder. `mdtable/` stays in `utilities/`, so after M-67 the script fails with `ModuleNotFoundError: No module named 'mdtable'` and the utilities suite gets `errors=1` (rehearsal, D3). Neither the move tool, nor `STALE`, nor M-67's check can see this.
- wanted: it finds `mdtable` as `<folder of module "utilities">/mdtable`, through the nearest `registry.json` above the script (a lookup written in this file: the module has no `_kitpath.py`). Where no `registry.json` is found above it (the folder copied alone), it falls back to `../mdtable` beside it, as today. The docstring says so.
- constraints: same counts for the utilities suite on both interpreters.
- check: `SUITE(utilities)`; `python3 -B utilities/glue-job-scaffold/gen_docs.py` with no arguments prints its usage, not an import error; the controller's temp-copy run in which `glue-job-scaffold` is moved to `scaffolding/` and the registry regenerated: the script prints its usage and the utilities suite keeps its counts.

### P-11: the runner's kit-scan tests recognize the runner by its folder, not its registry name
- **Brief.** module: integration   source file: `new-new/_integration/tests/test_kit_scans.py`   where: line 50 (`or name == "integration":`), line 92 (`self.assertIn("integration", MODULES)`), line 149 (`if name == "integration":`).
- tests: the runner's suite itself.
- now: the scan includes, and the house-sections test skips, the runner by its registry name. After R-02 the name is `system_tests_runner`, so line 92 fails and the runner drops out of the scan.
- wanted: the runner is recognized as the module whose folder is this test file's module folder (`Path(__file__).resolve().parent.parent`), whatever its registry name.
- constraints: same counts on both interpreters.
- check: `SUITE(new-new/_integration)`; the controller's temp-copy run in which the module is renamed (`move_module.py integration --rename system_tests_runner --apply`, registry regenerated): the suite keeps its counts.

## Move atoms

Order: as numbered. Folder groups: kit (M-01 to M-03), testing (M-04 to M-06), ai (M-07 to M-17), data (M-18 to M-36), delivery (M-37 to M-44), finance (M-45), guardrails (M-46, M-47), orchestration (M-48 to M-51), privacy (M-52 to M-56), reporting (M-57 to M-66), scaffolding (M-67 to M-80), security (M-81 to M-90). A folder group is pushed and CI must be green before the next group starts. No move needs a later one, and no atom leaves a suite or a link red for the next: where a sibling's path changes, the row corrects it (M-39 corrects `promote.example.json`:22, so deploy-promote's suite stays green from M-39 to M-42).

The Brief of every move atom is its row below, the notes that name it, and this text:

- **Brief (common part).** Move one module with the move tool, and change only the lines the row lists. (1) Preview: `python3 -B $REG/move_module.py <module> --to <folder>` (add `--as <new folder name>` where the To path's last part differs from the From path's) and read every line it reports. (2) Apply the same command with `--apply`. The tool exits 1 when mentions remain (it always reports those under `docs/`); that is expected. Exit 2 is a failure: stop. (3) `python3 -B $REG/build_registry.py --write`. (4) In each line the row lists under "Names the old path", change the path so that it names where its target is after this atom: a path from the root becomes the new path; a relative path (`../x`) becomes the relative path from the file's folder now to the target's folder now; where the row gives the new text ("becomes"), use it exactly. A relative link the move breaks is corrected on its own line, here. Inside the moved module, change only the lines the row marks "own"; that is the one content change allowed inside moved files. Where the row lists `ci-profiles.json` (or the module is `registry`), then run `python3 -B $REG/ci_matrix.py --write`. (5) Commit `move(<folder>): <module>`. Do not edit any other file or line. Stop and report, without fixing, if `STALE(<old path>)` prints a line the row does not list under "Left as is", if `LINKS` reports a broken link, or if a listed line does not hold the path the row says. The preview's other reports are expected: mentions under `docs/`, in the excluded files of `STALE`, and relative `../<folder>` mentions in prose that become true again when both modules have moved; list those in the report.
- check (every move atom): `RENAMES`; `GEN`; `LINT`; `LINKS`; `STALE(<old path>)` prints exactly the row's "Left as is" lines; `RESOLVES` for each line the row marks "RESOLVES"; `SUITE(<new path>)` with the baseline counts (where the module has tests); `SUITE` of each module the row lists under "Used by" (they find this module by name, or read a file in it); and for a row that lists `.gitattributes` or `.gitignore`, `ATTR`/`IGNORED` for each path those lines cover, with the value the baseline recorded.

Paths in "Names the old path" are as they are when the atom runs (a file in a module that moved earlier is at its new path); line numbers are those at `fc3e802`. "own" marks a file inside the moved module. "link" marks a relative markdown link or backticked path the link check reads. "config value" is a relative path a program reads; "prose" is a relative path in a comment, docstring or README sentence that would stay false after all moves. "100%" is the number of the module's files that must be renames at 100% similarity: Files minus the "own" files.

| Atom | Module | From | To | Files | Has tests | 100% | Names the old path (change these lines) | Left as is (STALE prints exactly these) | Used by |
|---|---|---|---|---:|---|---:|---|---|---|
| M-01 | registry | `guardrails/registry` | `kit/registry` | 17 | yes | 13 | `.githooks/pre-commit`:7,9; `README.md`:65,66,69; `check_all.py`:258; `standards/MOVING-AND-RENAMING-MODULES.md`:5,8,9,10,11,19,20,30; `kit/registry/README.md`:9,10 (own); `kit/registry/ci_matrix.py`:37,96 (own); `kit/registry/tests/test_ci_matrix.py`:14 (own; split string `"guardrails" / "registry"`); `kit/registry/tests/test_ci_matrix.py`:18,63 (own); `kit/registry/tests/test_check_all.py`:77,415,515,547 (own; split string `"guardrails" / "registry"` becomes `"kit" / "registry"`; lines move with P-01 and P-10, find them by this text); `libs/budgets/README.md`:22; `libs/content-pins/README.md`:20; `libs/data-classes/README.md`:33; `libs/outbound-privacy/README.md`:28; `libs/rows/README.md`:59; `libs/spend/README.md`:21; `libs/temporaries/README.md`:25; `new stuff/column-classify/README.md`:90; `new stuff/report-pin/README.md`:92; `new-new/artifact-attest/README.md`:91; `new-new/catalog-diff/README.md`:62; `new-new/data-profile/README.md`:96; `new-new/dq-assert/README.md`:101; `new-new/feature-flags/README.md`:122; `new-new/git-hooks/README.md`:92; `new-new/llm-client/README.md`:144; `new-new/mask-clone/README.md`:154; `new-new/project-forge/README.md`:142; `new-new/prompt-registry/README.md`:74; `new-new/redact/README.md`:193; `new-new/safe-extract/README.md`:118; `new-new/sanitize/README.md`:156; `new-new/sql-migrate/README.md`:124; `new-new/tenant-isolation/README.md`:142; `next-steps_analysis.md`:193 (link) | - | every check (GEN, LINT, check_all) |
| M-02 | integration | `new-new/_integration` | `kit/system_tests_runner` | 27 | yes | 26 | `.gitignore`:28,29; `kit/registry/FORMAT.md`:48; `kit/system_tests_runner/README.md`:16,17,18,19,20,55 (own; `_integration/` becomes `kit/system_tests_runner/`, run from the repository root); `libs/ground-rules/README.md`:51; `libs/testgate/README.md`:43; `new-new/service-skeleton/README.md`:113; `standards/ACTION-PINNING.md`:7; `next-steps_analysis.md`:141 (link) | - | registry (P-05) |
| M-03 | markdown-checks | `utilities/markdown-checks` | `kit/markdown-checks` | 3 | no | 3 | none | - | utilities (P-06); LINKS finds it by name |
| M-04 | devtools | `devtools` | `testing/devtools` | 47 | yes | 43 | `.claude/agents/repo-miner-orchestrator.md`:68; `README.md`:14,51; `README.md`:45 (and `-t .` becomes `-t testing`); `standards/ACTION-PINNING.md`:7; `llmkit/README.md`:113; `xlkit/README.md`:35; `testing/devtools/README.md`:7,10,11 (own); `testing/devtools/README.md`:18 (own; and `-t .` becomes `-t testing`); `testing/devtools/check_map.py`:26 (own); `testing/devtools/library_checklist.py`:18 (own); `testing/devtools/skills/test-writer/SKILL.md`:8 (own) | `kit/registry/allowed-skips.txt`:21 (a dated record of how the list was collected); `new-new/repo-bootstrap/tests/test_repo_bootstrap.py`:110 (asserts the template's text, which names the generated project's layout) | xlkit (P-02); integration; SUITE finds it by name |
| M-05 | contract-check | `new-new/contract-check` | `testing/contract-check` | 13 | yes | 13 | none | - | integration |
| M-06 | golden-run | `new-new/golden-run` | `testing/golden-run` | 7 | yes | 7 | `kit/system_tests_runner/README.md`:20 (`golden-run/golden_run.py` becomes `testing/golden-run/golden_run.py`) | - | integration |
| M-07 | agent-loop | `new-new/agent-loop` | `ai/agent-loop` | 13 | yes | 12 | `ai/agent-loop/agent-loop.example.json`:3,17 (own; config value: `../llm-client/llm-client.example.json` becomes `../../new-new/llm-client/llm-client.example.json`, `../injection-pack/injection_pack.py` becomes `../../new-new/injection-pack/injection_pack.py`); `next-steps_analysis.md`:129 (link) | - | integration |
| M-08 | injection-pack | `new-new/injection-pack` | `ai/injection-pack` | 19 | yes | 19 | `ai/agent-loop/agent-loop.example.json`:17 (config value: `../../new-new/injection-pack/injection_pack.py` becomes `../injection-pack/injection_pack.py`) | - | integration |
| M-09 | llm-audit | `new-new/llm-audit` | `ai/llm-audit` | 8 | yes | 8 | none | - | agent-loop, llm-client, project-forge |
| M-10 | llm-client | `new-new/llm-client` | `ai/llm-client` | 24 | yes | 24 | `ai/agent-loop/agent-loop.example.json`:3 (config value: `../../new-new/llm-client/llm-client.example.json` becomes `../llm-client/llm-client.example.json`); `new-new/llm-eval/llm-eval.example.json`:4 (config value: `../llm-client/llm-client.example.json` becomes `../../ai/llm-client/llm-client.example.json`); `next-steps_analysis.md`:115 (link) | `libs/spend/tests/test_ledger.py`:29,156 (records where code came from; history) | agent-loop, injection-pack, integration, llm-audit, llm-eval, llmkit, project-forge, rag-lite, structured-output, workflow-runner |
| M-11 | llm-eval | `new-new/llm-eval` | `ai/llm-eval` | 16 | yes | 15 | `ai/llm-eval/llm-eval.example.json`:5,6 (own; config value: `../prompt-registry/prompts` becomes `../../new-new/prompt-registry/prompts`, `../prompt-registry/prompts.lock.json` becomes `../../new-new/prompt-registry/prompts.lock.json`); `next-steps_analysis.md`:115,135 (link); `new-v3/capabilities/README.md`:123 (link) | - | integration |
| M-12 | llmkit | `llmkit` | `ai/llmkit` | 74 | yes | 73 | `.claude/agents/repo-miner-orchestrator.md`:68; `README.md`:9; `README.md`:41 (and `-t .` becomes `-t ai`); `libs/pricing/README.md`:18; `ai/llmkit/README.md`:7 (own; and `put this repo on `PYTHONPATH`` becomes `put `ai/` on `PYTHONPATH``); `ai/llmkit/README.md`:110 (own; and `-t .` becomes `-t ai`); `ai/llmkit/README.md`:113 (own); `next-steps_analysis.md`:71,115 (link) | `libs/promptcache/tests/test_promptcache.py`:41 (records where code came from; history); `libs/spend/tests/test_memory.py`:23 (records where code came from; history); `new-new/structured-output/README.md`:56 (records where code came from; history); `new-new/structured-output/tests/test_extract_envelope.py`:1 (records where code came from; history) | agent-loop, finkit (P-03), integration, rag-lite |
| M-13 | mcp-stdio | `new-new/mcp-stdio` | `ai/mcp-stdio` | 18 | yes | 18 | none | - | - |
| M-14 | model-registry-drift | `new-new/model-registry-drift` | `ai/model-registry-drift` | 23 | yes | 23 | none | - | - |
| M-15 | prompt-registry | `new-new/prompt-registry` | `ai/prompt-registry` | 12 | yes | 12 | `ai/llm-eval/llm-eval.example.json`:5,6 (config value: `../../new-new/prompt-registry/prompts` becomes `../prompt-registry/prompts`, `../../new-new/prompt-registry/prompts.lock.json` becomes `../prompt-registry/prompts.lock.json`) | - | llm-eval |
| M-16 | rag-lite | `new-new/rag-lite` | `ai/rag-lite` | 19 | yes | 19 | `next-steps_analysis.md`:109,135 (link) | - | integration |
| M-17 | structured-output | `new-new/structured-output` | `ai/structured-output` | 12 | yes | 12 | none | - | agent-loop, integration, llm-eval, llmkit, mcp-stdio |
| M-18 | read-tabular | `utilities/read-tabular` | `data/read-tabular` | 2 | no | 2 | none | - | utilities (P-06) |
| M-19 | api-pull | `new-new/api-pull` | `data/api-pull` | 7 | yes | 7 | none | - | - |
| M-20 | backfill-plan | `new-new/backfill-plan` | `data/backfill-plan` | 9 | yes | 8 | `data/backfill-plan/README.md`:15 (own; link) | - | - |
| M-21 | catalog-comments | `new-new/catalog-comments` | `data/catalog-comments` | 12 | yes | 12 | none | - | - |
| M-22 | catalog-diff | `new-new/catalog-diff` | `data/catalog-diff` | 14 | yes | 14 | none | - | integration |
| M-23 | data-profile | `new-new/data-profile` | `data/data-profile` | 11 | yes | 11 | none | - | integration |
| M-24 | dq-assert | `new-new/dq-assert` | `data/dq-assert` | 13 | yes | 13 | `next-steps_analysis.md`:115 (link) | - | - |
| M-25 | kb-id | `new stuff/kb-id` | `data/kb-id` | 3 | no | 2 | `data/catalog-comments/README.md`:49; `new stuff/knowledge-pack/README.md`:145 (link); `data/kb-id/README.md`:98,99 (own; backticked path with a space; RESOLVES: `../knowledge-pack` becomes `../../new stuff/knowledge-pack`, `../column-classify` becomes `../../new stuff/column-classify`) | - | - |
| M-26 | lineage | `lineage graph` | `data/lineage` | 62 | yes | 62 | `.gitattributes`:6,7,8,9,10; `.gitignore`:10,11,12,13,14; `README.md`:16,46,56 | `kit/markdown-checks/check-body-links.py`:103 (an example of a folder name with a space); `testing/devtools/library_checklist.py`:145 (an example of a folder name with a space) | dag-spec, integration |
| M-27 | load-patterns | `new-new/load-patterns` | `data/load-patterns` | 17 | yes | 17 | `data/backfill-plan/README.md`:15 (link) | - | integration |
| M-28 | query-profile | `new-new/query-profile` | `data/query-profile` | 12 | yes | 12 | none | - | - |
| M-29 | recon | `new-new/recon` | `data/recon` | 14 | yes | 14 | `reports/reference-compare/reference_compare.py`:9 | - | - |
| M-30 | restore-drill | `new-new/restore-drill` | `data/restore-drill` | 9 | yes | 9 | none | - | - |
| M-31 | sanitize | `new-new/sanitize` | `data/sanitize` | 11 | yes | 11 | none | - | integration |
| M-32 | schema-contract | `new-new/schema-contract` | `data/schema-contract` | 7 | yes | 7 | none | - | - |
| M-33 | sql-lint | `new-new/sql-lint` | `data/sql-lint` | 14 | yes | 14 | `new-v3/capabilities/README.md`:181 (link) | `libs/ground-rules/tests/test_v3_ledger.py`:146 (a path inside a fixture tree) | integration, load-patterns |
| M-34 | sql-migrate | `new-new/sql-migrate` | `data/sql-migrate` | 22 | yes | 22 | none | - | integration |
| M-35 | synth-data | `new-new/synth-data` | `data/synth-data` | 5 | yes | 5 | none | - | integration |
| M-36 | xlkit | `xlkit` | `data/xlkit` | 15 | yes | 14 | `README.md`:11; `README.md`:43 (and `-t .` becomes `-t data`); `data/xlkit/README.md`:5 (own; and `put this repo on `PYTHONPATH`` becomes `put `data/` on `PYTHONPATH``); `data/xlkit/README.md`:34 (own; and `-t .` becomes `-t data`); `data/xlkit/README.md`:35 (own); `next-steps_analysis.md`:103 (link) | - | - |
| M-37 | artifact-attest | `new-new/artifact-attest` | `delivery/artifact-attest` | 10 | yes | 10 | `new-new/container-kit/README.md`:98 (link); `new-new/supply-chain-check/README.md`:101 (link) | - | - |
| M-38 | change-detect | `new-new/change-detect` | `delivery/change-detect` | 11 | yes | 11 | none | - | - |
| M-39 | change-window | `new-new/change-window` | `delivery/change-window` | 8 | yes | 8 | `new-new/deploy-promote/promote.example.json`:22 (config value: `../change-window/change-window.example.json` becomes `../../delivery/change-window/change-window.example.json`) | - | deploy-promote |
| M-40 | ci-entrypoint | `new-new/ci-entrypoint` | `delivery/ci-entrypoint` | 21 | yes | 21 | `README.md`:106 | - | pipeline-lint, project-forge |
| M-41 | deploy-evidence | `new-new/deploy-evidence` | `delivery/deploy-evidence` | 20 | yes | 20 | none | - | deploy-promote, integration, segregation-check |
| M-42 | deploy-promote | `new-new/deploy-promote` | `delivery/deploy-promote` | 11 | yes | 10 | `delivery/deploy-promote/promote.example.json`:21 (own; config value: `../smoke-probe/smoke_probe.py` becomes `../../new-new/smoke-probe/smoke_probe.py`); `next-steps_analysis.md`:141 (link) | - | integration |
| M-43 | release-version | `new-new/release-version` | `delivery/release-version` | 10 | yes | 10 | none | - | git-hooks |
| M-44 | smoke-probe | `new-new/smoke-probe` | `delivery/smoke-probe` | 10 | yes | 10 | `.gitattributes`:17; `delivery/deploy-promote/promote.example.json`:21 (config value: `../../new-new/smoke-probe/smoke_probe.py` becomes `../smoke-probe/smoke_probe.py`) | - | integration |
| M-45 | finkit | `finkit` | `finance/finkit` | 17 | yes | 15 | `.gitattributes`:16; `README.md`:10; `README.md`:42 (and `-t .` becomes `-t finance`); `ai/llmkit/README.md`:71; `finance/finkit/README.md`:5 (own; and `put this repo on `PYTHONPATH`` becomes `put `finance/` on `PYTHONPATH``); `finance/finkit/README.md`:13 (own); `finance/finkit/README.md`:18 (own; and `-t .` becomes `-t finance`); `finance/finkit/companies.py`:4 (own); `next-steps_analysis.md`:51 (link) | - | - |
| M-46 | claude-hooks | `claude-hooks` | `guardrails/claude-hooks` | 41 | yes | 40 | `.gitignore`:3,4,5; `README.md`:12,13,44,55,106; `ai/llmkit/README.md`:103; `evidence-fetchers/README.md`:35; `evidence-fetchers/fetch_object_ddl.js`:37; `guardrails/claude-hooks/README.md`:69,122 (own) | - | claude-project-bootstrap; through secrets-scan: git-hooks, integration, project-forge; through sql-and-write-gates: agent-loop, dq-assert, recon |
| M-47 | git-hooks | `new-new/git-hooks` | `guardrails/git-hooks` | 12 | yes | 12 | none | - | - |
| M-48 | dag-spec | `new-new/dag-spec` | `orchestration/dag-spec` | 11 | yes | 11 | none | - | integration |
| M-49 | notify | `new-new/notify` | `orchestration/notify` | 15 | yes | 14 | `orchestration/notify/README.md`:75,115 (own; link) | - | - |
| M-50 | webhook-intake | `new-new/webhook-intake` | `orchestration/webhook-intake` | 15 | yes | 14 | `orchestration/notify/README.md`:75 (link); `orchestration/webhook-intake/webhook-intake.example.json`:26 (own; config value: `../workflow-runner/workflow_runner.py` becomes `../../new-new/workflow-runner/workflow_runner.py`) | - | - |
| M-51 | workflow-runner | `new-new/workflow-runner` | `orchestration/workflow-runner` | 16 | yes | 15 | `orchestration/notify/README.md`:115 (link); `next-steps_analysis.md`:123 (link); `orchestration/webhook-intake/webhook-intake.example.json`:26 (config value: `../../new-new/workflow-runner/workflow_runner.py` becomes `../workflow-runner/workflow_runner.py`); `orchestration/workflow-runner/README.md`:5,88 (own; prose: `../llm-client` becomes `../../ai/llm-client`) | - | integration, webhook-intake |
| M-52 | column-classify | `new stuff/column-classify` | `privacy/column-classify` | 7 | yes | 7 | `data/data-profile/README.md`:52,92; `data/dq-assert/README.md`:59; `data/sanitize/README.md`:52,151; `kit/system_tests_runner/tests/test_seam_column_classify.py`:4; `kit/system_tests_runner/README.md`:62 (and `(in `new stuff/`)` becomes `(in `privacy/`)`); `new-new/tenant-isolation/README.md`:70; `data/kb-id/README.md`:99 (backticked path with a space; RESOLVES: `../../new stuff/column-classify` becomes `../../privacy/column-classify`) | - | data-profile, dq-assert, integration, llm-client, mask-clone, redact, safe-extract, sanitize, tenant-isolation |
| M-53 | mask-clone | `new-new/mask-clone` | `privacy/mask-clone` | 11 | yes | 11 | none | - | integration |
| M-54 | redact | `new-new/redact` | `privacy/redact` | 6 | yes | 6 | `ai/llm-audit/README.md`:62 (prose: `../redact` becomes `../../privacy/redact`) | - | integration, llm-client, llm-eval, outbound-privacy, registry |
| M-55 | safe-extract | `new-new/safe-extract` | `privacy/safe-extract` | 6 | yes | 6 | none | - | integration |
| M-56 | tenant-isolation | `new-new/tenant-isolation` | `privacy/tenant-isolation` | 11 | yes | 9 | `privacy/tenant-isolation/README.md`:39,126,137 (own; link); `new-new/access-policy-test/README.md`:25,103 (link); `privacy/tenant-isolation/README.md`:52 (own; prose: `../sql-migrate` becomes `../../data/sql-migrate`); `privacy/tenant-isolation/tenant_isolation.py`:41 (own; prose: `../sql-migrate` becomes `../../data/sql-migrate`) | - | - |
| M-57 | evidence-fetchers | `evidence-fetchers` | `reporting/evidence-fetchers` | 16 | yes | 14 | `.gitignore`:9; `README.md`:15,47,57; `kit/registry/ci-profiles.json`:11; `reporting/evidence-fetchers/README.md`:17,33 (own); `reporting/evidence-fetchers/fetch_object_ddl.js`:37 (own; prose: `../guardrails/claude-hooks/kit` becomes `../../guardrails/claude-hooks/kit`) | - | registry |
| M-58 | finance | `reports/finance` | `reporting/finance-report` | 13 | no | 10 | `README.md`:18,58; `kit/registry/ci-profiles.json`:10; `reporting/finance-report/README.md`:3,144,165 (own; link); `reporting/finance-report/test/cli.test.js`:2 (own; prose: `../../finance/test` becomes `../../finance-report/test`); `reporting/finance-report/test/safety.test.js`:2 (own; prose: `../../finance/test` becomes `../../finance-report/test`); `reports/root-cause/test/cli.test.js`:2 (prose: `../../finance/test` becomes `../../finance-report/test`); `reports/root-cause/test/safety.test.js`:2 (prose: `../../finance/test` becomes `../../finance-report/test`) | - | registry |
| M-59 | handover-pack | `new-new/handover-pack` | `reporting/handover-pack` | 7 | yes | 7 | none | - | - |
| M-60 | knowledge-pack | `new stuff/knowledge-pack` | `reporting/knowledge-pack` | 6 | yes | 6 | `data/kb-id/README.md`:98 (backticked path with a space; RESOLVES: `../../new stuff/knowledge-pack` becomes `../../reporting/knowledge-pack`) | - | - |
| M-61 | md2docx | `reports/md2docx` | `reporting/md2docx` | 6 | no | 5 | `README.md`:19,59; `kit/registry/ci-profiles.json`:10; `reporting/md2docx/README.md`:6,14,26 (own) | - | registry |
| M-62 | reference-compare | `reports/reference-compare` | `reporting/reference-compare` | 3 | yes | 3 | `README.md`:20,60; `data/restore-drill/README.md`:46; `data/restore-drill/restore-drill.example.json`:14 (config value: `../../reports/reference-compare/reference_compare.py` becomes `../../reporting/reference-compare/reference_compare.py`); `next-steps_analysis.md`:97,214 (link) | - | recon, restore-drill |
| M-63 | report-pin | `new stuff/report-pin` | `reporting/report-pin` | 6 | yes | 6 | `new-new/CONVENTIONS.md`:18; `privacy/safe-extract/README.md`:113 (backticked path with a space; RESOLVES: `../../new stuff/report-pin` becomes `../../reporting/report-pin`) | - | - |
| M-64 | report-profile | `reports/report-profile` | `reporting/report-profile` | 4 | yes | 4 | `.gitattributes`:11; `README.md`:21,60 | - | - |
| M-65 | report-registry | `reports/report-registry` | `reporting/report-registry` | 15 | yes | 15 | `.gitattributes`:12; `.gitignore`:15; `README.md`:22,60; `next-steps_analysis.md`:83 (link) | - | - |
| M-66 | root-cause | `reports/root-cause` | `reporting/root-cause` | 11 | no | 11 | `README.md`:17,58; `kit/registry/ci-profiles.json`:10; `reporting/finance-report/README.md`:3,144,165 (link) | - | registry |
| M-67 | glue-job-scaffold | `utilities/glue-job-scaffold` | `scaffolding/glue-job-scaffold` | 4 | no | 4 | `.gitattributes`:13 | - | utilities (P-06, P-09) |
| M-68 | adr-log | `new-new/adr-log` | `scaffolding/adr-log` | 11 | yes | 11 | none | - | - |
| M-69 | ci-oidc-federation | `new-new/ci-oidc-federation` | `scaffolding/ci-oidc-federation` | 34 | yes | 34 | none | - | - |
| M-70 | claude-project-bootstrap | `new-new/claude-project-bootstrap` | `scaffolding/claude-project-bootstrap` | 23 | yes | 23 | none | - | - |
| M-71 | config-contract | `new-new/config-contract` | `scaffolding/config-contract` | 14 | yes | 13 | `scaffolding/config-contract/README.md`:70 (own; link); `new-new/secret-adapter/README.md`:18 (link) | - | - |
| M-72 | container-kit | `new-new/container-kit` | `scaffolding/container-kit` | 25 | yes | 24 | `scaffolding/container-kit/README.md`:98 (own; link); `new-new/supply-chain-check/README.md`:102 (link); `delivery/artifact-attest/gitlab/.gitlab-ci.yml`:3 (prose: `../../container-kit` becomes `../../../scaffolding/container-kit`) | - | integration, supply-chain-check |
| M-73 | env-doctor | `new-new/env-doctor` | `scaffolding/env-doctor` | 7 | yes | 7 | none | - | - |
| M-74 | feature-flags | `new-new/feature-flags` | `scaffolding/feature-flags` | 12 | yes | 12 | none | - | - |
| M-75 | log-kit | `new-new/log-kit` | `scaffolding/log-kit` | 16 | yes | 16 | none | - | - |
| M-76 | project-forge | `new-new/project-forge` | `scaffolding/project-forge` | 91 | yes | 91 | `standards/ACTION-PINNING.md`:5; `next-steps_analysis.md`:56,109 (link) | - | integration |
| M-77 | repo-bootstrap | `new-new/repo-bootstrap` | `scaffolding/repo-bootstrap` | 26 | yes | 26 | `testing/devtools/README.md`:13; `testing/devtools/templates/README.md`:9 | - | - |
| M-78 | secret-adapter | `new-new/secret-adapter` | `scaffolding/secret-adapter` | 10 | yes | 10 | `scaffolding/config-contract/README.md`:70 (link) | - | - |
| M-79 | service-skeleton | `new-new/service-skeleton` | `scaffolding/service-skeleton` | 26 | yes | 26 | none | - | integration |
| M-80 | tf-bootstrap | `new-new/tf-bootstrap` | `scaffolding/tf-bootstrap` | 31 | yes | 31 | none | - | supply-chain-check |
| M-81 | access-policy-test | `new-new/access-policy-test` | `security/access-policy-test` | 9 | yes | 9 | `privacy/tenant-isolation/README.md`:39,126,137 (link) | - | - |
| M-82 | access-review | `new-new/access-review` | `security/access-review` | 26 | yes | 25 | `security/access-review/README.md`:121 (own; prose: `../deploy-evidence` becomes `../../delivery/deploy-evidence`) | - | integration |
| M-83 | credential-rotation | `new-new/credential-rotation` | `security/credential-rotation` | 13 | yes | 13 | none | - | - |
| M-84 | drift-watch | `new-new/drift-watch` | `security/drift-watch` | 10 | yes | 10 | none | - | - |
| M-85 | egress-allowlist | `new-new/egress-allowlist` | `security/egress-allowlist` | 16 | yes | 15 | `security/egress-allowlist/mirrors/terraform.rc`:3 (own; prose: `../../tf-bootstrap` becomes `../../../scaffolding/tf-bootstrap`) | - | - |
| M-86 | naming-tagging | `new-new/naming-tagging` | `security/naming-tagging` | 14 | yes | 14 | none | - | - |
| M-87 | pipeline-lint | `new-new/pipeline-lint` | `security/pipeline-lint` | 17 | yes | 17 | `delivery/ci-entrypoint/README.md`:89; `standards/ACTION-PINNING.md`:5 | - | change-detect, devtools, integration |
| M-88 | policy-check | `new-new/policy-check` | `security/policy-check` | 18 | yes | 18 | none | - | drift-watch |
| M-89 | segregation-check | `new-new/segregation-check` | `security/segregation-check` | 45 | yes | 43 | `security/segregation-check/README.md`:36,61,81 (own; prose: `../deploy-evidence/evidence/ledger.jsonl` becomes `../../delivery/deploy-evidence/evidence/ledger.jsonl`, `../redact` becomes `../../privacy/redact`, `../deploy-evidence` becomes `../../delivery/deploy-evidence`); `security/segregation-check/segregation_check.py`:15 (own; prose: `../redact` becomes `../../privacy/redact`); `delivery/deploy-evidence/README.md`:105 (prose: `../segregation-check` becomes `../../security/segregation-check`) | - | integration |
| M-90 | supply-chain-check | `new-new/supply-chain-check` | `security/supply-chain-check` | 33 | yes | 33 | `scaffolding/container-kit/README.md`:98 (link) | - | artifact-attest, project-forge |

Notes that are part of the Brief of the atoms they name:

- **M-01 registry.** The tooling moves itself: run the preview and the apply from the old path; every later command uses `kit/registry`. All of the row's lines are in this one atom because the repository does not work between them. The "split string" lines are invisible to the tool and to `STALE`; two of them are not fixture lines: `kit/registry/tests/test_ci_matrix.py`:14 (`sys.path.insert(0, str(REPO_ROOT / "guardrails" / "registry"))`) and `kit/registry/tests/test_check_all.py`:515 (`REPO_ROOT / "guardrails" / "registry" / "build_registry.py"`, the real tool; its line number moves with P-01 and P-10, so find it by this text); each becomes `"kit" / "registry"`. `check_all.py`:258 is the fallback string `"guardrails/registry"` in `registry_folder` (its line moves with P-10; find it by this text). The 25 module READMEs say "`_kitpath.py` is a copy of `guardrails/registry/_kitpath.py`" (or `_libpath.py`). The fixture lines 77, 415 and 547 of `test_check_all.py` build `"guardrails" / "registry"` inside temporary trees; they follow the fallback at `check_all.py`:258 (the folder `check_all.py` reads for a registry without a `registry` module), so they become `"kit" / "registry"` with it. After this atom `guardrails/` is empty until M-46.
- **M-02 integration.** `--to kit --as system_tests_runner`. The module's name is still `integration` after this atom (the rename is R-02). Its tests reach `packs/` with `HERE.parents[2]`: the depth is unchanged. `.gitignore`:29 `/new-new/_integration/out/` becomes `/kit/system_tests_runner/out/` here (P-07 does not add it); its check includes `IGNORED(kit/system_tests_runner/out/RESULTS.md)`.
- **M-04 devtools.** `check_all.py` finds `run_tests.py` by registry name (`check_all.py`:447 is a name, not a path, and stays). After this atom the `SUITE` command uses `testing/devtools`. Its suite is package-style, so the README test commands change `-t .` to `-t testing` (measured: `-t .` gives errors=6, `-t testing` passes).
- **M-12 llmkit, M-36 xlkit, M-45 finkit.** Package-style suites: they depend on P-01 (and P-02, P-03). In both the root README and the module's own README, the test command's `-t .` becomes `-t ai`, `-t data` or `-t finance` (measured with `-t .`: llmkit errors=28, finkit errors=5, xlkit errors=5), and the sentence "put this repo on `PYTHONPATH`" becomes "put `ai/` (`data/`, `finance/`) on `PYTHONPATH`".
- **M-25 kb-id, M-52 column-classify, M-60 knowledge-pack, M-63 report-pin.** A backticked relative path that runs through `new stuff/` holds a space, which the link check cannot read; the row marks each such line "RESOLVES", and the controller checks it with `RESOLVES`. M-25 writes `../../new stuff/knowledge-pack/` and `../../new stuff/column-classify/` into kb-id's README; M-60 and M-52 then correct them, and `STALE` shows them to those atoms.
- **M-26 lineage.** `--to data --as lineage` (the folder `lineage graph` loses its space; the nested `catalog-harvest` moves with it). `.gitattributes` and `.gitignore` each name five paths under it; `README.md` links it as `lineage%20graph`. Two comments use `lineage graph/` as an example of a folder name with a space; they are not paths of this module and stay.
- **M-39 change-window, M-42 deploy-promote, M-44 smoke-probe.** `new-new/deploy-promote/promote.example.json` names both siblings by relative path, and deploy-promote's suite checks that the change-window config exists (`HookTest.test_example_change_window_config_exists`). M-39 corrects line 22, so the suite stays green; at M-42 that line still resolves and is left. Line 21 (`../smoke-probe/…`) breaks at M-42 and is restored at M-44.
- **M-46 claude-hooks.** Its two nested modules move with it. `.gitignore` names three paths under it; `guardrails/claude-hooks/README.md` gives install and test commands that spell the folder. `ci-profiles.json` names the module only by name and is not changed.
- **M-57 evidence-fetchers, M-58 finance, M-61 md2docx, M-66 root-cause.** `kit/registry/ci-profiles.json` holds `cd evidence-fetchers` (line 11, five times) and `cd reports/finance`, `cd reports/root-cause`, `cd reports/md2docx` (line 10). Each of these atoms corrects its own strings and runs `ci_matrix.py --write`, so the node-reports and evidence jobs and the registry suite's `test_ci_matrix` stay green (rehearsal, D2). Line 10 is shared by three atoms: each changes only its own module's string.
- **M-58 finance.** `--to reporting --as finance-report`; the module's name is still `finance` after this atom (the rename is R-01).
- **M-67 glue-job-scaffold.** Depends on P-09: after it, `gen_docs.py` finds `mdtable` by registry name, and the utilities suite (its user) keeps its counts.

## Rename atoms (after all moves)

### R-01: the finance report generator's module name becomes finance-report
- **Brief.** `python3 -B kit/registry/move_module.py finance --rename finance-report` (preview, then `--apply`); `build_registry.py --write`. The old name stays as an alias. Change each `depends_on` or pack entry that uses the old name (the rehearsal found none). Commit `rename: finance to finance-report`.
- check: `GEN`; `LINT`; `python3 -B -c` resolving both names through the registry helper gives the same folder; `git grep -n '"finance"' -- '*.json'` shows only the alias line in `registry.json` and the module's `aliases` (listed in the report).

### R-02: the whole-kit test runner's module name becomes system_tests_runner
- **Brief.** `python3 -B kit/registry/move_module.py integration --rename system_tests_runner` (preview, then `--apply`); `build_registry.py --write`. The old name stays as an alias. Then change two lines: in `check_all.py`, the `RUNNER` constant P-10 added (`RUNNER = "integration"`) becomes `RUNNER = "system_tests_runner"`; in `kit/system_tests_runner/golden-drift.json`:38, the drift-group member `"integration:_kitpath.py"` becomes `"system_tests_runner:_kitpath.py"`. Nothing else changes: `INTEGRATION`, the `STEPS` entry, the `integration` entries in the profiles' `steps`, the suite name `integration` in `allowed-skips.txt` and `check_all.py`'s docstring are the step's name, and P-10 made them independent of the module's name; P-11 made the runner's own tests independent of it. Commit `rename: integration to system_tests_runner`.
- check: `GEN` (`ci_matrix.py --check` exits 0); `python3 -B check_all.py --profile core --only registry` exits 0; `LINT`, which prints no deprecated-name note; `SUITE(kit/registry)` and `SUITE(kit/system_tests_runner)` with baseline counts on both interpreters (the rehearsal of the first version saw the 3.9 registry run hang after its R-02; it must finish); `python3 -B testing/golden-run/golden_run.py drift --config kit/system_tests_runner/golden-drift.json` (the path the registry gives for `golden-run`) exits 0 and prints no deprecated-name note.

## Closing atoms

They run in this order: C-01, C-02a, C-02b, C-02c, C-03, C-04. Each is one file (C-04: none).

### C-01: the old ignore lines are removed, and the old folders are gone
- **Brief.** source file: `.gitignore`. Remove the `new-new/` lines P-07 kept (lines 24-26 at `fc3e802`: the comment and the two `.env` patterns). Every `.gitattributes` line was corrected by its move, so that file is not touched. Then show that `git ls-files` has no path under `new-new/`, `new stuff/`, `reports/`, `lineage graph/`, `evidence-fetchers/`, `claude-hooks/`, `devtools/`, `llmkit/`, `finkit/`, `xlkit/` or `guardrails/registry/`, except `new-new/CONVENTIONS.md`, which stays until C-02a. `guardrails/` remains, with `claude-hooks` and `git-hooks` in it.
- check: the `git ls-files` listing; `git ls-files -ci --exclude-standard | wc -l` equals the baseline; every `IGNORED` and `ATTR` value of the baseline still holds at its new path.

### C-02a: the conventions document moves to standards/
- **Brief.** source file: `new-new/CONVENTIONS.md`. A document move: `git mv new-new/CONVENTIONS.md standards/CONVENTIONS.md`. No file links it by path (`new-new/README.md`:19 was the only one, and P-08 removed it); the other mentions say "CONVENTIONS.md" without a path. In the moved file, line 1 (`# new-new module conventions`) becomes `# Module conventions`, lines 3 and 7 (modules live in `new-new/<module-name>/`) say where modules live now (in a layout folder, `<folder>/<module-name>/`), and line 54's `_integration/tests/test_manifests.py` becomes `kit/system_tests_runner/tests/test_manifests.py`. After this `new-new/` does not exist.
- check: `LINKS`; `STALE(new-new)` prints exactly the lines C-02c's check lists, plus `scaffolding/project-forge/README.md`:6 and `scaffolding/project-forge/forge.py`:2 (C-02b and C-02c change them).

### C-02b: project-forge's README stops naming new-new/
- **Brief.** source file: `scaffolding/project-forge/README.md`. In line 6, "composes the other `new-new/` modules" becomes "composes the other kit modules".
- check: `LINKS`; `STALE(new-new)` prints exactly the lines C-02c's check lists, plus `scaffolding/project-forge/forge.py`:2 (C-02c changes it).

### C-02c: project-forge's docstring stops naming new-new
- **Brief.** source file: `scaffolding/project-forge/forge.py`. In line 2, the docstring's "composes the new-new toolkit modules" becomes "composes the kit modules".
- check: `SUITE(scaffolding/project-forge)`; `LINKS`; `STALE(new-new)` prints exactly: `.claude/agents/repo-miner-orchestrator.md`:67 (a pattern for leaked citations in mined reports), `libs/holder-lock/README.md`:9 (where the test once looked), `libs/spend/tests/test_ledger.py`:29,156 (history), `libs/ground-rules/tests/test_v3_ledger.py`:146 (a fixture tree's path), `kit/system_tests_runner/run_all.py`:307 (a report title, `"# new-new kit results"`), `kit/system_tests_runner/tests/test_seam_column_classify.py`:4 (a prose remnant, "lives outside new-new"), `kit/system_tests_runner/tests/test_registry_seams.py`:30,81 (two fixture trees) and `guardrails/claude-hooks/tests/test_kit_rules.py`:148 (a temp repo's path in a test).

### C-03: the root README says where things are
- **Brief.** source file: `README.md`. A "Layout" section with the folder table of this plan; every command in a fenced block names a path that exists.
- check: `LINKS`; `.superpowers/sdd/layout/readme-command-paths.py`, written once, before C-03, by an agent other than the controller, and run by the controller: it extracts every path-shaped argument from the fenced `sh` blocks of the root README and each module README, each taken relative to the repository root or to the README's folder. For the root README it reports none that do not exist; for module READMEs the same script, run at the base and at the head with module paths mapped, reports no argument that existed at the base and does not at the head.

### C-04: the generated workflow names what exists (a check; nothing is left to edit)
- **Brief.** No file changes: the four rows that move a folder named in a `ci-profiles.json` `cd` string (M-57, M-58, M-61, M-66) corrected it and regenerated the workflow. C-04 has no implementer. The controller runs the check; the reviewer and the adversary read its output and the head's `ci-profiles.json` and `.github/workflows/ci.yml`. Anything wrong gets a forward fix atom.
- check: `GEN`; every `cd <path>` in `kit/registry/ci-profiles.json` names an existing folder, and every suite name in it is a registered module; `python3 -B security/pipeline-lint/pipeline_lint.py` (the path the registry gives for `pipeline-lint`) on `.github/workflows/ci.yml` reports nothing; CI green on the push.

## When a CI run is red

The group's atoms are all closed, so nothing is reverted. The controller finds the atom whose change the failure points at and opens a forward fix atom (`F-<n>`, one file, its own three seats, the checks of the atom it repairs). The group is not closed and the next group does not start until all six jobs are green.

## Budget and stop rule

109 atoms: 11 prerequisites, 90 moves, 2 renames, 6 closing. Three agent runs each, except C-04 (no implementer: two), plus a test-writer for P-01 and P-10 (two), a librarian's review for the seven prerequisites that fix a latent defect (seven), the writer of `readme-command-paths.py` for C-03 (one), and the final review (one): about 337 runs if nothing needs a fix round or a forward fix. One CI run per group: 14 (the prerequisites, 12 folder groups, the renames and closing atoms). The controller stops and reports after the prerequisites, after the `kit/` and `testing/` groups (the two that move the tooling everything else uses), and then after every third group. It stops inside a group when two atoms in a row are reverted.

## Final review

One whole-branch review by an agent that took no earlier part: its subject is what no single atom could see. Does every module resolve by name from every other module that uses it; does a fresh clone pass `LINT`, `GEN`, `LINKS` and the suites of ten modules chosen across the folders; does `STALE` of every old path print only the lines the rows left (at their paths at the head: three of them move after the atom that leaves them, `new-new/repo-bootstrap/tests/test_repo_bootstrap.py`:110 to `scaffolding/repo-bootstrap/tests/test_repo_bootstrap.py`:110, `new-new/structured-output/README.md`:56 to `ai/structured-output/README.md`:56 and `new-new/structured-output/tests/test_extract_envelope.py`:1 to `ai/structured-output/tests/test_extract_envelope.py`:1); does every relative path in a config value or prose that resolved at the base resolve at the head (the author's scan of the corrected rows found one that does not without P-09: `gen_docs.py`'s `../mdtable`); do the README's commands run.

## Close-out

The controller writes the old-to-new path table to the workspace and sends it to a librarian. The branch is left pushed and unmerged; Malik decides the merge.

## Definition of done

`git ls-files` shows no tracked file under any of the ten old top-level folders (`new-new/`, `new stuff/`, `reports/`, `lineage graph/`, `evidence-fetchers/`, `claude-hooks/`, `devtools/`, `llmkit/`, `finkit/`, `xlkit/`) or under `guardrails/registry/`, and `guardrails/` holds only `claude-hooks` and `git-hooks`; `LINT`, `GEN` and `LINKS` pass in a clean export; every module's suite gives its baseline counts on both interpreters; CI is green on the branch head; every atom is green, listed as reverted with its reason, or repaired by a forward fix atom that is green.

## Rehearsal

On 2026-12-30 an agent other than the plan's author rehearsed the first version (`fc3e802`) in a throwaway clone: all 90 moves and both renames, on minimal versions of P-01 to P-07, with every check run after each atom (`.superpowers/sdd/layout/verify-layout-plan.md`). It found the table and the move tool sound: all 113 modules accounted for, every preview and apply accepted, `GEN` and `LINT` green after every move, 200 of 204 suite runs unchanged after all moves. It also found 13 defects, and the plan "not ready": every move broke links and no atom checked them, and the group CI gate was red from the first group (D1); four `ci-profiles.json` command strings were left to C-04 and broke three CI jobs (D2); M-67 broke `gen_docs.py` (D3); R-02 made every profile run exit 2 (D4); M-01 missed its own tests (D5); P-01's rule broke 9 lib suites (D6); `STALE` could not show what it claimed, and 66 of 90 atoms would have stopped (D7); and smaller row, order, revert and text defects (D8 to D13). This revision applies every correction: links are checked per atom and P-08 removes the file with 69 of them; the rows list every line a move breaks, regenerated with the corrected `STALE`; P-09, P-10 and P-11 are new; P-01's rule and `STALE` are redefined; reverts are of the tip only, with forward fixes after. Its author also applied the corrected rows in a throwaway clone (a lookup, not verification). This revision is rehearsed again, by an agent other than its author, before pre-flight.
