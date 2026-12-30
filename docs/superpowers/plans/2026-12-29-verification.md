# Verification (Phase 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use verified-subagent-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every required test suite runs in at least one CI job, a skip without a recorded reason fails the build, and no module is excused from the resource-warning check.

**Architecture:** One JSON file, `guardrails/registry/ci-profiles.json`, names the CI jobs ("profiles"): interpreter, operating system, extra packages, and the suites each must run. `check_all.py --profile NAME` runs that profile's suites and fails on a suite that did not run or a skip that `allowed-skips.txt` does not list for that profile. `ci_matrix.py` generates `.github/workflows/ci.yml` from the same JSON, so the workflow and the local gate cannot disagree. The 12 known resource leaks are closed and the exception file is emptied.

**Tech Stack:** Python 3.9+ standard library; GitHub Actions; Node (existing report suites, `node --test`); PowerShell on the Windows runner.

**Spec:** `next-steps_analysis.md` ("Recommended sequence" row 2, "Run a meaningful CI matrix", "Verification record"), and the Phase 2 row of "Later plans" in `docs/superpowers/plans/2026-12-28-reliability.md`.

**Branch:** `ci/verification`, from `fix/reliability` at `19731de`. Worktree: `/Users/malik/Documents/Productivity-Aids-worktrees/verification`.

## Global Constraints

- Python floor 3.9. Every changed tool and its tests pass on python3.9 (3.9.6) and python3.14 (3.14.8).
- Standard library only in `check_all.py`, `devtools/run_tests.py`, `ci_matrix.py` and their tests. No PyYAML: the workflow file is written as text and checked as text.
- `devtools/run_tests.py` stays standalone ("copy this file into any project").
- Exit codes follow `libs/ground-rules`: 0 the check ran and passed; 1 the check ran and failed; 2 invalid or inconclusive input (an unknown profile, an unregistered suite name, a malformed allowlist line). A bad input must never look like a pass or a plain fail.
- Done test, from the analysis: "Every required suite executes in at least one job. Unexplained skips and new resource warnings fail the build."
- Checks while executing this plan are scoped: the suite of the module a task touches, on both interpreters, as `(cd <module> && python3 -B -m unittest discover -s tests)` (devtools, whose tests folder is a package, needs `-t ..`). Do not run `check_all.py` over the whole repository locally; the whole-repo run is CI's job. Tests of `check_all.py` itself use temporary roots, as `guardrails/registry/tests/test_check_all.py` already does.
- No push and no merge by an implementer or the controller. The first real CI run needs a push, which is the user's decision (Task 8).
- A fix for a resource leak closes the resource where it is opened (a `with` block or `try/finally`), in the source file if the source leaks and in the test if only the test leaks. It does not silence, filter or catch the warning.
- Behaviour of `check_all.py` with no `--profile` is unchanged, except that the summary lists skip reasons.
- Commit messages: `ci(<area>): <what>` for tooling, `fix(<module>): close <resource>` for leaks.

## Review Focus

1. **A profile names a suite that is not registered, or has no `tests/` folder.** Expect exit 2 naming the suite, not a silent smaller run. Test: Task 2 `test_profile_with_unknown_suite_is_exit_2`.
2. **An allowlist line that matches no skip in its profile.** Expect a failure telling the reader to remove the line, as a stale leak line already does. Test: Task 2 `test_allowed_skip_that_did_not_happen_fails_under_profile`.
3. **A suite whose every test is skipped for an allowed reason.** It still did not execute: expect a failure under a profile that lists the suite. Test: Task 2 `test_profile_suite_with_nothing_executed_fails`.
4. **A registered module with tests that no profile lists.** Expect `ci_matrix.py --check` to fail naming it. Test: Task 3 `test_module_in_no_profile_fails_check`.
5. **`ci.yml` edited by hand, or `ci-profiles.json` changed without regenerating.** Expect `ci_matrix.py --check` exit 1. Test: Task 3 `test_stale_workflow_fails_check`.

## File Structure

| File | Responsibility |
|---|---|
| `devtools/run_tests.py` (modify) | Also writes `AUDIT/skips.jsonl`: one row per skipped test with its reason. |
| `new-new/_integration/run_all.py` (modify) | Prints one `SKIP` line per skipped test with its reason. |
| `check_all.py` (modify) | `--profile`, the skip allowlist, the expected-suites check, reasons in the summary. |
| `guardrails/registry/ci-profiles.json` (create) | The jobs: what each runs, on what. |
| `guardrails/registry/allowed-skips.txt` (create) | Per profile, the skips that are legitimate, each with a reason. |
| `guardrails/registry/ci_matrix.py` (create) | Generates and checks `.github/workflows/ci.yml`; checks every suite is in a profile. |
| `.github/workflows/ci.yml` (generated) | The matrix. Never edited by hand. |
| `guardrails/registry/known-resource-leaks.txt` (modify) | Emptied by Tasks 4 to 6; comments stay. |

