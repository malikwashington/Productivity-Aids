# Productivity Aids

My own toolkit, which I carry from one AI-engineering engagement to the next: building blocks for putting language models into data pipelines, guards for Claude Code, finance-data helpers, test and CI tooling, read-only evidence fetchers, and generators for lineage graphs and reports.

Everything here is my own code and belongs to me. It contains no client code and no client data.

| Folder | What it is for | Needs |
|---|---|---|
| [`llmkit/`](llmkit/README.md) | Calling models and checking what comes back, on real data | Python 3.9+; numpy, PyYAML, gspread, mcp optional |
| [`finkit/`](finkit/README.md) | Reading financial statements: inline XBRL, units, metric definitions, statement labels, a company table | Python 3.9+ |
| [`xlkit/`](xlkit/README.md) | Reading Excel workbooks (cached values, formulas, defined names, VBA) and proving a Python port of a spreadsheet model matches them | Python 3.9+ |
| [`claude-hooks/`](claude-hooks/README.md) | Claude Code hooks that stop secrets leaking, unreviewed sends and unsafe clicks | Python 3.9+ |
| [`claude-hooks/kit/`](claude-hooks/README.md#the-kit) | A larger, Windows-first hook set: Bash, write and SQL guards, workflow phase gates, a secrets scanner | PowerShell 5+, bash, Node.js, Python 3; `sqlglot` for one gate |
| [`devtools/`](devtools/README.md) | A stricter test runner, test helpers, fixture tools, and CI, PR and contributing templates | Python 3.9+ |
| [`evidence-fetchers/`](evidence-fetchers/README.md) | Read-only pulls for an investigation: Jira tickets, Glue runs, object DDL, catalog snapshots, recomputed metrics | Python 3, Node.js 16+; `pg` from npm |
| [`lineage graph/`](lineage%20graph/README.md) | An interactive HTML graph of data lineage, from CSVs or from code, with feeders for AWS Glue, Postgres and Redshift catalogs, and mapping workbooks | Python 3.9+; the feeders need packages |
| [`reports/root-cause/`](reports/root-cause/README.md) | Root-cause investigation reports as one HTML file, from a JSON model and a theme | Node.js |
| [`reports/finance/`](reports/finance/README.md) | The same generator for financial briefs, with logo and heading-font support and a peer-benchmark sample | Node.js |
| [`reports/md2docx/`](reports/md2docx/README.md) | A Word copy of a Markdown document, for readers who get a ZIP or an email rather than the repo | Node.js; `docx` from npm |
| [`reports/reference-compare/`](reports/reference-compare/reference_compare.py) | Comparing a new report's output with the old one, cell by cell | Python 3; `openpyxl` for Excel |
| [`reports/report-profile/`](reports/report-profile/profile_reports.py) | A Markdown profile of each report's SQL: tables, joins, columns, findings | Python 3; `sqlglot` |
| [`reports/report-registry/`](reports/report-registry/server/server.py) | Listing, running and exporting Databricks reports, as a Claude Desktop extension or a CLI | Python 3.10+; its own `requirements.txt` |
| [`utilities/`](utilities/README.md) | Small scripts: tabular reading, Markdown checks and tables, Glue job scaffolding, GitHub issues from a CSV | Python 3, bash |

Each row stands alone. The link goes to a README or, for the three report scripts, to the file whose header explains its use. Copy the folder you need into a project, or put this repo on `PYTHONPATH`.

## llmkit

Most of it is standard library. In outline:

- **Prompts and outputs:** a prompt-injection fence for untrusted text, a strict output validator, citations checked by lookup, and answers whose figures and quotations can only come from evidence that was actually served.
- **Models:** runners for the Claude CLI, the Anthropic API and OpenAI-compatible endpoints, with prompt-cache and exact dollar-cost accounting. Also embeddings (they need an API key) and a resumable vector index.
- **Agents:** a call and character budget for an agent's tools, with soft stops; "model proposes, code decides" loop helpers; and a scripted stand-in for testing a tool loop without a model.
- **Checks on generated text and graders:** a provenance gate for generated text, grader drift checks, filter regression checks, near-duplicate folding, retrieval scoring against a chance baseline, and pinned golden outputs.
- **Data handling:** polite fetching with a content-addressed raw store, derived data rebuilt only when its input or version changes, HTML to text, structural diffs, exact decimal arithmetic, and entity resolution.
- **Runs:** atomic writes with a write allowlist, run journals and run fingerprints, and Google Sheets request builders.

## Tests

```bash
python3 -m unittest discover -s llmkit/tests -t .
python3 -m unittest discover -s finkit/tests -t .
python3 -m unittest discover -s xlkit/tests -t .
python3 -m unittest discover -s claude-hooks/tests
python3 -m unittest discover -s devtools/tests -t .
python3 -m unittest discover -s "lineage graph/tests"
python3 -m unittest discover -s evidence-fetchers/tests
python3 -m unittest discover -s utilities/tests
```

Run them from the repo root. Tests that need numpy, mcp, openpyxl, sqlglot, boto3 or PowerShell are skipped when it is missing. `python3 devtools/run_tests.py <suite>/tests --fail-on-resource-warning` runs a suite the strict way. 

Other test commands, each run from the folder named:

- `claude-hooks/`: 46 tests; 13 need PowerShell, and the guard-bash tests need bash 4.4+ and Node.js.
- `lineage graph/`: 149 tests; most need openpyxl and sqlglot, and one needs Node.js.
- `evidence-fetchers/`: `node fetch_object_ddl.js --selftest`, `node validate_metric.js --selftest`, `node snapshot_catalog.js --selftest` and `python3 fetch_glue_job_runs.py --selftest`.
- `reports/root-cause/` and `reports/finance/`: `npm test`.
- `reports/md2docx/`: `npm test`, 13 tests.
- `reports/reference-compare/`, `reports/report-profile/` and `reports/report-registry/`: `python3 -m unittest discover -s tests -t tests`. These need openpyxl and sqlglot.

To repeat the CI jobs that run the Node suites and the evidence self-tests, from the repo root (they need network access for `npm install` and `npm ci`, and `evidence` needs `python` with boto3 on the PATH):

```bash
python3 -B guardrails/registry/ci_matrix.py --run node-reports
python3 -B guardrails/registry/ci_matrix.py --run evidence
```

The CI workflow, `.github/workflows/ci.yml`, is generated by `guardrails/registry/ci_matrix.py --write` from three data files: [`ci-profiles.json`](guardrails/registry/ci-profiles.json) names the jobs, [`allowed-skips.txt`](guardrails/registry/allowed-skips.txt) lists the skips each job accepts, and [`known-resource-leaks.txt`](guardrails/registry/known-resource-leaks.txt) lists suites excused from failing on a resource warning (none now). `python3 -B check_all.py --profile <name>` runs one profile's job locally.

## Optional dependencies

`pip install -r requirements.txt` installs everything optional for `llmkit` and `devtools`. Each package is imported only by the module that needs it, and `requirements.txt` says which. The other folders name their packages in their READMEs or script headers.

## What is missing

[`ROADMAP.md`](ROADMAP.md) lists what the toolkit does not cover yet, in priority order:
1. masking personal data
2. profiling tables and checking data contracts
3. read-only database access
4. provider batch APIs
5. PDF and Word text (Excel is in xlkit)
6. one command to check the whole repo
7. packaging
8. an evaluation runner

## Open questions

These are decisions I have not made yet. Each item gives what happens now and the recommended answer.

1. **Limits that make a check unable to fail.** Checks accept a limit of 0 even where it means the check can never fail, such as "at least 0% coverage". "At most 0 failures" is strict and is fine. Recommended: refuse such a limit with exit 2, and add an optional policy setting that allows it.
2. **Empty input that passes.** prompt-registry with no prompts, flags-lint with `{"flags":{}}`, an empty knowledge or handover pack, and an empty SQL file given to sql-lint all exit 0. The kit's rule is that empty input is never a pass. Recommended: exit 2 ("nothing to check"), with `--allow-empty` for cases where empty is expected.
3. **secrets-scan flags the CONVENTIONS placeholder.** CONVENTIONS says to use `123456789012` as the example account ID, and secrets-scan reports it as a finding. Recommended: the scanner allows exactly the placeholders that CONVENTIONS lists, and nothing that only looks like them.
4. **Schema fields that accept empty values.** An empty value counts as missing unless the schema explicitly accepts empty, and `minLength: 0` counts as accepting it. These fields do: grounded `not_found`, grounded `sections` (`minItems: 0`), provenance claims, and llm-eval `evidence` (`minLength: 0`). Recommended: keep `not_found` and `sections`, because "found nothing" is a real answer. Require at least one claim in provenance and at least one character in `evidence`, because empty proof is not proof.
5. **A general pattern-library entry for flaky tests.** The order-dependent test found in the folds run is already recorded as `test-mutates-process-global`. Recommended: no new entry.
6. **The privacy rule for everything that sends data out.** llm-client refuses to send data without a privacy policy or an explicit opt-out. The llmkit network embedder, the rag-lite embedding adapters and the claude CLI runner send data without that check. Recommended: apply the same rule to all three, as a separate small plan.
7. **Known defects left parked after the folds merge.**
   - dq-assert `--classified` finds a column only under the check's own table, so a column classified under another table prints its sample raw. This is a one-line fix near `dq_assert.py:381`.
   - mask-clone leaves an empty SQLite file when it refuses to run.
   - agent-loop keeps a half-loaded module in `sys.modules` after a failed load.
   - prompt-registry gives a misleading error message (`prompt_registry.py:339`).
   - SQLite recon: the README documents the type-affinity limit; the code does not handle it.
   - Matching a column classified under a different object (X2).

   Recommended: fix the first four on one branch, and keep the last two parked.
8. **Two defects the first CI runs showed on Windows are open.** The workflow (`.github/workflows/ci.yml`) is green on branch `ci/verification` (runs 52718877128 and 52720088436: Python 3.9 and 3.14 on ubuntu-24.04, optional packages, Windows, the Node and evidence jobs). Left open, each pinned by a test: `claude-hooks/kit/guards/guard-bash.sh` cannot enforce its CPU limit under Git bash, so a huge brace range hangs the guard (the test is skipped on Windows); `new-new/ci-entrypoint/ci.py --reports-dir "  "` raises on Windows instead of exiting 2 (an expected failure there). The 3.9 job runs on ubuntu-24.04 because newer images offer no Python 3.9. Recommended: fix both in the known-defects pass.
9. **new-v3 capabilities with known defects and no fix.** The 2026-12-25 review found defects in 20 capabilities that are still in `new-v3/capabilities/`, and no commit has fixed them. The pattern library tracks them as 21 open rows. The capabilities are address_guard, attested_verdict, blast_radius, decide_number, decision_merge, deploy_certify, enumeration_anchor, freshness_window, gap_register, hook_liveness, issue_catalogue, loosening_audit, parameter_registry, pointer_publish, public_projection, readiness, redact_or_fail, stale_comment, submission_ledger and supersession_sweep. Examples of the defects: a future timestamp counts as fresh, embedded IPv4 forms get past the private-address check, and supersede links can form a cycle. The question is whether to fix them while finishing the capability consolidation, or one by one as each capability is used.

## The stay-ready kit

The kit is 67 small modules that `project-forge` can compose, plus `project-forge` itself and the `integration` module. 24 of the 67 need other registered modules (`depends_on` in `registry.json`); the other 43 declare none. Each of the 67 solves one recurring delivery problem: CI that runs the same everywhere, keyless deploys, promotion by digest with evidence, data that is profiled, cleaned, masked and segregated, and LLM features that are tested and audited. The kit's conventions ask that a module's root code use only the Python 3.9+ standard library (vendor material sits in vendor subfolders), preview by default, fail closed, and test offline. The point is time to a solution: when a new project or problem arrives, the tooling is already written, tested and composable, so the first day goes on the problem. A problem solved once is added to the kit so it is not a problem next time.

This section names modules by their registry name. To find a module's folder, look up `modules.<name>.path` in `registry.json`.

### How to start

- `project-forge` stands up a new project from a recipe, using each module's `module.json`. Run its `forge.py` script: `forge.py list` shows the modules, `forge.py plan --recipe api-python --name <project-name>` previews the files, and `forge.py new --recipe api-python --name <project-name> --out <new-project-folder> --apply --run-post` writes them and runs the post steps: git init, the recipe's own post steps, a secrets scan, and the generated project's checks (for `api-python`, its `ci.py`).
- `python3 -B check_all.py --only integration` checks that the kit still works as one system. It runs the `integration` module's `run_all.py`, which runs the tests of the 67 modules and `project-forge`, the cross-module seam tests, the kit-wide scans and the copied-helper drift check. Run `run_all.py` directly, with no arguments, to also write the results table to `out/RESULTS.md` in the `integration` module's folder (git-ignored).
- The kit's `CONVENTIONS.md` is the contract the kit modules are written to, and the integration tests check parts of it: layout, exit codes, secrets handling, the `module.json` manifest and its `contributes` rules.

### Kit modules

The purposes below are the `purpose` lines of each module's `module.json`, and the vendors are its `vendors` list (`vendor-neutral` where the list is empty).

#### Foundation

| Module | Purpose | Key vendors |
|---|---|---|
| `change-detect` | Map changed files to affected modules (globs + transitive depends_on + global triggers) and emit a list or CI matrix | github-actions, azure-devops, gitlab, jenkins |
| `ci-entrypoint` | One config-driven stage runner (ci.py) that is the pipeline locally and in every CI system | github-actions, azure-devops, gitlab, jenkins |
| `config-contract` | Declare configuration once; layer, check (all errors, no values), document, diff and load it in any stack | vendor-neutral |
| `env-doctor` | Day-one machine readiness report (tools, proxy, CA trust, long paths, disk, clock) with the fix for each finding | vendor-neutral |
| `golden-run` | Snapshot (golden-file) tests for any CLI, with normalizers, --bless, JUnit, and a drift check for copied helpers | vendor-neutral |
| `log-kit` | One JSON-lines log schema with correlation-id propagation and redaction for Python, Node, .NET, Java, PowerShell and sh, plus logq to query it | vendor-neutral |
| `repo-bootstrap` | Render governance files (CODEOWNERS, PR/issue templates, SECURITY, CONTRIBUTING, README, CHANGELOG, editorconfig, gitattributes, gitignore) and branch protection for GitHub, GitLab or Azure DevOps | github, azure-devops, gitlab |

#### Security

| Module | Purpose | Key vendors |
|---|---|---|
| `access-review` | Periodic access review over one entitlements CSV: diff vs attested baseline, unused grants, owner packets, hash-bound attestation, break-glass coverage | aws, azure, gcp |
| `ci-oidc-federation` | Keyless CI-to-cloud federation: trust-policy lint, separation-of-duties check, Terraform and CI snippets | aws, azure, gcp |
| `credential-rotation` | Flag overdue credentials and expiring certificates; two-slot zero-downtime rotation scripts per cloud | aws, azure, gcp |
| `egress-allowlist` | One reviewed egress allowlist: probe it from inside the network (evidence JSON) and render it as AWS/Azure/GCP firewall rules; mirror configs for package managers | aws, azure, gcp |
| `git-hooks` | Native git hooks via core.hooksPath (no framework): secrets, conflict markers, large/binary files, CRLF/BOM, whitespace, JSON, forbidden paths, conventional commits, branch names - on staged content | vendor-neutral |
| `pipeline-lint` | Stdlib security/hygiene lint for GitHub Actions, Azure Pipelines, GitLab CI and Jenkinsfiles (pins, permissions, injection, timeouts, environments) | github-actions, azure-devops, gitlab, jenkins |
| `policy-check` | Policy-as-code over terraform show -json: data rules, custom escape hatch, expiring waivers, SARIF | aws, azure, gcp |
| `secret-adapter` | Resolve secret://<tenant>/<env>/<name> through ordered backends; fail closed, namespace-bound, redacted, memory-only cache | aws, azure, gcp, vault |
| `supply-chain-check` | Pin check, CycloneDX SBOM + diff, license policy with expiring waivers, and an exact mirror/offline artifact list - all from lockfiles, stdlib only | vendor-neutral |

#### Infrastructure as code

| Module | Purpose | Key vendors |
|---|---|---|
| `drift-watch` | Classify refresh-only drift into security / config / noise; exit 1 on security drift; never remediates | aws, azure, gcp |
| `naming-tagging` | One naming convention and required-tag policy, rendered per vendor kind and checked against Terraform plans | aws, azure, gcp |
| `tf-bootstrap` | Per-tenant/env backend.hcl, Terraform version and lock-hash checks, offline provider mirror, and account/subscription/project bootstrap Terraform | aws, azure, gcp |

#### Build and deploy

| Module | Purpose | Key vendors |
|---|---|---|
| `artifact-attest` | Byte-for-byte reproducible tar.gz/zip with SHA256SUMS, CycloneDX SBOM, provenance, verify, rebuild-check and optional ssh-keygen signing | github-actions, azure-devops, gitlab |
| `change-window` | Deployment gate for freeze periods and per-environment change windows (IANA timezones, tzdata fallback), with ticketed, logged emergency overrides | github-actions, azure-devops, gitlab |
| `container-kit` | Hardened multi-stage Dockerfiles, compose, devcontainer, restricted k8s manifests, and stdlib linters that prove them (Dockerfile + k8s) plus OCI labels from git | docker, podman, kubernetes |
| `deploy-evidence` | Hash-chained deployment ledger with SoD checks, CAB ticket text and sealed change packets | aws, azure, gcp, github-actions, azure-devops, gitlab |
| `deploy-promote` | Build once, promote the same artifact digest through ordered environments with gates, a lock, smoke-triggered rollback and an append-only ledger | github-actions, azure-devops, gitlab, jenkins |
| `release-version` | Next semantic version, grouped changelog, annotated tag, version-file bump and commit-message gate from conventional commits - stdlib only | github-actions, azure-devops, gitlab, jenkins |
| `smoke-probe` | Config-driven post-deploy smoke gate: HTTP, TCP, command and /version-digest probes, uptime watch and a capped smoke-level load check | vendor-neutral |

#### Application

| Module | Purpose | Key vendors |
|---|---|---|
| `contract-check` | API contract testing without Pact/Schemathesis: validate responses, diff OpenAPI for breaking changes, snapshot shapes, mock from examples, verify consumer expectations | vendor-neutral |
| `feature-flags` | Local JSON feature flags with per-env overrides, stable percentage rollout, allowlists, and a CI lint for stale/undefined/unused flags | vendor-neutral |
| `service-skeleton` | Smallest production-shaped HTTP service (healthz/readyz/version contract) in Python, Node, .NET, Java and PowerShell, no framework | vendor-neutral |

#### Data platform

| Module | Purpose | Key vendors |
|---|---|---|
| `api-pull` | Resumable, paginated JSON API ingestion to JSONL with a sha256 manifest and a redacted request log | vendor-neutral |
| `backfill-plan` | Chunk a date or key range into a ledger, run a command per chunk resumably with bounded parallelism and retries, and plan partition retention | aws, databricks |
| `catalog-comments` | Report catalog comment coverage and generate dialect-correct COMMENT DDL or dbt descriptions from a business dictionary | postgres, redshift, snowflake, databricks |
| `load-patterns` | Render idempotent full-refresh / incremental / merge / CDC / SCD2 load SQL per dialect from one JSON spec | postgres, redshift, snowflake, databricks, aws |
| `query-profile` | Fingerprint query history and rank query shapes by time, bytes, count and estimated cost | redshift, snowflake, databricks, postgres, aws |
| `restore-drill` | Run backup restore drills into same-tenant scratch targets, time them against RPO/RTO, keep a sha256-chained evidence log | aws, azure, gcp |
| `sql-migrate` | Versioned SQL migrations with Flyway-compatible names, a checksummed history table and an offline CI verify | postgres, redshift, snowflake, databricks, sqlserver |
| `synth-data` | Seeded, deterministic, FK-consistent, optionally multi-tenant fake data as CSV, SQL INSERTs or a sqlite file | vendor-neutral |

#### Data quality

| Module | Purpose | Key vendors |
|---|---|---|
| `catalog-diff` | Diff two catalog-harvest folders: objects, columns, types, nullability, view/procedure bodies and privilege (segregation) drift | vendor-neutral |
| `data-profile` | Column profile of a CSV or database table (nulls, distinct, ranges, shapes, quantiles, candidate keys and FKs) plus profile-to-profile drift | postgres, snowflake, databricks, redshift, sqlserver |
| `dq-assert` | Data quality checks declared in JSON, compiled to read-only failing-row SQL; compile offline, run via DB-API, export to dbt or Glue DQDL | postgres, snowflake, databricks, redshift, dbt, aws |
| `recon` | Source vs target reconciliation inside the database: bucketed counts, sums and row hashes, drilled only where they differ; reference-compare diffs CSV | postgres, snowflake, databricks, redshift, oracle, sqlserver |
| `schema-contract` | Infer a file contract from a sample, verify new files against it with a breaking/additive policy, and check landing-zone completeness | aws, databricks |
| `sql-lint` | Stdlib SQL linter for silent-wrong-result bugs (NOT IN NULL, BETWEEN on timestamps, missing tenant predicate, TRUNCATE in a transaction ...) with vendor packs | redshift, snowflake, databricks, postgres |

#### Data sanitation

| Module | Purpose | Key vendors |
|---|---|---|
| `redact` | The one PII engine: scan files (labels and counts, never values), redact text (mask, HMAC token, reversible placeholder with a local TTL vault), per-column CSV actions for a destination from the client policy, built-in precision/recall selftest, and a redaction manifest | vendor-neutral |
| `safe-extract` | Make a query result fit to share (allowlist, masking, small-cell suppression, row cap) or refuse and write nothing | vendor-neutral |
| `sanitize` | Rule-driven CSV cleansing (whitespace, Unicode, mojibake, nulls, dates, numbers, booleans, keys) with quarantine, flags and a hashed audit; the same rules as Postgres/Snowflake/Databricks SQL | postgres, snowflake, databricks |

#### Data segregation

| Module | Purpose | Key vendors |
|---|---|---|
| `access-policy-test` | Run queries as each role and fail on any cross-tenant row, unmasked value, small group or ungranted read; JUnit plus a Markdown evidence pack | postgres, snowflake, sqlserver, databricks |
| `mask-clone` | Plan, run and verify a masked, tenant-subset copy of a dataset for a lower environment | postgres, snowflake, databricks, redshift |
| `segregation-check` | Prove tenant and environment isolation against a declared model; negative probes against canaries | aws, azure, gcp |
| `tenant-isolation` | Generate row policies, column masks, per-tenant roles and break-glass for five engines, and audit tenant tables for missing columns or policies | postgres, snowflake, databricks, redshift, sqlserver |

#### AI and LLM

| Module | Purpose | Key vendors |
|---|---|---|
| `agent-loop` | Tool-using agent loop you own end to end: schema-checked tool args, effect-based approval (irreversible always approved), hard budgets, loop detection, untrusted-output wrapping, audit of every step | anthropic, openai-compatible |
| `claude-project-bootstrap` | One command for a governed Claude Code project: CLAUDE.md, deny-by-default settings wired to the hook kit, agents, skills; drift check | aws, gcp, gateway |
| `injection-pack` | Prompt-injection test pack with seeded canary tokens, an untrusted-input screen, and llm-eval compatible export | vendor-neutral |
| `llm-audit` | Append-only hash-chained JSONL log of every model call: verify detects gaps, edits and reordering; report, CSV export, CEF/syslog | siem |
| `llm-client` | One provider-neutral LLM call, the wire only: stdlib HTTP, jittered retries, mock/record/replay modes, a privacy pre-send step (redact for destination llm, or an approved opt-out) and audit hook, and runner(model) for prompt-to-text callers. Cost, the budget ledger and prompt-cache outcomes come from the pricing, spend and promptcache libs | anthropic, aws, azure, gcp, openai-compatible, ollama |
| `llm-eval` | Regression-gated LLM evaluation: deterministic scorers plus a verified-evidence judge, attributed baselines, a CI gate in replay mode on PRs and live on a schedule | github, azure-devops, gitlab, jenkins |
| `mcp-stdio` | SDK-free MCP server (stdio JSON-RPC) with JSON-declared, schema-validated, audited, read-only-by-default tools, plus a contract probe | vendor-neutral |
| `model-registry-drift` | File-based model registry with gated, attributed promotion and hash verification, plus a pure-Python feature drift check (PSI, KS, chi-square, null-rate, schema) | mlflow, aws, gcp, azure |
| `prompt-registry` | Versioned prompt files with strict {{var}} rendering and a lock that pins each prompt to the sha that passed evaluation; verify fails CI on drift | vendor-neutral |
| `rag-lite` | Single-database-file SQLite retrieval index (BM25/FTS5 + optional vectors, RRF hybrid) with stable chunk-hash citations, a citation-checked answer command and retrieval evals | aws, azure, gcp, ollama, openai-compatible, postgres, opensearch |
| `structured-output` | Stdlib JSON Schema subset validator with JSON-pointer errors, robust JSON extraction from model text, and a call-validate-repair loop | anthropic, azure |

#### Workflow and operations

| Module | Purpose | Key vendors |
|---|---|---|
| `adr-log` | Architecture decision records: new, supersede (bidirectional links), list, index, lint, and six filled-in starter decisions | vendor-neutral |
| `dag-spec` | One JSON DAG spec: validate it, render Mermaid and lineage CSVs, export to Airflow, Step Functions, Glue workflows, Databricks Jobs or cron, and run it locally today | airflow, aws, databricks, cron |
| `handover-pack` | Generate the day-one / day-90 handover set (architecture with Mermaid, components, environments, RACI by role, runbooks, on-call, SLOs, risks, printable HTML) from one manifest, with drift verification | vendor-neutral |
| `notify` | Template-rendered, allowlisted, rate-limited notifications that are drafts unless --send is passed | teams, slack, aws, azure |
| `webhook-intake` | Verified webhook receiver (HMAC, timestamp window, dedup, size cap) feeding a SQLite lease/ack queue with dead letters and idempotent dispatch | github, aws, azure, gcp |
| `workflow-runner` | JSON-defined resumable state machine: cmd/python/llm/branch/approval steps, SQLite state, idempotent side effects, attributed approvals, exporters to orchestrators | aws, azure, gcp, github, airflow |

### Segregation, sanitation and quality

This part is a summary: each module's own README gives its exact rules and exceptions (for `sql_scope_guard.py`, the claude-hooks README and the script's header), and `registry.json` gives its folder. These modules work as one chain. Each layer assumes the layer beneath it could fail, so the controls overlap on purpose.

