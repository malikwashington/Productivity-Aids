# How new-new/ and new stuff/ fit the rest of the repo

Written 2026-12-19 against commit 0b0d1b7 as the basis for the reorganisation. Since then the known defects have been fixed on `fix/known-defects` and merged (964f435), and `new-v3/` was added (97305e7); nothing has been moved yet.

How it was checked: five read-only reviews, one per area. Each read the new module's README and main file against the existing code it overlaps and ran the module's own tests. Claims marked *(checked)* I confirmed myself against the code. The rest come from the reviews and should be confirmed when the change is made. All `new-new/` suites ran offline. The seven `new stuff/` modules have no tests and no `module.json`.

## Summary

- `new-new/` is almost entirely new capability: about 70 modules, and only about five overlap with existing code. It and `new stuff/` should be split by kind into `libs/`, `tools/`, `guardrails/`, `delivery/`, `scaffolding/` and `standards/` (see Structure), with scaffolding exported as a standalone flatpack that deploys outside this repo.
- The overlaps are mostly with `llmkit`: model calls, JSON-schema checking, retrieval and prompt-injection screening. In each, one side is stronger on specific points, listed below.
- Paths written for another repo layout (`Gates and Hooks/`, `Lineage/`, `Reports/`, `Utilities/`) silently switch off checks. Fix these before relying on the kit.

## Structure

The repo holds different kinds of things, and the top level should say which is which. The test for where something goes is how it is mainly used:

| Folder | What goes in it | How it is used |
|---|---|---|
| `libs/` | Code other code imports | `import`, PYTHONPATH, later `pyproject.toml` (ROADMAP 7) |
| `tools/` | Programs run by hand to get a job done | A person or an agent runs them on data or systems |
| `guardrails/` | Checks that run on their own and block bad work | Claude hooks, git hooks, CI gates |
| `delivery/` | The build, release and deploy path | The CI pipeline itself |
| `scaffolding/` | What creates a new project | Shipped whole, as a flatpack |
| `standards/` | The written rules | Read by people, cited by the checks |

When something fits two folders, it goes where it is mainly invoked. `sql-lint` mostly runs as a CI gate, so it is a guardrail; `data-profile` is run by hand, so it is a tool. Folders go two levels deep at most. That tie-break rule belongs in `standards/`.

A module can appear in more than one place when each copy does a different job. `log-kit` is an example: its per-language loggers go into new projects through scaffolding, and `logq` is a tool.

Scaffolding is only useful when it can be deployed outside this repo, so it must ship as a self-contained flatpack. What it holds today, at 0b0d1b7:
- There are no copies of modules inside the repo. `project-forge` reads each module's `contributes` list from `module.json` and copies files straight from the module's folder when it builds a project.
- The only in-repo copies are small helpers that each module carries to stand alone, such as `_tokenizer.py` and `_tfjson.py`.

Across 65 modules, the `contributes` lists name 322 files. A rough sort:

| Kind | About | Examples |
|---|---|---|
| Parts made for the project | 160 | CI workflows per platform, Dockerfiles, k8s, the service skeleton, log-kit loggers, `flags.py`, `secret_adapter.py` in `src/`, ADR seeds, runbooks, Terraform |
| Config made for the project | 65 | Each module's example config, rendered with the project name |
| The tool's own code | 95 | Copied as-is into `tools/<module>/` of the new project |

Copies in a generated project are deliberate snapshots. Forge records their hashes in `.forge/manifest.json` and updates them with `verify` / `upgrade`.

The design that follows:
- **One source.** Each module, together with its scaffolding parts, lives once in its functional home. Forge finds modules by name through the registry (see "Finding things by name").
- **Flatpack exported.** A `forge pack` step exports `project-forge`, its recipes and every module the recipes name into one standalone bundle that runs outside this repo. The bundle records the source commit it came from. It is an output, never edited and never committed as a second source, so nothing drifts.
- **Decided: scaffolding parts stay in their module's folder** (Malik, 2026-12-19), next to the tool they deliver. Keeping them there is not enough on its own, so each module also needs a guard against the parts drifting from the tool. A contributed CI file or config example can stop matching the tool's current flags or config schema with nothing noticing. The guard is a contribution test per module, run by `_integration`:
  1. Use forge to render only that module's `contributes` into a throwaway project.
  2. Validate every contributed config with the tool's own `check` (or equivalent).
  3. Run the module's `post_steps` and `entrypoints` in that project, which is what `forge new --run-post` already does for whole recipes.
  4. Run `pipeline-lint` over every contributed CI file.

  The same test runs on the exported flatpack, so a pack that would not work outside the repo fails before it ships.

### Placement

`*` marks a module that keeps a role in scaffolding as well, because `project-forge` composes it or a forge recipe names it.