---

### Task 1: The runners record why each test was skipped

**Files:**
- Modify: `devtools/run_tests.py` (`record`, near line 180), `new-new/_integration/run_all.py` (`parse_unittest`, near line 101, and the two places that print a module row, near lines 196 and 206)
- Test: `devtools/tests/` (the existing run_tests test file), `new-new/_integration/tests/` (the existing run_all test file; create `test_run_all_skips.py` if none covers the runner)

**Interfaces:**
- Produces: `AUDIT/skips.jsonl`, appended per run, one JSON object per skipped test: `{"run": <run id, same as runs.jsonl>, "test": <unittest id>, "reason": <str>}`.
- Produces: `run_all.py` stdout lines of the exact form `SKIP <module>\t<test>\t<reason>`, one per skipped Python test, printed after that module's row. `<module>` is the folder name, and `_integration` for its own tests. A tab or newline inside a reason is replaced by one space.

- [ ] **Step 1: Write the failing tests.**
  - `test_skips_are_recorded_with_reasons`: a temp suite with `test_a` passing and `test_b` calling `self.skipTest('needs openpyxl')`; run `run_tests.py` with `--audit-dir`; assert `skips.jsonl` has exactly one row whose `test` ends with `test_b` and whose `reason` is `needs openpyxl`, and whose `run` equals the `run` of the last row in `runs.jsonl`.
  - `test_no_skips_writes_no_rows`: an all-passing suite leaves `skips.jsonl` absent or empty.
  - `test_class_level_skip_is_recorded_per_test`: a class decorated `@unittest.skip('nt')` with two tests gives two rows, reason `nt`.
  - `test_run_all_prints_skip_lines`: call `run_all.parse_unittest`'s new companion `skip_lines(module: str, out: str) -> list[str]` on captured `unittest -v` text holding `test_b (t.T.test_b) ... skipped 'needs node'` and the 3.9 form `test_b (t.T) ... skipped 'needs node'`; assert one line `SKIP m\t<test id as printed before " ... ">\tneeds node` for each.
- [ ] **Step 2: Run them and see them fail.** `(cd devtools && python3 -B -m unittest discover -s tests -t ..)` and `(cd new-new/_integration && python3 -B -m unittest tests.test_run_all_skips)`. Expected: the new tests FAIL (no `skips.jsonl`; `skip_lines` undefined).
- [ ] **Step 3: Implement.** In `run_tests.py`, `record` appends `result.skipped` (test id, reason) to `audit / "skips.jsonl"` through the existing `append_lines`. In `run_all.py`, add `skip_lines(module: str, out: str) -> list[str]` and print its lines where each Python module row and the `_integration` row are printed. The totals and exit code do not change.
- [ ] **Step 4: Run both suites on python3.9 and python3.14.** Expected: all pass.
- [ ] **Step 5: Commit** `ci(runners): record the reason for every skipped test`.

### Task 2: `check_all.py --profile`, expected suites and the skip allowlist

**Files:**
- Modify: `check_all.py`
- Create: `guardrails/registry/ci-profiles.json`, `guardrails/registry/allowed-skips.txt`
- Test: `guardrails/registry/tests/test_check_all.py`

**Interfaces:**
- Consumes: `skips.jsonl` and `SKIP` lines from Task 1.
- Produces: `ci-profiles.json`:

```json
{
  "profiles": {
    "core":          {"os": "ubuntu-latest",  "python": ["3.9", "3.14"], "pip": [], "steps": ["registry", "path-lint", "links", "tests", "integration"], "suites": "*"},
    "optional-deps": {"os": "ubuntu-latest",  "python": ["3.14"], "pip": ["sqlglot", "openpyxl", "numpy", "boto3", "PyYAML"], "steps": ["tests"], "suites": ["<filled in Step 3>"]},
    "windows":       {"os": "windows-latest", "python": ["3.14"], "pip": [], "steps": ["tests"], "suites": ["<filled in Step 3>"]}
  },
  "commands": {
    "node-reports": {"os": "ubuntu-latest", "node": "22", "run": ["cd reports/finance && npm install --no-package-lock --no-audit --no-fund && npm test", "cd reports/root-cause && npm install --no-package-lock --no-audit --no-fund && npm test", "cd reports/md2docx && npm ci && npm test"]},
    "evidence":     {"os": "ubuntu-latest", "node": "22", "python": "3.14", "pip": ["boto3"], "run": ["cd evidence-fetchers && npm install --no-package-lock --no-audit --no-fund", "cd evidence-fetchers && node fetch_object_ddl.js --selftest", "cd evidence-fetchers && node validate_metric.js --selftest", "cd evidence-fetchers && node snapshot_catalog.js --selftest", "cd evidence-fetchers && python fetch_glue_job_runs.py --selftest"]}
  }
}
```

- Produces: `allowed-skips.txt`, one entry per line, `#` starts a comment: `<profile> | <suite> | <reason> | <why this skip is legitimate here>`. `<profile>` is a profile name or `*` (every profile: the test runs in no job, and the fourth field says why). `<suite>` is a registry module name, or `integration`. `<reason>` matches a skip's reason exactly, or as a prefix when it ends with `*`. All four fields are required and non-empty.
- Produces: `check_all.py --profile NAME [--profiles FILE] [--allowed-skips FILE]`. Defaults for the two files: in the registry module's folder under `--root`.
  - The profile's `steps` replace the default step list (`--only` still narrows it). With `suites` a list, the tests step runs only those suites.
  - Exit 2: unknown profile; a listed suite that is not registered or has no `tests/` folder; a malformed allowlist line; an allowlist line naming an unknown profile or suite.
  - Exit 1, each with one printed line naming suite, test and reason: a skip no entry for this profile (or `*`) allows; an entry for this profile (not `*`) that matched no skip (`remove from allowed-skips.txt: <line>`); a suite of this profile in which no test executed.
  - Without `--profile`: behaviour as today, plus a `skips by reason` block after the table: `<suite>: <count> x <reason>`, sorted.
  - `--fail-on-skip` keeps its meaning without `--profile`; with `--profile` it is implied and allowed skips do not fail.
- Produces: `check_all.load_profiles(path: Path) -> dict` and `check_all.read_allowed_skips(path: Path, profiles: dict, registry: dict) -> Optional[list]` (None on a malformed or unknown line, after printing it to stderr), which Task 3 imports.

- [ ] **Step 1: Write the failing tests** in `test_check_all.py`, with the temp-root helpers already there (a tiny registry, one or two modules, written suites):
  - `test_profile_runs_only_its_suites`: modules `a` and `b`, profile `p` with `suites: ["a"]`; the table has `tests: a` and no `tests: b`.
  - `test_profile_with_unknown_suite_is_exit_2`: `suites: ["nope"]` gives exit 2 and `nope` on stderr.
  - `test_unknown_profile_is_exit_2`.
  - `test_unlisted_skip_fails_under_profile`: `a` skips with `'not here'`, empty allowlist; exit 1; output holds `a`, the test id and `not here`.
  - `test_allowed_skip_passes_under_profile`: line `p | a | not here | fixture`; exit 0.
  - `test_prefix_reason_matches`: reason `needs *` allows `needs openpyxl`.
  - `test_star_profile_allows_in_every_profile`: line `* | a | not here | never runs in CI: fixture`; exit 0 under `p`.
  - `test_allowed_skip_that_did_not_happen_fails_under_profile`: line for `p` and a suite with no skips; exit 1 and `remove from allowed-skips.txt`. The same line under profile `*` does not fail.
  - `test_profile_suite_with_nothing_executed_fails`: every test of `a` skipped for an allowed reason; exit 1 naming `a`.
  - `test_malformed_allowlist_line_is_exit_2`: a line with three fields; a line with an empty fourth field.
  - `test_integration_skips_are_checked`: a stub `run_all.py` printing a `TOTAL` line with one skip and `SKIP _integration\tt.T.test_x\tneeds node`; unlisted gives exit 1, `p | integration | needs node | no node on this runner` gives exit 0.
  - `test_no_profile_prints_skips_by_reason_and_keeps_exit`: exit 0 without `--fail-on-skip`, and the block `a: 1 x not here`.
  - The existing tests pass unchanged.