**Data layer: what the data is, and whether it is fit to move.**
- `data-profile` measures a CSV or table. With `--sensitive` it suppresses the values of classified columns, except a column whose action under the policy is `keep`, and `synth-data` can build fake data from the profile alone.
- `dq-assert`, `recon`, `schema-contract`, `catalog-diff` and `sql-lint` decide whether the data and the SQL can be trusted.
- `sanitize` cleans files using rules, with quarantine and a hashed audit.
- `redact` is the kit's PII engine. It scans and masks text, and its `columns` command applies per-column actions to a CSV and writes a redaction manifest.
- `safe-extract` makes a query result fit to share, or refuses.

**Data layer: who may see which rows.**
- `tenant-isolation` generates the row policies, column masks and per-tenant roles for five engines.
- `access-policy-test` runs queries as each role and fails when one returns a cross-tenant row or an unmasked value.
- `mask-clone` makes a masked copy for a lower environment, optionally limited to approved tenants, then checks a sample of masked values against the source.

**Query layer: what a single query may do.**
- `sql_scope_guard.py`, in the `sql-and-write-gates` module of the claude-hooks kit, is a parse-tree gate, usable as an agent hook or in CI. By default, a read query must name its columns, a query that returns rows must narrow them, and every read of a table configured as tenant-governed must filter on its tenant column.
- `sql-lint` flags a missing tenant predicate on the tables configured as governed.