**libs/**
- `llmkit/`, `finkit/`, `xlkit/`
- Built by the folds, each with one owner: column-actions, data-classes, pricing, spend, promptcache, sql-text, holder-lock, and the consolidation libs ground-rules, testgate, artifacts, rows, temporaries, content-pins, budgets, static-scan, evidence.
- `devtools/`: testkit, fixtures, run_tests, check_map, library_checklist. Its `templates/` move to scaffolding and its `skills/` move to `scaffolding/claude/`.

**tools/**
- `data/`: data-profile, schema-contract, dq-assert, recon, synth-data, api-pull, load-patterns\*, sql-migrate\*, backfill-plan, dag-spec\*, query-profile, catalog-diff, catalog-comments, kb-id, knowledge-pack, `utilities/read-tabular`.
  - dq-assert also runs as a pipeline gate. It stays here because its checks are written per dataset, by hand.
- `privacy/`: redact\*, sanitize, safe-extract, mask-clone, column-classify, tenant-isolation.
- `audit/`: access-review, segregation-check, access-policy-test, credential-rotation, egress-allowlist, restore-drill, and the `evidence-fetchers/` scripts.
- `ai/`: agent-loop\*, llm-client\*, llm-eval\*, llm-audit\*, structured-output\*, prompt-registry\*, rag-lite\*, mcp-stdio\*, injection-pack, model-registry-drift.
- `reports/`: root-cause, finance, md2docx, reference-compare, report-profile, and report-registry (with report-contract and param-template folded in), plus report-pin and handover-pack.
- `lineage/`: everything now in `lineage graph/` (build_lineage, catalog-harvest, glue-inventory, sttm-extract). The rename removes the space.
- `ops/`: msg-team (today's notify)\*, webhook-intake\*, workflow-runner\*, `logq` (from log-kit), env-doctor, github-issues, markdown-checks, mdtable, swatch.

**guardrails/**
- `claude/`: everything now in `claude-hooks/` (guard, gate, and the kit: guards, phase-gates, secrets-scan, sql-and-write-gates). The tenant scope guard joins sql-and-write-gates.
- `git/`: git-hooks\*. It calls `guardrails/claude/kit/secrets-scan` for secret patterns.
- `ci/`: pipeline-lint\*, policy-check\*, sql-lint\*, supply-chain-check\*, contract-check\*, naming-tagging\*, drift-watch\*.

**delivery/**
- ci-entrypoint\*, change-detect\*, release-version\*, artifact-attest\*, deploy-promote\*, deploy-evidence\*, smoke-probe\*, change-window\*.

**scaffolding/**
- project-forge, `_integration`, and the forge recipes.
- Project parts that exist only to go into new projects:
  - repo-bootstrap, claude-project-bootstrap, service-skeleton, container-kit, tf-bootstrap, ci-oidc-federation
  - config-contract (loaders and check), feature-flags, secret-adapter (runtime library), log-kit loggers, adr-log
- `templates/`: from `devtools/templates`; repo-bootstrap absorbs the PR and CONTRIBUTING templates there.
- glue-job-scaffold.

**standards/**
- `CONVENTIONS.md`: the kit's contract, rewritten to cover the whole repo.
- The action-pinning policy: one checkout version, and an explicit owner allowlist that includes `astral-sh`.
- The test discipline now in `new-new/repo-bootstrap/templates/common/CONTRIBUTING.md` (the devtools copy is gone).
- The tie-break rule above.
- The adr-log seed decisions.
- The naming convention file from naming-tagging.

**Removed:** `new-new/`, `new stuff/`, `utilities/` (its contents are spread across tools and scaffolding).

Moving modules out of one flat folder breaks the kit's current assumptions, so the registry has to exist first:

| What breaks | Where |
|---|---|
| Module discovery | `forge.py:155`, `run_all.py:54` |
| Hard-coded `../<sibling>` paths | About 20, 7 of them to llm-client |
| Seam tests that build module paths by name | 12 files |
| Folder paths in the drift config | `golden-drift.json` |

## Throw away

| Module | Reason |
|---|---|
| `new stuff/sql-scope-guard` | `new-new/sql-scope-guard-tenant` is a strict superset. Rules 1–3 are unchanged, and it adds tenant pinning (rule 4), config validation and 56 tests. The old module has no tests, and the tenant README says not to run both. *(checked: the tenant version keeps every function and adds the tenant ones)* |

Nothing else is thin enough to delete. Rarely needed modules such as egress-allowlist, restore-drill and model-registry-drift are real and tested, so they cost little to keep.

## Supersedes

| New | Replaces | Condition |
|---|---|---|
| `structured-output` | `llmkit/jsonschema_lite.py` and `runners.extract_json` | It must first match jsonschema_lite on two points. `validate(True, {"enum":[1]})` returns no errors *(checked)*, and a required `""` is reported to pass. |
| `injection-pack` `screen()` | `llmkit/untrusted.scan` / `is_suspect` | Keep `untrusted.fence`. agent-loop's `wrap()` is weaker and should use `fence`. |
| `llm-client` | llmkit's Anthropic and OpenAI-compatible HTTP clients (retired in the folds) | It supersedes only the wire, and only once the features that exist only in llmkit have moved. Its own pricing and budget are deleted, not fixed in place. See the llm-client fold below. |
| `repo-bootstrap` | The PR template and CONTRIBUTING in `devtools/templates` | It must first take devtools' stricter Verification and Review-record sections. `test-map`, `seam-tests` and `missing-tests` stay in devtools. |
| `pipeline-lint` | The generic workflow-hardening asserts in `devtools/tests/test_templates.py` | devtools keeps its repo-specific asserts: pipefail, porcelain check, interpreter assert. Add `astral-sh` to `allowed_owners`. |

Done in 9cdc3e2..09f0267 (refactor/folds):
- `structured-output`: 6a97911 (with 7219cce, df14cbf); `jsonschema_lite` and `runners.extract_json` are retired.
- `injection-pack`: 7c3bed0.
- `llm-client`: aa86422 (it keeps the wire; pricing, spend and promptcache come from the libs).
- `llmkit`: c98fd5f retires its Anthropic and OpenAI-compatible HTTP clients, once their features had moved.
- `repo-bootstrap`: d853d17.
- `pipeline-lint`: c6e199c.

## Fold into existing modules

Done in 9cdc3e2..09f0267 (refactor/folds), one line per fold:
- `report-contract` and `param-template`: ade139b.
- `sql-scope-guard-tenant`: 9f2f5ba; `new stuff/sql-scope-guard` is deleted in the same commit.
- Masking: 6fe133a (column-actions), f463e30 (data-classes), 1cada3f (column-classify), c530a9e (redact), 99aee53 (mask-clone, safe-extract), 6cd1c36 (sanitize, data-profile, tenant-isolation, dq-assert), 09b8edf (seam tests and `packs/privacy.json`).
- llm-client and llmkit: 0651620 (pricing), 76bdbae (spend), 9a83131 (promptcache), aa86422 (llm-client), c98fd5f (llmkit HTTP clients retired, `packs/ai.json`).
- One owner per duplicated check: d49e8bb (supply-chain-check), c6e199c (Actions pin), 9d7bfc4 (SBOM, commit headers, secret patterns), f461d88 (holder lock, Terraform plan reader, `read_classified`).

- `report-contract` and `param-template` go into `reports/report-registry/server/`. They are two halves of one feature: admission control for report requests. `report_core._where` binds filter values but never checks them against an allowed list. Calling `resolve()` before `_select` closes that.
- `sql-scope-guard-tenant` goes into `claude-hooks/kit/sql-and-write-gates/` as `sql_scope_guard.py`, a third gate next to `sql_guardrail.py`. It needs an entry in `settings.example.json`. Once it is in place, the text-level WHERE check in `kit/guards/guard-sql.ps1` is only needed on machines without sqlglot.
- Masking: decided 2026-12-19, as small modules plus a pack, not a merge. Today the actions are implemented four times with four vocabularies (`redact columns`, `safe-extract`, `mask-clone`, and the generated views in `tenant-isolation`). Six tools parse column-classify's `column_classes.csv` themselves and disagree on allowlisted rows. `_tokenizer.py` is byte-identical in redact, mask-clone, safe-extract and sanitize, so moving it changes no token. The design:
  - `column-actions` is the bottom layer. It holds one action vocabulary (`keep`, `drop`, `null`, `redact`, `mask`, `hmac`, `preserve`, `generalize`, `date_shift`, `fake`) in one config shape (`{"action": …, params}`), the strictness order, the tokenizer, `resolve` and `explain`, and the one manifest writer. It is a hard break, because nothing uses the old configs yet. A deployment that needs the old behaviour stays on the commit its pack recorded.
  - `data-classes` is the client policy, agreed at kickoff and amended during the engagement. Each class has a severity and one rule per destination (`dev_copy`, `release`, `message`, `llm`). A missing rule fails closed. The file is versioned, every class carries a `decision:` reference, and every manifest records the policy version and hash it was classified under.
  - Column classifications inherit from one or more data classes. A column can defer (no entry), agree (`extends` only), or supersede. Each override names one destination and carries a reason and a `decision:` reference. With several parents, the strictest rule wins for each destination unless an override says otherwise. A new classification that applies to a whole table or kind of data amends data-classes; one that applies to one column stays at the column level. The allowlist becomes a supersede with a reason.
  - column-classify owns its CSV and the only reader for it, `load_classes(path, object=None)`. Each redact detector declares its class: EMAIL, PHONE and NATIONAL_ID are `person_identifier`; CARD and IBAN are `financial`; URL_CREDENTIALS is `credential`.
  - redact, mask-clone, safe-extract, sanitize, data-profile and tenant-isolation call these modules through the registry. Each declares its destination and the actions it supports. safe-extract, for example, rejects `fake` and `date_shift`.
  - The privacy pack (`packs/privacy.json`) contains data-classes, column-classify, column-actions, redact, mask-clone and safe-extract.
  - The seam test gains an allowlisted row and a safe-extract run. Their absence is why it missed the reader drift.
- llm-client and llmkit: decided 2026-12-19, as small modules, each with one owner. Neither side is a superset of the other. llm-client is the better wire: 6 providers, jittered retries that honour Retry-After, and mock/record/replay modes. llmkit is better at the money and at the model-specific discipline. Defect 6 (and Task 9 of the defects plan) exists because llm-client wrote its own pricing and budget instead of using llmkit's. The split:

| Module | Owns | From |
|---|---|---|
| `llm-client` | the wire: providers, retries, modes, `pre_send`, the call ledger, and `client.runner(model)`, which returns llmkit's `runner(prompt, label) -> str` so batching, agentloop and the judges keep their interface | llm-client, minus `compute_cost` and its budget check |
| `pricing` | exact decimal cost per call. It returns None instead of guessing when a price is missing | `llmkit/pricing.py` |
| `spend` | budgets that reserve the estimated cost before a call and settle it after, under one lock | `llmkit/agentloop.Spend`, extracted |
| `structured-output` | schema-checked JSON replies | the existing new-new module, plus llmkit's retired Anthropic client's refusal of unsupported schema keywords before sending |
| `promptcache` | the stable-prefix rule and classifying each call's cache outcome | `llmkit/promptcache.py` and the prefix check in llmkit's retired OpenAI-compatible runner, reading llm-client's usage numbers |

  - llmkit's Anthropic and OpenAI-compatible HTTP clients are retired once their features have moved.
  - llm-client's `pre_send` hook is where the privacy policy's `llm` destination rule runs, so data is redacted under the data-class rules before it reaches a model. `Request.metadata` already has `approval_ref`, which is where a `decision:` reference goes.
  - The AI pack (`packs/ai.json`) contains llm-client, pricing, spend, structured-output, promptcache, injection-pack, llm-audit, llm-eval, prompt-registry and agentloop.
  - Order: these modules depend on one another by name, so the fold needs the registry and `resolve()` from the migration plan's Part A and Task 5. The same goes for the masking fold.
- Within the kit, each duplicated check should have one owner:

| Check | Owner |
|---|---|
| GitHub Actions pin rule | pipeline-lint (drop `gha-unpinned` from supply-chain-check) |
| Dockerfile FROM digest | container-kit |
| SBOM | supply-chain-check (artifact-attest calls it as a sibling) |
| Terraform lock and mirror | tf-bootstrap |
| Conventional-commit parsing | release-version (git-hooks uses it) |
| Secret patterns | `claude-hooks/kit/secrets-scan` (git-hooks calls it) |

## Build on

| Module | Extend with |
|---|---|
| `_integration` + `ci-entrypoint` | Most of ROADMAP 6. Add a root `ci.json` / `check_all.py` that also runs every existing suite through `devtools/run_tests.py --fail-on-resource-warning` and pipeline-lint. |
| `llm-eval` | A tamper-evident baseline using `llmkit/pins`: `gate()` records `results_sha256` and `cases_sha256` but is reported never to re-check them. Also run `drift.spread` over the judge's k samples. |
| `rag-lite` | `chance_at_k` next to recall, and a `grounded`-style claim check in `answer`. Keep `vecindex` for indexes too large for SQLite. |
| `redact` | A Claude hook mode (the guard ROADMAP 1 asks for) and an `llmkit` wrapper beside `untrusted.fence`. |
| `column-classify` | Tests, a `module.json`, and an adapter for catalog-harvest output. Tests and `module.json` done in 1cada3f (refactor/folds); the adapter is not built. |
| `claude-project-bootstrap` | Point its default at `claude-hooks/kit`: line 57 uses `Gates and Hooks/`, so it currently wires no hooks. Offer `guard.py`/`gate.py`, and use the `devtools/skills/test-writer` skill in place of its generic agent. |
| `lineage graph/catalog-harvest` | Four kit modules read its output, so add the fields they need: comment columns, Redshift privileges, `functions.csv` for Redshift procedures, and a `table`/`object` column for `tenant-isolation audit` and `column-classify`. As things stand, `catalog-comments` reports 0% coverage with no warning. |
| `recon` | Done in f461d88 (refactor/folds): one owner for `read_classified`. Original note: copy `read_classified` from `reports/reference-compare`. Recon's copy keys tags without the values (`recon.py:398`), so stale tags survive, and it only warns on an unknown label (`recon.py:406-408`). |
| `git-hooks` | Call `claude-hooks/kit/secrets-scan`, and fix the macOS install by using `pwd -P` in `install.sh`. The secrets-scan call is done in 9d7bfc4 (refactor/folds). |
| `artifact-attest` | Use supply-chain-check's SBOM, keeping its own as the fallback. Done in 9d7bfc4 (refactor/folds), with no fallback (decided 2026-12-25). |
| `report-pin` | Append certify events to a hash-chained log the way `llmkit/pins` does. |

## Keep as they are

These move unchanged to the places listed under Placement.

- Foundation and workflow: config-contract, env-doctor, log-kit, contract-check, feature-flags, service-skeleton, adr-log, handover-pack, notify, webhook-intake, workflow-runner, project-forge.
- Security, IaC and deploy: access-review, ci-oidc-federation, credential-rotation, egress-allowlist, policy-check, secret-adapter, supply-chain-check, drift-watch, naming-tagging, tf-bootstrap, change-window, container-kit, deploy-evidence, deploy-promote, release-version, smoke-probe, change-detect.
  - deploy-promote's ledger is operational state and deploy-evidence is the audit trail. Document the split; do not merge them.
- Data: data-profile, dq-assert, schema-contract, sql-lint, catalog-diff, catalog-comments, query-profile, load-patterns, sql-migrate, synth-data, backfill-plan, api-pull, restore-drill, dag-spec.
  - `api-pull` is ingestion and `llmkit/fetch.py` is polite scraping. They share retry rules but should not be merged.
- Sanitation and segregation: safe-extract, sanitize, access-policy-test, tenant-isolation, segregation-check.
- AI: agent-loop, llm-audit, prompt-registry, mcp-stdio, golden-run, model-registry-drift.
  - agent-loop does not duplicate `llmkit/agentloop.py`, which is the grading side and has no tool loop.
  - model-registry-drift is classic ML and low priority. Its `drift.py` overlaps `data-profile diff`.
- From `new stuff/`: report-pin, knowledge-pack, kb-id. kb-id chains into catalog-comments. Each needs tests and a `module.json`.

## Known defects

1. Stale paths that silently switch checks off *(checked by grep)*:
   - `dq-assert` (`dq_assert.py:56`) and `recon` (`recon.py:59`) never run the sqlglot read-only gate; they fall back to a regex check.
   - `agent-loop/tools/sql_read.py` is affected the same way.
   - `git-hooks/hook_runner.py:43` uses its own weaker secret patterns.
   - `claude-project-bootstrap` copies no hooks.
   - `_integration/tests/test_kit_scans.py` and `test_seam_dag_lineage.py` skip.
   - `env-doctor` and `config-contract` also contain the stale path.
   - `drift-watch/README.md` cites `Utilities/`, which only resolves on a case-insensitive filesystem.
2. `_integration/RESULTS.md` reports all green, but this Mac does not reproduce that. Two integration tests skip because of (1), and git-hooks has one failure: `install.sh` compares logical `pwd` with git's `/private/var` path.
   - The git-hooks failure is fixed in abcf817..475d125 (fix/known-defects). The two skips remain until the stale paths in (1) are fixed.
3. Defects in `new stuff/`, found by the librarian sweep and each reproduced on small inputs:
   - `report_contract`: `--columns a,a` gets the basis "certified".
     Fixed in a323976..cf38ac3 (fix/known-defects).
   - `report_pin`: copies `status: certified` from the definitions file, so a report shows as certified with no hash behind it.
     Fixed in a323976..cf38ac3 (fix/known-defects): `show` checks the hash.
   - `column_classify`: exits 0 when no DDL was read.
     Fixed in a323976..cf38ac3 (fix/known-defects): exits 2 with no DDL, and a classified column with no DDL is a finding.
   - `param_template` literal mode: turns `:p_region_code` into `'EU'_code`.
     Fixed in a323976 (fix/known-defects).
4. Action pin skew. devtools templates pin `actions/checkout` v7.0.1 and every kit workflow pins v4.2.2. `CONVENTIONS.md` allows first-party `actions/*` only, while devtools uses `astral-sh/setup-uv`.
   Done in c6e199c..70436f5 (refactor/folds): one checkout pin, `astral-sh` allowed.
5. Copied helpers have already drifted:
   - four JSON-schema validators that disagree: agent-loop, mcp-stdio, structured-output, `llmkit/jsonschema_lite`;
   - five copies of the SQL comment stripper;
   - two RRF implementations and two offline embedders.

   The kit's drift check (`_integration/golden-drift.json`) then tracked three helper groups, none of these.

   Done in 6a97911..e604f4e (refactor/folds): the JSON-schema validators in 6a97911, the SQL comment strippers in a56ae1c (sql-text), RRF and the embedder in e604f4e. The drift check now keeps only reasoned copies: `kitpath`, `libpath`, `service-dockerignore` (close-out commit).
6. `llm-client` checks its budget against the ledger total before each call but reserves nothing, so parallel calls can overshoot it. `llmkit`'s `Spend` reserves first.
   Fixed in 3f0befc..faad3e0 (fix/known-defects): the budget is reserved before each send, and a stuck reserve can be released.
7. More defects. The seven verifier items were each reproduced on a scratch copy at 0b0d1b7. The two marked high are safety checks that fail open, and I read the code for both myself *(checked)*.

| Module | Defect | Severity | Fix |
|---|---|---|---|
| deploy-promote | The change window fails open. A missing `../change-window` returns True (`deploy_promote.py:263-265`). Any exit code other than 0 or 1 is "skipped" and the deploy proceeds (`:274-275`). The shipped `promote.example.json` passes no `--config`, so change-window exits 2 and the check is skipped by default. *(checked)* | high | Only exit 0 proceeds. A missing script or any other code refuses unless the window is explicitly marked optional. Validate the args at config load. **Fixed in 1b31dd9..0857806 (fix/known-defects).** |
| data-profile | `--sensitive` still writes quantiles (a real row value at p50 in the repro), value patterns that show each value's length and format, and the length histogram. This happens in CSV mode (`data_profile.py:286-304`) and DB mode (`:405-408`, `:457-461`). *(checked, CSV path)* | high | Suppress quantiles, patterns and histogram for sensitive columns, and skip the quantile SQL, in the CSV, DB and compile paths. **Fixed in 37a0551 (fix/known-defects).** |
| deploy-promote | `approved_at` is set to the gate time for every approver (`:299-305`), because `--approved-by` takes only a name. | medium | Rename the field to `checked_at`, or accept `NAME@ISO8601`. **Fixed in 1b31dd9..0857806 (fix/known-defects).** |
| workflow-runner | The effect is recorded only after dispatch (`workflow_runner.py:608-615`). A crash in between re-runs the side effect on resume, as reproduced. | medium | Write a `started` effect row before dispatch, and send `started`-without-`done` to `needs_review`. **Fixed in 69fd77c..6005204 (fix/known-defects).** |
| workflow-runner | A write step with no `idempotency_key` gets a key from its id plus inputs, in an effects table shared across runs (`:594`, `:642-644`). A fixed-argv step runs once ever; three runs gave one execution. | medium | Cache only steps that declare a key, or put `run.id` in the default key. Have `validate` warn on a write step with no key. **Fixed in 69fd77c..6005204 (fix/known-defects).** |
| mask-clone | The manifest has no `kind`, no `flow` and no top-level `outputs` (`mask_clone.py:515-522`), so `segregation-check` rejects it (`segregation_check.py:223-233`), even though its docstring says mask-clone is accepted. It fails closed. No seam test covers this pair. | medium | Write `kind`, `flow{source_env,target_env}` and `outputs[{sha256}]`, and add the seam test. **Fixed in 9e5daa2..7aeed6d (fix/known-defects).** |
| sql-migrate | Partly confirmed. A failed history insert does exit 1. On a non-transactional engine, though, the DDL is already committed and the fallback FAILED-row write is swallowed (`sql_migrate.py:448-453`). The result is an applied migration with no history row, which the next apply re-runs. CliAdapter's JSON ledger can drift the same way (`:545-555`). | medium | Report "applied but unrecorded" with a distinct exit code. **Fixed in d16ab12..977a1cc (fix/known-defects).** |
| llm-audit | A lock older than 60 s is deleted with no owner check (`llm_audit.py:150-152`), and the old holder's exit then removes the new owner's lock (`:159-164`). Both were reproduced; the hash chain can fork. | medium | Put PID and a token in the lock, break it only if that PID is dead, and unlink only on a token match. **Fixed in c40956d..717c380 (fix/known-defects).** |
| prompt-registry | Partly confirmed. `llm-eval --mark-evaluated` is gated properly, but the standalone `mark-evaluated` takes free text `--ref` and certifies with no eval (`prompt_registry.py:211-224`), and `verify` accepts it. | medium | Require `--eval-run <dir>`, check its `results_sha256` and that the prompt's cases passed, and have `verify` re-check it. **Fixed in ad590f1 (fix/known-defects).** |
| ci-entrypoint | On timeout, `ci.py` kills only the direct child (`proc.kill()`, about line 253). The step is not started in its own process group, so its grandchildren, such as a test runner's workers or a server, keep running. Found by the library audit; I read the code *(checked)*. | medium | Start each step with `start_new_session=True` and kill the group (`os.killpg`) on timeout. **Fixed in fcb3470..6f74780 (fix/known-defects).** |

`deploy-evidence` appended to its hash-chained ledger with no lock or exclusive create. It is now reproduced: concurrent appends forked the chain in 5 of 5 runs. Fixed in 7cbddae (fix/known-defects) with a ledger lock.

Also fixed in that branch, beyond the list above:

- `segregation-check` flags a late `checked_at` as approval after the deploy (0857806).
- `sql-migrate` gained `mark-applied`, which records an applied but unrecorded migration. The plan's advice, `baseline`, refuses once any migration is recorded, so it was a dead end (445e2be).
- The holder lock became one file, `_holderlock.py`, copied into llm-audit, llm-client and deploy-evidence. Superseded by f461d88 (refactor/folds): it is now the `holder-lock` lib, which llm-audit and deploy-evidence resolve by name and llm-client reaches through the `spend` lib; the copies and their drift group are gone.
- `llm-eval` gate re-checks the baseline's recorded hashes (5f2ff10..55eb354).
- `structured-output` no longer treats `True` as `1` in `enum`, `const` and `uniqueItems` (60df7ac).

## Finding things by name

### The problem

Code finds other code by a relative path written into it, such as `HERE.parent / "llm-client"` or `../../Gates and Hooks/...`. When a folder moves, the path goes stale. Where the dependency is optional, the code then falls back to something weaker and says nothing. This is behind most of Known defects item 1.

The library records the general form as [Parts of a repo find each other by a hard-coded relative path](<../Projects/pattern library/anti-patterns/components-find-each-other-by-hard-coded-path.md>): a hard-coded path is a second copy of the layout, and nothing keeps it in step with the real one. The silent case here is [Optional sibling at a stale path degrades in silence](<../Projects/pattern library/anti-patterns/optional-sibling-at-a-stale-path-degrades-in-silence.md>).

### The fix

A registry file, `registry.json` at the repo root, maps stable names to paths. All cross-folder references go through it. This is the library's [Components resolved by name through a generated registry](<../Projects/pattern library/patterns/components-resolved-by-name-through-a-generated-registry.md>).

- **Register components, not every file.** An entry is a module, meaning a folder with a manifest such as `module.json`, plus the specific files other code reaches into, which that manifest names (for example `secrets-scan.scan_text`).
  - Files inside a module keep their relative paths, because they move with the module.
  - A registry of every file would change on every commit and cause merge conflicts on every branch, while most files are never referenced from outside their folder.
- **It is generated, never hand-edited.** A script builds it from the manifests. It rejects duplicate names and manifests that name files which do not exist.
- **It is refreshed on commit and checked in CI.**
  - A pre-commit hook regenerates it and stages the result, so a move and its registry change land in one commit, and a move shows up in review as a one-line diff.
  - Hooks can be skipped, so CI regenerates it again and fails if the committed copy differs.
- **Code resolves by name, and a missing name is an error.** A small `resolve("llm-client")` helper reads the registry.
  - A dependency that is genuinely optional is declared optional in the manifest.
  - When an optional dependency is missing, the helper prints one warning naming what is missing and what runs instead. It never falls back silently.
- **A lint closes the back door.** A check fails on any path that leaves its own module (`../` across a module boundary, or a hard-coded folder name of another module) outside the resolver.
- **Docs are covered by the link checker.** Markdown cannot call a resolver, so the registry also drives a link check that fails on a cross-folder link to a path no longer in the registry.

`project-forge`, `_integration/run_all.py`, the seam tests and `golden-drift.json` all switch to resolving names. That is what lets modules move into the new layout.

The registry, the resolver and the lint together are a reusable guardrail for any multi-part repo, so they belong in `guardrails/` (or `libs/` for the resolver alone).

## ../cli-tools

`/Users/malik/Documents/cli-tools` is a separate git repo, mostly Go:
- `logq`: about 600 lines; SQL-like WHERE over JSONL.
- `notify`: runs a command, then posts a macOS notification.
- `portkill`.
- An empty `Rust/` folder.
- `TOOL-IDEAS.md`.
- `kg/kg.txt`: design notes for a personal knowledge graph.

None of it should move here.

- **It serves a different purpose.** cli-tools holds compiled personal-workstation tools, and some of them exist to learn Go and Rust. This repo is the toolkit carried between engagements. `TOOL-IDEAS.md` and `kg.txt` also name an employer and describe the work machine, and this repo's README rules out that kind of content.
- **There are two name clashes:**
  - cli-tools `logq` and log-kit's `logq.py` both query JSONL logs. The Python one does more: follow a correlation id, count-by, slowest, and a CI fail-on gate. The Go one has an expression language with LIMIT.
  - cli-tools `notify` (a desktop notification when a command ends) and the kit's `notify` (reviewed team messages, drafts unless `--send`) do different jobs.

  Both pairs are legitimate repetition, but if both end up on PATH, one shadows the other. Rename one in each pair, or give the kit's Python tools a prefix.
- **TOOL-IDEAS overlaps the kit in two places:**
  - Idea 7, a Rust `redact`, is the kit's `redact`. Its detectors and its labelled self-test corpus could serve as the Rust port's specification and test set, rather than being designed again.
  - The event log that ideas 1–3 want would use the same JSON-lines shape that log-kit defines in `SCHEMA.md`. Adopting it would let both `logq`s read it.

## ROADMAP status after the move

| Item | Status |
|---|---|
| 1 Personal data | Mostly closed by redact, column-classify, mask-clone and safe-extract. Missing: the hook that asks before unmasked data leaves. |
| 2 Profiling and contracts | Mostly closed by data-profile, schema-contract and dq-assert. dq-assert cannot check a CSV directly. |
| 3 Database access | Open. Read-only checks exist in several modules, but there is no shared DB-API layer with row/time caps, runlog logging and a schema dump. |
| 4 Batch APIs | Open. llm-client is the natural place for it. |
| 6 One check command | The pieces exist (see Build on). Fix git-hooks first or it fails on day one. |
| 7 Packaging | Unchanged. Applies to the libraries only; the kit ships through project-forge. |
| 8 Evaluation runner | Mostly closed by llm-eval. Missing: variants side by side in one run, and a baseline protected by `pins`. |
| Smaller: shared response cache | Closed inside the kit by llm-client's `cache_dir`. llmkit does not use it. |

## Refactoring queue

Marked for refactoring, not yet done.

- **Rename `new-new/notify` to `msg-team`** (decided, Malik, 2026-12-25). It is a Python script (`notify.py`, 557 lines) that sends reviewed team messages: email, webhook, Slack, Teams, SES; drafts unless `--send`. `../cli-tools/go/notify` is a Go binary that posts a macOS notification when a command finishes. The jobs are different, but the shared name would collide as soon as either is installed as a `notify` command. The rename touches:
  - the module folder and its `module.json` name;
  - the `webhook-intake` and `workflow-runner` references, if any;
  - forge recipes, and the kit README table.
- **Write a workflow for renaming a module without drift.** Do this before the notify rename and before the layout move, which is many renames at once. It depends on the registry described in "Finding things by name". The steps:
  1. Change the name in the module's manifest.
  2. Regenerate the registry. The old name stays as an alias that resolves with a deprecation warning, for one release.
  3. Run the cross-boundary path lint and the docs link check. Both list every reference still using the old name or path.
  4. Search for the old name in plain strings the lint cannot see: READMEs, docstrings, config examples, CI files, the pattern library's source citations.
  5. Fix them all in one commit, which also carries the registry change, so the rename reviews as one unit.
  6. Run the whole-repo check (`_integration/run_all.py` and every suite) and the forge pack/export.
  7. Remove the alias in a later commit once nothing resolves through it.

  The workflow belongs in `standards/` as a written procedure. A `rename-module` script that does steps 1–3 and prints step 4's search belongs with the registry tooling in `guardrails/`.

## To build, outside the folds

Work that came out of the folding discussion and is not part of any fold. Much of it already exists as working code in two of Malik's earlier repos, `/Volumes/job search` and `/Volumes/skill-generator`. They predate this kit and serve other purposes, so they are sources to take ideas and code from, not copies to keep in step. They were read for this list on 2026-12-19, and the paths and line numbers below were checked then.

### Document classification through a citation engine

Documents are generated in code, as `reports/` does now and as the job-search repo does. The engine mirrors the job-search provenance workflow:
- it traces each value or claim in a generated document to its source;
- the document inherits its sources' classifications, read from their manifests;
- it validates the result against the rules for the document's destination;
- it allows a classification for a specific document or a class of documents, through the decision queue.

It depends on manifests that carry classes, policy version and decision references, and on `resolve`/`explain` accepting a list of sources. The masking fold builds both.

Parts to build from:
- **Citations:** `llmkit/cite.py`, which is already ahead of the job-search copy. Each source leaf gets a path id, a citation is `{kind, id, supports}`, it is checked by lookup, and `resolved()` writes the source text next to each citation for audit.
- **Regions that may and may not be cited:** job-search `profile_claims.py` (`CITABLE`/`NOT_CITABLE` at lines 48-60, `verify_span` at line 149). It refuses by default, with a reason for each refused region. A region's class and whether it may be cited are the same kind of declaration, so this becomes the source side of document classification. The region names and patterns move into config.
- **Presence checks after rendering, without a model:** job-search `grounding.py` (68 lines) and the `check_*` functions in `score_gate.py`. Every closed-vocabulary identifier in the output must exist in the source. This becomes a `presence-check` module beside `llmkit/grounded.py`, which only covers generation time.
- **Findings routed to an owner, with the verdict computed in code:** job-search `generate/gates/signals.py` and `verdict.py`.
- **Resumable chains of gates:** job-search `testbench.py`. Each gate writes its full state forward, so a run can restart from any gate.
- **Run-manifest extras:** job-search `observability/manifest.py` has `rubric_sha`, a hash of the exact rubric bytes, which the toolkit's `llmkit/manifest` lacks. Classification manifests should record it.

### A message gate for outgoing messages

For `msg-team` (today's `new-new/notify`). Before a draft is written, check the rendered text with redact's detectors under the policy's `message` rules. Add a known-values list built from the classified columns of the data the message was rendered from. Patterns cannot catch names; this can. Refuse the draft if anything is left.

Parts to build from:
- **Send guards that hold without a Claude Code session:** job-search `guards.py` (`assert_no_send` at line 229, `assert_not_secret_path` at line 303, `assert_not_human_authored` at line 331). It is the same deny floor as the PreToolUse hook, called from code, so it also holds under cron. It becomes `guardrails/send-floor`, minus the job-board vocabulary.
- **A tripwire that refuses a source carrying a forbidden block before it goes to a subagent:** job-search `profile_privacy.py` (43 lines). The forbidden keys move into config; it can serve the `llm` destination rule.

### A decision queue and review gate

Two-person sign-off and independent review. It is already in Malik's backlog. No structured decision record with an id exists in either repo yet; job-search records decisions as prose. The closest working design is skill-generator's review gate (`shared/review-gate/review_gate.py`, 1,145 lines), and the toolkit has nothing like it:
- **Attestation tied to a content hash:** `.review-attestation.json`. Any edit after review relocks the gate. `attest` is the only writer, and every attempt is appended to `.review-history.jsonl`.
- **Override with a named owner:** `cmd_override`, line 831. It refuses without `--reviewer` ("Someone owns this decision"), requires a justification of at least 20 characters, and takes `--covers` globs; every later `check` repeats what nobody reviewed. This is the sign-off primitive. The queue adds a second signer and an independent-review field.
- **Independent review:** `orchestrate.py` and `check_lens_coverage`. Each review lens needs its own run and evidence tied to the content hash, and unconfirmed findings go to a human.
- **One writer for the records:** skill-generator `shared/hooks/guard.py` denies hand edits to attestation files. Generalised, the rule becomes "only the decision tool writes decision records", and it protects the queue's ledger and the classification `decision:` references.
- **Code-side twin:** job-search `generate/gates/critique_gate.py` (233 lines) stops unreviewed items being marked shippable without a session.
- **Keeping human decisions across resets:** job-search `preserve.py` (412 lines) snapshots every human-decided record before a reset and restores selectively.

Until the queue exists, a classification entry carries `decision: {by, justification, covers}` in the override's shape, and it is written to an append-only history. Once the queue issues ids, `decision:` holds the id.

Packaged as a review pack (review gate, orchestrator, lens rubric, tiers), it can gate any generated artifact: skills, reports, and documents from the citation engine.

### Smaller items

- **A registry of LLM handoffs:** job-search `judge/handoffs.py` (`Handoff` at line 148). It declares, for every step where a model answers a request file, the request and response shapes, how a missing answer fails, and which agent is confined to it. It becomes `libs/handoffs`, without the 13 pipeline-specific entries.
- **An import-confinement check:** job-search `drift/shadow.py` (`scan_confinement` at line 193). An AST scan proves a package never imports a forbidden writer. The toolkit's `llmkit/drift/shadow.py` dropped it. It can show that classification and redaction code cannot write raw output.
- **Docs generated from a git-aware inventory:** job-search `docgen/io/collect.py`. The toolkit has only the marker-splicing half (`llmkit/docmarkers.py`).
- **Git-aware file listing for hashing,** which hashes what a clone would get: skill-generator `_shippable_via_git`. Wanted by `artifact-attest` and by manifest hashing.
- **Hook nudges once per change, not once per turn:** skill-generator `review_gate_hook.py`. The toolkit's `claude-hooks/gate.py` repeats its nudge every turn while records stay pending.
- **The worklist-contract rules** in skill-generator `PATTERN.md` (incident classes a-g) exist only as prose. They become a validator in `libs/` plus a `standards/` doc.

### Mined from earlier repos

A full pass on 2026-12-19 over job search, skill-generator, the Claude skills in `velvetmotion/Desktop/skills` (rca, docket-llm, blind-review, review-harness, lna, tailor-artifacts), career-graph, velvet-motion, DTX-M12, ForScore, Loop_Master, SPD-SX-PRO, stemset and stem-models. Every cited file was confirmed to exist; the line numbers come from the reading agents. Domain code (audio, MIDI, job boards, firmware reverse-engineering) was left out. Grouped by where each item lands:

**guardrails/**
- **In-process egress guard:** skills `rca/rca/_net/egress_guard.py` and `spawn_guard.py`.
  - It denies by default: it patches socket connect and send and the resolvers, and adds a `sys.addaudithook` that fails closed.
  - Allowed destinations are host and port pairs, with each name's resolved IPs pinned to its port.
  - `spawn_guard.py` covers `os.system`, `exec`, `spawn`, `popen` and `posix_spawn`.
  - Its docstring states what it does not cover.

  It complements `new-new/egress-allowlist`, which probes network position and renders firewall rules.
- **Import-allowlist lint and architecture lint:** `rca/tools/lint_egress.py` and `lint_arch.py`.
  - The egress lint fails the build on any import that is not on its allowlist.
  - The architecture lint enforces six rules: no import cycles, no reflection, capabilities injected, I/O never touches the network, every gate declares its fail direction, and a 300-line cap per file.
- **Source-hash self-check:** `rca/rca/selfcheck.py`. A lint pass is tied to the hash of every source file and of the lint itself. The tool refuses to run when the hash differs, which covers a client box with no CI.
- **Mass-change cap:** job-search `delist.py`. A bulk close or delete is applied only under `max(cap_min-1, cap_pct * examined)`. A source that failed to load changes nothing, and records a person decided are never touched.
- **Declarative patch table:** DTX-M12 `firmware/build_patch.py`. Each entry is offset, expected bytes, new bytes. The tool aborts if any expected value differs and never edits the original.

**libs/**
- **Gate framework with a fail direction:** `rca/rca/gates/base.py`, `runner.py` and `config.py`.
  - Every gate must declare whether it fails closed or open, and one runner applies that.
  - The config loader resolves any ambiguity to the strict mode.
  - The lax mode needs a written affirmation.
- **Judge worklist (emit, judge, ingest, decide):** skills `docket-llm/docket.py` (with the same kernel in `blind-review/review.py` and `lna/lna.py`).
  - Each request file describes itself.
  - Several isolated runs are averaged, and disagreement between them is flagged.
  - Each item keeps an audit record: input hash, rubric hash, history, and a loud diff on re-judge.
  - A skeptic pass covers items near the cut.
  - `decide` is the only writer of the human decision.

  A `--blind` mode carries `blind-review`'s rule: the judge sees only the artifact, the rubric and a pack.
- **Judge-run hygiene:**
  - **Cumulative merge:** a "no answer" never erases a real grade (job-search `rank/merge/cumulative.py`). A bare `{id: score}` reply raises instead of reading as "no answers" (`rank/io/responses.py`).
  - **Cycle stamps:** checked between request and response, with leftover responses parked rather than deleted (`score_api.py`, `run.sh`, `docs/harness/CONTRACTS.md`).
  - **Resumable per-call fan-out:** each reply is appended to a JSONL file as it lands, the first call warms the cache, and a reply whose citations fail is retried with the failures listed (`score_api.py`).
  - **Re-score only near the cut,** failing toward re-scoring (`rank/rescore/__init__.py`).
  - **Loop until dry:** passes repeat until one finds nothing new, and an empty answer counts as progress (`jdx/ingest.py`).
- **Append-only investigation record:** `rca/rca/record/model.py`. Events are sequenced, verdict and sign-off are set once, and the record is a projection rebuilt from the log. `reports/root-cause` would render it.
- **Requirement coverage:** career-graph `src/graph.py`.
  - Requirements and evidence are linked by judged edges, strong or partial.
  - Coverage state is derived, never stored, and "uncovered" is simply the absence of an edge.
  - An edge goes stale when its evidence's hash changes.
  - A query finds evidence that is the only support for a requirement.

  It serves control matrices, SOW checklists and acceptance audits.
- **Binary round-trip:** ForScore `forscore_4sb.py` and Loop_Master `loopmaster/ysfc_rw.py`.
  - An undocumented container is parsed without being interpreted.
  - An untouched load must write back byte for byte, and `verify` exits 1 if it does not.
  - Edits are made on a copy, so a rejected edit changes nothing.
- **Safe write with read-back:** ForScore `cmd_inject_stop`, DTX-M12 `setlist_sync.py` and Loop_Master `kit.py`.
  - The tool refuses when the output path is the input path.
  - Before writing it checks the target holds the expected value.
  - After writing it reads every field back and returns the mismatches.
- **Single-resource lock:** Loop_Master `loopmaster/hw.py`. One `flock` guards one physical resource.

**tools/**
- **Protocol spy:** DTX-M12 `midi-tools/m12_midi_spy.py` and `m12_dump_decode.py`.
  - It has three modes: monitor, bridge, and an emulator that fakes the device.
  - Both directions are logged with a timestamp.
  - The decoder has a self-test, and raw captures are kept as fixtures that can be replayed.

  The general form is a forwarder with a pluggable decoder.
- **Time triggers:** job-search `timebound.py`.
  - It reports items that are overdue or have gone cold after N days, and items entering a new stage (a seen-state file prevents repeats).
  - The date can be injected.
  - A dry run writes nothing, and before the configured window opens a run only reports.
- **Scratch sweep:** job-search `cleanup.py`. It deletes anything not on an allowlist, as a dry run by default. It should also check that every filename the code references is on the list; the comments record two misses that check would have caught.
- **Markdown to PDF through headless Chrome:** velvet-motion `tools/md2pdf.mjs`. A paragraph marked as an internal note is stripped before the file can reach a signer. It belongs beside `reports/md2docx`.
- **Fuzzy-matcher benchmark:** Loop_Master `loopmaster/tests/test_match.py`. Known items are degraded on purpose and top-1 and top-5 retrieval is measured. The same method applies to entity matching.

**delivery/ and llm-client**
- **Generic REST MCP server:** velvet-motion `zoho-mcp/server.mjs` and `lib.mjs`. It retries once after a 401. The token cache is keyed on the identity, so switching credentials takes effect at once. Credentials live outside the repo in a directory named by an environment variable, and setup refuses to overwrite them without `--force`.
- **Local-model support:** stemset `src/backend.py` and `src/preflight.py`.
  - Backends are tried in order, and every output records which one produced it.
  - `model: auto` resolves by keyword, and the result is pinned after an A/B, with the reason recorded beside the pin.
  - The preflight checks that heavy dependencies are importable (without importing them) and that the model cache has enough free disk space.
  - stem-models shows models identified by content hash, and by a hash prefix in the filename.

  These go to `model-registry-drift` (resolve and `verify-cache`), `env-doctor` (a local-models check set) and llm-client's ollama path.

**scaffolding/ and standards/**
- **Review workflow front end:** skills `rca/reviews/full-review.js`.
  - Work is split into file clusters times review axes.
  - Each finding goes to three skeptics, and two of the three must confirm it.
  - Severity is judged as raised, and refuted serious findings go to a human.
  - A single agent writes the result, and attest refuses it if the content hash has moved.

  It feeds the review gate above.
- **Skill format:** the six skills share one layout: `SKILL.md` with "When to use" and "NOT for" sections, a contract block, and emit, ingest and decide commands. The kit's one skill, `devtools/skills/test-writer`, already matches. Kit capabilities that are run as skills get a `skills/` folder in this shape.
- **Working-method templates:**
  - stemset's handoff order and build tracker (`HANDOFF.md`, `BUILD_PLAN.md`), with `[GATE — you]` markers;
  - stemset's lane-split brief (`COWORK.md`), whose first task is "read everything, report what differs from the documented state, change nothing";
  - velvet-motion's convention of marking each claim verified, unverified or wrong, with the date and method of checking (`CLAUDE.md`).
- **A vetted probe with a narrow allow rule:** skills `review-harness/egress_probe.py`. Each destination is hard-coded, and no argument may widen what the probe can reach.
- **Shell stage wrapper:** job-search `run.sh`. A stage is recorded only with a final status, and a test extracts the helper functions verbatim and runs them.
- **Single-file publishable tool:** ForScore `pyproject.toml`.

Pattern and anti-pattern candidates from the same pass are listed in the scratch notes and go to the librarian, which reads each source itself.

### Library intake from machines that are not Malik's

`new-v3/seed_pattern_library.py` existed to fill library entries on a machine that cannot hold the library. Writing straight into the library breaks the rule that only librarians write it, and the seed format is not the library's. What is needed instead is an intake path: the other machine submits entries, and a librarian on Malik's machine reconciles each one against the library and commits. Two candidate shapes:
- **Inbox repo or issue queue.** Submissions are pushed to a separate, write-only inbox; a librarian pulls and drains it. Least to build; the submitting machine needs a git credential scoped to the inbox.
- **Intake API.** A small HTTP endpoint built on `webhook-intake` (signed submissions, idempotent by entry id) queues entries; the same librarian drains the queue. No git credential on the foreign machine.

Either way the submission format is the seed's entry format (it is what `devtools/library_checklist.py` parses), and the librarian, not the submitter, decides merge, sighting or new entry. Until one exists, `seed_pattern_library.py --apply` must not be run against the real library.

### Library

- **A pattern entry for "the module that writes a format owns its reader".** A librarian adds it once this doc and the folding plan are committed. It counters `every-consumer-parses-the-shared-file-itself`.

## new-v3/capabilities

Added 2026-12-25, merged into master at 97305e7. The branch brought three things:
- **`new-v3/capabilities/`:** 147 single-file stdlib capabilities, 26.6k lines, with 2,735 tests.
- **The pattern-library seed:** `new-v3/pattern-library-seed.md` and its splitter `seed_pattern_library.py`.
- **`.claude/agents/repo-miner-orchestrator.md`:** the agent that produced them.

The folder's README defines a capability as something below a module: you paste it into a module, or import it from `libs/` once that exists.

How it was checked:
- All suites pass on 97305e7:

  | Suite | Result |
  |---|---|
  | Capabilities | 2735 OK |
  | Integration | 1461 / 0 / 55, drift clean |
  | devtools | 86 OK |

- Three read-only reviews, 49 capabilities each, read every file, grepped the kit for overlap and reproduced each defect with `python3 -B`.
- I re-ran or re-read four of them myself: `gap_register`, `decision_merge`, `threshold_margin` and `headroom`.
- The full reviews, with repro scripts that run from any directory, are in [docs/reviews/2026-12-25-new-v3/](docs/reviews/2026-12-25-new-v3/).
- None of the 147 contain personal data.

### Overlap with the kit

Five capabilities duplicate a module that already exists:

| Capability | Already in | Which is stronger |
|---|---|---|
| `chain_verify` | deploy-evidence `chain_problems`, llm-audit `verify` | the kit: it recomputes each digest, the capability only checks links |
| `rowset_fingerprint` | recon | recon owns the SQL side; the capability adds buckets but has three defects |
| `temporary_lifecycle` | feature-flags `flags_lint.py` | same finding kinds |
| `version_lock` | prompt-registry lock | the capability passes on an empty lock |
| `generated_artifact` | knowledge-pack `cmd_verify` | the capability is the general form, also wanted by handover-pack `stale_generated` and the per-module contribution test |

The rest:
- **30 partly overlap.** A module already has a narrower version, for example artifact-attest's `write_zip` and `deterministic_archive`.
- **37 would serve a named module** that has no version today. For example, notify has no suppression, which `escalate_once` provides; synth-data's `rng_for` would use `keyed_random`.
- **75 have no counterpart.**

Most of them land on work this doc already plans:

| Planned work | Capabilities |
|---|---|
| decision queue | `approval_digest`, `decision_merge`, `review_hash`, `gap_register`, `decide_number` |
| mass-change cap | `blast_radius`, `shrink_gate`, `held_removal` |
| masking and message gate | `secret_sink`, `redact_or_fail`, `privacy_scan`, `public_projection` |
| llm-client split | `usage_meter`, `run_budget` |
| delivery | `set_manifest`, `immutable_archive`, `pointer_publish`, `junit_gate` |

`junit_gate` would replace `deploy_evidence.junit_summary`.

### Overlap inside the folder

This is the bigger finding. The 147 come down to about twenty mechanisms, and most mechanisms are implemented several times with different rules. The defects cluster where those copies disagree.

| Mechanism | Capabilities |
|---|---|
| Verdict roll-up, never pass on empty | `verdict_rollup`, `fail_closed_rollup`, `evidence_rollup`, `attested_verdict`, `evaluated_scope`, `coverage_denominator`, `checked_population`, `fitness_envelope`, `verdict_tripwire`, `readiness`. Three different empty-input behaviours. |
| Absence is not proof, freshness | `absence_verdict`, `endpoint_proof`, `freshness_window`, `vouched_freshness`, `decay_pin`, `settle`, `witness_quorum` |
| Declared against present | `link_graph`, `reciprocity`, `propagation_diff`, `catalog_parity`, `router_reachability`, `dead_definition`, `dead_flag`, `exception_register` |
| Hand-kept facts in documents | `doc_claims`, `hand_count`, `enumeration_anchor`, `clause_sync`, `stale_comment`. `hand_count` and `doc_claims` hold the same detector twice. |
| Canonical form and approval pins | `canonical_json`, `review_hash`, `approval_digest`, `config_cache_key`, `descriptor_identity`, `intent_pin`, plus six module copies |
| Test-run honesty | `junit_gate`, `test_report_gate`, `suite_floor`, `check_executed`, `unfalsifiable_test` |
| Did the write land | `submission_ledger`, `may_have_landed`, `landed_assertion`, `step_outcome` |
| Leases and claims | `leased_claim`, `subject_claim`: same mechanism, two APIs |
| Forward-only pointers, immutable names | `published_pointer`, `pointer_publish`, `watermark_advance`, `version_lock`, `immutable_archive`, `monolith_pin` |
| Budgets and deadlines | `nested_budget`, `sub_deadline`, `deadline_read`, `path_budget`, `run_budget`, `headroom`, `threshold_margin` |
| Shrinking populations, loosening | `shrink_gate`, `shrink_ratchet`, `blast_radius`, `held_removal`, `loosening_audit`, `accepted_baseline`, `suppression_hygiene` |
| Temporary things | `temporary_lifecycle`, `suppression_hygiene`, `exception_register`, `dead_flag`, `plan_status`, `deferral_markers` |
| Tracked against ignored | `ignore_contract`, `harness_reachability`: one copied `_matches`, which shares a defect |
| Allowlist projection | `field_allowlist`, `privacy_scan`, `public_projection` |
| Parameters and placeholders | `parameter_contract`, `template_params`, `unfilled_slot`, `spec_loader` |

### Defects

There are 70 reproduced defects (25, 28 and 17 by batch) and 30 suspected ones. Per-file detail is in the reviews. They fall into a few classes, and most classes cross mechanisms:

- **Empty input reads as pass, against the README's own rule.** About twenty capabilities do this, among them:
  - `held_removal` releases when no source was named.
  - `version_lock` passes an empty lock.
  - `attested_verdict` passes with `floor=0`.
  - `prefilter_parity` proves a claim over zero positives.
  - `result_envelope`, `suite_floor` and `unfilled_slot` also pass on nothing.
- **NaN passes.** `absence_verdict`, `headroom`, `hook_liveness` and `threshold_margin` all read NaN as within limits or alive. `rowset_fingerprint` raises `OverflowError` on inf.
- **A repeated name: last or first wins.**
  - `fail_closed_rollup` lets a later deny through as allow.
  - `evaluated_scope` loses a fail.
  - `evidence_rollup` raises the band when one source is counted twice.
  - The same happens in `set_manifest`, `suppression_hygiene`, `history_sweep` and `pointer_publish`.
- **Digests that change by process or by Python version.** Sets are hashed in hash order in `config_cache_key` and `review_hash`. `monolith_pin` hashes `ast.dump`, which differs between 3.11, 3.12 and 3.14.
- **Separators that aren't escaped.** Distinct rows collide in `rowset_fingerprint`, and distinct seeds collide in `keyed_random`.
- **A bare string iterated as characters:** `scope_stamp`, `sql_identifier`, `run_budget`, `single_root`.
- **Security-relevant:**
  - `address_guard` allows NAT64 (`64:ff9b::7f00:1`) and IPv4-compatible loopback.
  - `artifact_evidence.verify` hashes files outside `root` through `../`.
  - `effect_adjudication` lets `echo $(deploy.sh)` through.
  - `field_allowlist`'s identity guard is case-sensitive.
  - `secret_sink` passes bytes and dict values.
  - `redact_or_fail` passes the placeholder to `re.subn` as a template.
  - `oracle_independence` misses `from sys import path`.
- **Destroys state:**
  - `decision_merge` loses a decided row on the second merge.
  - `gap_register` drops the prefix and width on the second item.
  - `submission_ledger.confirm` replaces a confirmed remote id.
  - `decide_number` allows supersede cycles.
  - `deterministic_archive` rewrites newlines inside binary entries by default.
- **The docstring promises something the code doesn't do:**
  - `chain_verify` says `digest_of` is injected, but `verify` has no such parameter.
  - `nested_budget` says an equal pair is flagged, but it isn't.
  - `quantity` says comparison refuses mixed units, but it doesn't.
  - `keyed_random` and `path_budget` say names can't collide, but they do.
- **Not 3.9-safe:** `tests/test_opaque_failure.py:54` uses a 3.10 signature of `traceback.format_exception`.

Why 2,735 tests missed these: each suite leads with the unsafe default its own capability exists to prevent, as the README asks. But NaN, duplicates, empty input, hash seed and Python version are inputs no capability owns, so no suite owned them either. One shared property suite per mechanism, run over every capability in it, would catch each class once.

### The seed and its splitter

`seed_pattern_library.py --apply` writes straight into the pattern library. Only librarians write the library, so it must not be run that way. Its own premise, that the library "does not exist yet", is also out of date. A librarian is carrying the 59 seed entries into the library as source material instead.

### Recommendation

Fix and consolidate the capabilities before migration Part A moves anything into `libs/`:
1. Merge each mechanism into one small module with one set of rules for empty input, NaN and repeated names. Following "small modules and packs", that's roughly twenty libs rather than 147 files.
2. Fold the five duplicates into the modules they duplicate.
3. Fix the 70 defects test-first, starting with the security and state-destroying ones.

**Decided (Malik, 2026-12-25): consolidate.** The design is `docs/superpowers/specs/2026-12-25-capability-consolidation-design.md`: `ground-rules` plus 25 mechanism libs, every capability assigned once, all 2,735 tests carried by a ledger. The plan is `docs/superpowers/plans/2026-12-25-capability-consolidation.md`. It runs after migration Parts A+B, alongside the folds.

## Decided 2026-12-25

- `new-new/notify` becomes `msg-team` (see Refactoring queue).
- Shared helpers are imported by name through the registry, not copied. A copy stays only where there is a stated reason for it, such as the bootstrap that finds the registry; each such copy has a drift group.
- One `actions/checkout` version across the kit and the devtools templates, pinned by commit hash, with `astral-sh` on the owner allowlist. The version is chosen when the change is made, from the newest released tag.
- The consolidation plan's seven provisional rulings are confirmed as written.

## Open decisions

- How library entries arrive from machines that are not Malik's: inbox repo or intake API (see "Library intake from machines that are not Malik's").