- [ ] **Step 2: Run and see them fail.** `(cd guardrails/registry && python3 -B -m unittest tests.test_check_all -v)`. Expected: the new tests FAIL or ERROR on the unknown `--profile` argument.
- [ ] **Step 3: Implement in `check_all.py`, and write the two data files.**
  - The tests step keeps each suite's audit folder apart (one temp subfolder per suite) so a suite's `skips.jsonl` is its own.
  - `optional-deps` suites: every registered module whose tests hold a skip that names sqlglot, openpyxl, numpy, boto3, yaml or tzdata. Find them with `grep -rlE "sqlglot|openpyxl|numpy|boto3|yaml|tzdata" --include='test_*.py'` over the registered module folders and keep those with a skip on that import. `lineage`, `llmkit` and `report-profile` must be among them (the analysis's largest gaps: 93/149, 46/508, 19/19 skipped).
  - `windows` suites: `claude-hooks` and every registered module that ships a `.ps1` file and has a `tests/` folder (`find . -name '*.ps1'` gives: `claude-hooks`, `git-hooks`, `project-forge`, `ci-entrypoint`, `supply-chain-check`, `log-kit`, `service-skeleton`, `env-doctor`; confirm each against the registry).
  - `allowed-skips.txt`: collect the real skips of profile `core` by running each suite's own `unittest -v` on this machine with no optional packages (suite by suite, not through `check_all.py`), and write one line per distinct (suite, reason). For the other two profiles write the lines for skips that cannot go away there (for example `windows | <suite> | geteuid* | no POSIX uid on Windows`). A reason that cannot be confirmed without the runner is still listed, with `unconfirmed until the first CI run` in its fourth field; Task 8 settles those.
- [ ] **Step 4: Run** the registry module's suite on python3.9 and python3.14. Then, as the scoped check of the data files, run `python3 -B check_all.py --profile core --only registry path-lint` (this also parses both files against the real registry). Expected: exit 0. The `optional-deps` and `windows` profiles are not run locally: their packages and PowerShell are absent here.
- [ ] **Step 5: Commit** `ci(check_all): profiles, expected suites and a skip allowlist`.

### Task 3: Generate the workflow from the profiles

**Files:**
- Create: `guardrails/registry/ci_matrix.py`, `.github/workflows/ci.yml` (generated), `guardrails/registry/tests/test_ci_matrix.py`
- Modify: `guardrails/registry/module.json` and `README.md` of the registry module (one paragraph: the three files and the two commands)

**Interfaces:**
- Consumes: `check_all.load_profiles`, `check_all.read_allowed_skips`, `ci-profiles.json`.
- Produces: `python3 -B guardrails/registry/ci_matrix.py [--root DIR] (--write | --check)`.
  - `render(profiles: dict) -> str` returns the whole workflow text, deterministic (keys in file order).
  - `--write` writes `.github/workflows/ci.yml`. `--check` exits 1 when the file differs from `render`, printing `ci.yml is stale: run ci_matrix.py --write`; exits 1 naming each registered module with a `tests/` folder that no profile's `suites` covers (`"*"` covers all); exits 1 naming each `(suite, reason)` that every profile running that suite allows without a `*` line (it executes in no job and must be declared as such); exits 2 when `ci-profiles.json` is unreadable or a profile lacks `os`, `python`, `steps` or `suites`.
- Workflow shape, fixed by this plan:
  - First line `# Generated by guardrails/registry/ci_matrix.py from ci-profiles.json. Do not edit.`
  - `name: ci`; `on:` `push` and `pull_request`; `permissions: contents: read`; `concurrency` group `ci-${{ github.ref }}` with `cancel-in-progress: true`.
  - One job per profile, id = profile name, `runs-on` = `os`, `strategy.fail-fast: false`, `matrix.python` = the profile's list; steps: `actions/checkout` at the repository's one pinned commit (the pin `new-new/_integration/tests/test_action_pins.py` enforces; this plan first said `@v4`, which that test refuses); `actions/setup-python@v5` with `python-version: ${{ matrix.python }}` and `allow-prereleases: true`; `actions/setup-node@v4` with node 22 (the integration step and some suites run `node --test`); `python -m pip install <pip…>` only when `pip` is non-empty; `python -B check_all.py --profile <name>`.
  - On `windows-latest` the run steps set `shell: pwsh`.
  - One job per `commands` entry: checkout, setup-node and/or setup-python as its keys say, the pip install, then each `run` string as its own step.
  - The `core` job alone has one more step, before `check_all.py`: `python -B guardrails/registry/ci_matrix.py --check`.

- [ ] **Step 1: Write the failing tests** in `test_ci_matrix.py` (temp roots; no YAML parser, assert on text):
  - `test_render_is_deterministic`: two calls give the same string.
  - `test_each_profile_is_a_job_with_its_command`: for a two-profile fixture, the text holds `  p1:` and `python -B check_all.py --profile p1`, and the same for `p2`.
  - `test_pip_step_only_when_packages`: `pip install sqlglot` appears for the profile that lists it and the other job's block has no `pip install`.
  - `test_windows_uses_pwsh`.
  - `test_commands_become_steps_in_order`.
  - `test_write_then_check_is_exit_0`.
  - `test_stale_workflow_fails_check`: append a space to `ci.yml`; exit 1; `stale` in output.
  - `test_module_in_no_profile_fails_check`: registry with `a` and `b`, one profile with `suites: ["a"]`; exit 1 naming `b`.
  - `test_star_suites_cover_everything`.
  - `test_skip_allowed_in_every_profile_must_be_declared`: `a` in `p1` and `p2`, lines `p1 | a | x | …` and `p2 | a | x | …`; exit 1 naming `a` and `x`. With the two lines replaced by `* | a | x | no runner has it`, exit 0.
  - `test_profile_missing_a_key_is_exit_2`.
  - `test_the_committed_workflow_is_current`: run `--check` against the real repository root; exit 0.
- [ ] **Step 2: Run and see them fail.** `(cd guardrails/registry && python3 -B -m unittest tests.test_ci_matrix -v)`. Expected: ERROR, no module `ci_matrix`.
- [ ] **Step 3: Implement `ci_matrix.py`, then run `--write`.** Register nothing new: the file belongs to the registry module. If `--check` on the real root names a module in no profile, that cannot happen while `core` has `"suites": "*"`; if it names a skip allowed everywhere, move that line to `*` with its reason.
- [ ] **Step 4: Run** the registry module's suite on both interpreters, and `python3 -B guardrails/registry/ci_matrix.py --check`. Expected: all pass, exit 0.
- [ ] **Step 5: Commit** `ci(matrix): generate the GitHub Actions workflow from ci-profiles.json`.

### Task 4: Close the unclosed sqlite connections

**Files:**
- Modify, wherever the connection is opened and not closed: `new-new/catalog-comments`, `new-new/data-profile`, `new-new/load-patterns`, `new-new/rag-lite`, `new-new/synth-data` (source or tests)
- Modify: `guardrails/registry/known-resource-leaks.txt` (remove these five lines)

**Interfaces:** none. No public signature changes. A function that returned an open connection to its caller keeps doing so; the caller closes it.

- [ ] **Step 1: See each leak.** For each module `M` at path `P`: `python3 -B devtools/run_tests.py "P/tests" -q --audit-dir "$(mktemp -d)" --fail-on-resource-warning -t <top>` on python3.14, with `<top>` as `check_all.test_command` chooses it (the repo root when `P/tests/__init__.py` exists, else `P/tests`). Expected: exit 1, with the leaking tests named in `failures.jsonl`. Record the count per module in the report. A module that already exits 0 is recorded as such and its line is still removed.
- [ ] **Step 2: Close each connection where it is opened.** `sqlite3.Connection` as a context manager commits but does not close: use `contextlib.closing` or `try/finally: con.close()`. Note for `rag-lite`: Phase 1 changed `rag_lite.py` and the branch carries expected-failure tests there; do not change what any test asserts.
- [ ] **Step 3: Run the Step 1 command again** on python3.14, then each module's plain suite on python3.9. Expected: exit 0 for all five, with the same test counts as before.
- [ ] **Step 4: Remove the five lines** from `known-resource-leaks.txt`. Run `(cd guardrails/registry && python3 -B -m unittest discover -s tests)`. Expected: pass.
- [ ] **Step 5: Commit** `fix(sqlite): close connections in catalog-comments, data-profile, load-patterns, rag-lite, synth-data`.

### Task 5: Close the unclosed HTTP error responses

**Files:**
- Modify: `new-new/mcp-stdio`, `new-new/notify`, `new-new/smoke-probe`, `new-new/webhook-intake` (source or tests)
- Modify: `guardrails/registry/known-resource-leaks.txt` (remove these four lines)

**Interfaces:** none.

- [ ] **Step 1: See each leak**, with Task 4's Step 1 command per module. Expected: exit 1.
- [ ] **Step 2: Close each response.** An `urllib.error.HTTPError` is itself an open response: after reading what is needed from it (status, body), call `.close()` in a `finally`, or use it as a context manager. Where a test asserts on a raised `HTTPError` (`assertRaises`), close `cm.exception` after the assertions. Bodies and statuses reported to callers do not change.
- [ ] **Step 3: Run the Step 1 command again** on python3.14 and each plain suite on python3.9. Expected: exit 0, same counts.
- [ ] **Step 4: Remove the four lines.** Run the registry module's suite. Expected: pass.
- [ ] **Step 5: Commit** `fix(http): close HTTPError responses in mcp-stdio, notify, smoke-probe, webhook-intake`.

### Task 6: Close the unclosed files, and empty the exception list

**Files:**
- Modify: `lineage graph` (glue and catalog tests), `new-new/release-version`, `utilities` (check-body-links and gen-docs tests) — source or tests
- Modify: `guardrails/registry/known-resource-leaks.txt`

**Interfaces:** none.

- [ ] **Step 1: See each leak**, with Task 4's Step 1 command per module. Expected: exit 1. `lineage` skips 93 of 149 tests without sqlglot and openpyxl: install both into a throwaway venv (`python3 -m venv`, in a temp folder outside the repository) and use that interpreter for this module, so the skipped tests' leaks are seen too.
- [ ] **Step 2: Close each file** with a `with` block where it is opened (`open(...).read()` becomes a `with`; `Path.read_text` needs nothing).
- [ ] **Step 3: Run the Step 1 command again** on python3.14 (the venv for `lineage`) and each plain suite on python3.9. Expected: exit 0, same counts.
- [ ] **Step 4: Remove the last three lines** from `known-resource-leaks.txt`, leaving its three comment lines. Add to `test_check_all.py`: `test_the_committed_leak_list_is_empty` (reads the real file through `check_all.read_known_leaks` and asserts `{}`). Run the registry module's suite. Expected: pass.
- [ ] **Step 5: Commit** `fix(files): close files in lineage, release-version, utilities; the leak list is empty`.

### Task 7: The Node suites and the evidence self-tests run from one place

**Files:**
- Modify: `guardrails/registry/ci_matrix.py`, `guardrails/registry/tests/test_ci_matrix.py`
- Modify: `README.md` at the root ("Repeat the main checks" equivalent, if present) and `next-steps_analysis.md` (see Step 4)

**Interfaces:**
- Consumes: `commands` of `ci-profiles.json` (Task 2).
- Produces: `python3 -B guardrails/registry/ci_matrix.py --run NAME [--root DIR]`: runs the `run` strings of command job `NAME` in order from the root, through the shell, stops at the first non-zero exit and returns it; prints each command before running it; exit 2 for an unknown `NAME`. This is how a person repeats a command job locally; the workflow keeps its own steps.

- [ ] **Step 1: Write the failing tests:** `test_run_executes_in_order_and_stops_at_first_failure` (fixture commands that append to a file, the second exits 3: file holds one line, exit 3); `test_run_unknown_name_is_exit_2`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement `--run`.**
- [ ] **Step 4: Run** `python3 -B guardrails/registry/ci_matrix.py --run node-reports` (needs network for `npm ci`). Expected, from the analysis's verification record: 53 finance, 43 root-cause and 13 Word conversion tests pass. Then `--run evidence` with a venv that has boto3. Expected: the object DDL, metric and catalog self-tests pass 135, 331 and 10 checks, and the Glue self-test runs. A count that differs is recorded in the report, not fixed here. In `next-steps_analysis.md`, under "Run a meaningful CI matrix", add one line: `*Done in <sha> (verification plan): .github/workflows/ci.yml, generated from guardrails/registry/ci-profiles.json; first run pending a push.*`
- [ ] **Step 5: Commit** `ci(matrix): run a command job locally; record the verification work against the analysis`.

### Task 8: First CI run (needs the user)

Not dispatched to an implementer. The controller stops here and asks: pushing `ci/verification` is the only way to run the workflow, and the user has said no push.

- [ ] **Step 1:** After the user approves a push of `ci/verification`, push it and read the run with `gh run watch`.
- [ ] **Step 2:** For each failing job, the fix is one of: an `allowed-skips.txt` line added with its real reason, a line marked `unconfirmed until the first CI run` confirmed or removed, a suite moved between profiles, or a real defect (a test that fails on Linux or Windows), which gets a ledger line and an expected-failure test, not a fix in this plan.
- [ ] **Step 3:** Done when every job is green and no `allowed-skips.txt` line says `unconfirmed`.