**Infrastructure layer: where data and people can reach.**
- `segregation-check` checks tenant and environment isolation against a declared model, covering accounts, networks, IAM, replication and sharing, with negative probes. It also checks data movement and separation of duties.
- `access-review` (the entitlements CSV) and `deploy-evidence` (the deployment ledger) supply evidence it reads.

**End to end.** A lower environment needs realistic data from production.
1. `column-classify`, a registered module outside the kit, labels the sensitive columns.
2. `data-profile --sensitive` shows the data's shape without the values of classified columns (unless the policy keeps a column's values).
3. `mask-clone plan` gives each classified column its action: the column's own approved override if it has one, otherwise its classes' rule. A class with no rule fails the plan unless an override covers the column.
4. `mask-clone run` copies the data, with `--tenant-filter` to keep only approved tenants, and `mask-clone verify` checks that no sampled masked value equals its source (columns the plan keeps are not checked). For a single CSV, `redact columns` applies the per-column actions and writes a redaction manifest; it does not select tenants, so give it a file that holds only the tenants you mean to copy. `sanitize --classes` cleans the file and keeps the values of classified columns out of its quarantine and flags files (unless the policy keeps them), but does not mask them.
5. `segregation-check` accepts the prod-to-lower flow when it declares redaction. When the flow names that manifest, or the model sets `require_redaction_manifest`, the manifest must verify. A copy that declares no redaction is a violation.
6. In the lower environment, `tenant-isolation` policies keep tenants apart and `access-policy-test` tests that they do. `sql_scope_guard.py` refuses a read of a governed table that does not filter on its tenant column.
7. The deploy that ships the change goes through `deploy-promote`, which records to `deploy-evidence`. `segregation-check` then checks that the person who approved it is not the person who deployed it.

The `integration` module has a seam test for steps 1 to 5 and step 7. Step 6 has none.

### What the kit has not run against real vendors

The kit was built and tested on one workstation with no network and no cloud credentials in use. The repo's CI workflow now also runs the kit's tests on GitHub Actions. Everything below is shipped as reviewed source, but none of it was run, on the workstation or in CI:
- **Terraform.** No `terraform init/plan/apply` was run (tf-bootstrap, ci-oidc-federation, naming-tagging, deploy-evidence, segregation-check guardrails). The Python checks that read `terraform show -json` (policy-check, drift-watch, naming-tagging) were tested against fixture JSON only.
- **Docker, Podman, Kubernetes.** No image was built or run, and no manifest was applied. Dockerfiles and k8s manifests were checked only by `container-kit`'s linters. The shipped Dockerfiles and templates carry `__PIN_DIGEST__` placeholders for base-image digests, which you fill from your own registry.
- **.NET and Java.** The C# and Java sources (service-skeleton, log-kit, config-contract loaders) were not compiled.
- **Vendor CLIs and SDKs.** No `aws`, `az`, `gcloud`, `gh`, `kubectl`, `databricks` or `psql` call was made. Vendor paths were tested only through injected fake runners and recorded fixtures. Exported JSON fixtures stand in for real accounts.
- **CI platforms.** The pipeline files the kit ships or generates, for GitHub Actions, Azure DevOps, GitLab and Jenkins, have not run on any of those platforms. They were checked with `pipeline-lint`, and `project-forge`'s post steps run a generated project's `ci.py` locally. An integration test checks that every `actions/checkout` pin in the kit is the same SHA with its tag comment. Each pipeline file still needs a first run on the real platform.
- **Live LLM providers.** In the tests every model and embedding call is answered by a fake: llm-client's mock or replay modes, an injected fake transport or model object, or a fake server on 127.0.0.1. No provider endpoint was called.
- **Databases.** SQL for Postgres, Snowflake, Databricks, Redshift and SQL Server was generated and linted. Only SQLite was executed.
