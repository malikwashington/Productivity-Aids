# new-new: the stay-ready toolkit

A kit of small, self-contained modules that each solve one recurring delivery problem: CI that runs the same everywhere, keyless deploys, promotion by digest with evidence, data that is profiled, cleaned, masked and segregated, and LLM features that are tested and audited. Every module is standard-library Python 3.9+ (with vendor material in vendor subfolders), previews by default, fails closed, and runs offline. The kit exists to cut time-to-solution: when a new project or a new problem arrives, the tooling is already written, tested and composable, so the first day goes on the problem, not on scaffolding. Each problem solved once is added here so it is not a problem next time.

## How to start

```sh
# 1. Stand up a new project from a recipe (preview first, then --apply; --run-post proves it)
python project-forge/forge.py list
python project-forge/forge.py plan --recipe api-python --name <project-name>
python project-forge/forge.py new  --recipe api-python --name <project-name> --out ../<project-name> --apply --run-post

# 2. Prove the whole kit still works together (every module suite, integration seams, helper drift)
python _integration/run_all.py
```

- [`project-forge/`](project-forge/) composes modules into a new repository from a recipe, using each module's `module.json`.
- [`_integration/run_all.py`](_integration/README.md) runs every module's tests, the cross-module integration tests and the copied-helper drift check, then writes `_integration/out/RESULTS.md` (git-ignored; run it to get the current results).
- [`CONVENTIONS.md`](CONVENTIONS.md) is the binding contract every module follows: layout, exit codes, secrets handling, the `module.json` manifest and `contributes` rules.

## Modules

### Foundation

| Module | Purpose | Key vendors |
|---|---|---|
| [change-detect](change-detect/README.md) | Map changed files to affected modules (globs + transitive depends_on + global triggers) and emit a list or CI matrix | github-actions, azure-devops, gitlab, jenkins |
| [ci-entrypoint](ci-entrypoint/README.md) | One config-driven stage runner (ci.py) that is the pipeline locally and in every CI system | github-actions, azure-devops, gitlab, jenkins |
| [config-contract](config-contract/README.md) | Declare configuration once; layer, check (all errors, no values), document, diff and load it in any stack | vendor-neutral |
| [env-doctor](env-doctor/README.md) | Day-one machine readiness report (tools, proxy, CA trust, long paths, disk, clock) with the fix for each finding | vendor-neutral |
| [golden-run](golden-run/README.md) | Snapshot (golden-file) tests for any CLI, with normalizers, --bless, JUnit, and a drift check for copied helpers | vendor-neutral |
| [log-kit](log-kit/README.md) | One JSON-lines log schema with correlation-id propagation and redaction for Python, Node, .NET, Java, PowerShell and sh, plus logq to query it | vendor-neutral |
| [repo-bootstrap](repo-bootstrap/README.md) | Render governance files (CODEOWNERS, PR/issue templates, SECURITY, CONTRIBUTING, README, CHANGELOG, editorconfig, gitattributes, gitignore) and branch protection for GitHub, GitLab or Azure DevOps | github, azure-devops, gitlab |

### Security

| Module | Purpose | Key vendors |
|---|---|---|
| [access-review](access-review/README.md) | Periodic access review over one entitlements CSV: diff vs attested baseline, unused grants, owner packets, hash-bound attestation, break-glass coverage | aws, azure, gcp |
| [ci-oidc-federation](ci-oidc-federation/README.md) | Keyless CI-to-cloud federation: trust-policy lint, separation-of-duties check, Terraform and CI snippets | aws, azure, gcp |
| [credential-rotation](credential-rotation/README.md) | Flag overdue credentials and expiring certificates; two-slot zero-downtime rotation scripts per cloud | aws, azure, gcp |
| [egress-allowlist](egress-allowlist/README.md) | One reviewed egress allowlist: probe it from inside the network (evidence JSON) and render it as AWS/Azure/GCP firewall rules; mirror configs for package managers | aws, azure, gcp |
| [git-hooks](git-hooks/README.md) | Native git hooks via core.hooksPath (no framework): secrets, conflict markers, large/binary files, CRLF/BOM, whitespace, JSON, forbidden paths, conventional commits, branch names - on staged content | vendor-neutral |
| [pipeline-lint](pipeline-lint/README.md) | Stdlib security/hygiene lint for GitHub Actions, Azure Pipelines, GitLab CI and Jenkinsfiles (pins, permissions, injection, timeouts, environments) | github-actions, azure-devops, gitlab, jenkins |
| [policy-check](policy-check/README.md) | Policy-as-code over terraform show -json: data rules, custom escape hatch, expiring waivers, SARIF | aws, azure, gcp |
| [secret-adapter](secret-adapter/README.md) | Resolve secret://<tenant>/<env>/<name> through ordered backends; fail closed, namespace-bound, redacted, memory-only cache | aws, azure, gcp, vault |
| [supply-chain-check](supply-chain-check/README.md) | Pin check, CycloneDX SBOM + diff, license policy with expiring waivers, and an exact mirror/offline artifact list - all from lockfiles, stdlib only | vendor-neutral |

### Infrastructure as code

| Module | Purpose | Key vendors |
|---|---|---|
| [drift-watch](drift-watch/README.md) | Classify refresh-only drift into security / config / noise; exit 1 on security drift; never remediates | aws, azure, gcp |
| [naming-tagging](naming-tagging/README.md) | One naming convention and required-tag policy, rendered per vendor kind and checked against Terraform plans | aws, azure, gcp |
| [tf-bootstrap](tf-bootstrap/README.md) | Per-tenant/env backend.hcl, Terraform version and lock-hash checks, offline provider mirror, and account/subscription/project bootstrap Terraform | aws, azure, gcp |

### Build and deploy

| Module | Purpose | Key vendors |
|---|---|---|
| [artifact-attest](artifact-attest/README.md) | Byte-for-byte reproducible tar.gz/zip with SHA256SUMS, CycloneDX SBOM, provenance, verify, rebuild-check and optional ssh-keygen signing | github-actions, azure-devops, gitlab |
| [change-window](change-window/README.md) | Deployment gate for freeze periods and per-environment change windows (IANA timezones, tzdata fallback), with ticketed, logged emergency overrides | github-actions, azure-devops, gitlab |
| [container-kit](container-kit/README.md) | Hardened multi-stage Dockerfiles, compose, devcontainer, restricted k8s manifests, and stdlib linters that prove them (Dockerfile + k8s) plus OCI labels from git | docker, podman, kubernetes |
| [deploy-evidence](deploy-evidence/README.md) | Hash-chained deployment ledger with SoD checks, CAB ticket text and sealed change packets | aws, azure, gcp, github-actions, azure-devops, gitlab |
| [deploy-promote](deploy-promote/README.md) | Build once, promote the same artifact digest through ordered environments with gates, a lock, smoke-triggered rollback and an append-only ledger | github-actions, azure-devops, gitlab, jenkins |
| [release-version](release-version/README.md) | Next semantic version, grouped changelog, annotated tag, version-file bump and commit-message gate from conventional commits - stdlib only | github-actions, azure-devops, gitlab, jenkins |
| [smoke-probe](smoke-probe/README.md) | Config-driven post-deploy smoke gate: HTTP, TCP, command and /version-digest probes, uptime watch and a capped smoke-level load check | vendor-neutral |

### Application

| Module | Purpose | Key vendors |
|---|---|---|
| [contract-check](contract-check/README.md) | API contract testing without Pact/Schemathesis: validate responses, diff OpenAPI for breaking changes, snapshot shapes, mock from examples, verify consumer expectations | vendor-neutral |
| [feature-flags](feature-flags/README.md) | Local JSON feature flags with per-env overrides, stable percentage rollout, allowlists, and a CI lint for stale/undefined/unused flags | vendor-neutral |
| [service-skeleton](service-skeleton/README.md) | Smallest production-shaped HTTP service (healthz/readyz/version contract) in Python, Node, .NET, Java and PowerShell, no framework | vendor-neutral |

### Data platform

| Module | Purpose | Key vendors |
|---|---|---|
| [api-pull](api-pull/README.md) | Resumable, paginated JSON API ingestion to JSONL with a sha256 manifest and a redacted request log | vendor-neutral |
| [backfill-plan](backfill-plan/README.md) | Chunk a date or key range into a ledger, run a command per chunk resumably with bounded parallelism and retries, and plan partition retention | aws, databricks |
| [catalog-comments](catalog-comments/README.md) | Report catalog comment coverage and generate dialect-correct COMMENT DDL or dbt descriptions from a business dictionary | postgres, redshift, snowflake, databricks |
| [load-patterns](load-patterns/README.md) | Render idempotent full-refresh / incremental / merge / CDC / SCD2 load SQL per dialect from one JSON spec | postgres, redshift, snowflake, databricks, aws |
| [query-profile](query-profile/README.md) | Fingerprint query history and rank query shapes by time, bytes, count and estimated cost | redshift, snowflake, databricks, postgres, aws |
| [restore-drill](restore-drill/README.md) | Run backup restore drills into same-tenant scratch targets, time them against RPO/RTO, keep a sha256-chained evidence log | aws, azure, gcp |
| [sql-migrate](sql-migrate/README.md) | Versioned SQL migrations with Flyway-compatible names, a checksummed history table and an offline CI verify | postgres, redshift, snowflake, databricks, sqlserver |
| [synth-data](synth-data/README.md) | Seeded, deterministic, FK-consistent, optionally multi-tenant fake data as CSV, SQL INSERTs or a sqlite file | vendor-neutral |

### Data quality

| Module | Purpose | Key vendors |
|---|---|---|
| [catalog-diff](catalog-diff/README.md) | Diff two catalog-harvest folders: objects, columns, types, nullability, view/procedure bodies and privilege (segregation) drift | vendor-neutral |
| [data-profile](data-profile/README.md) | Column profile of a CSV or database table (nulls, distinct, ranges, shapes, quantiles, candidate keys and FKs) plus profile-to-profile drift | postgres, snowflake, databricks, redshift, sqlserver |
| [dq-assert](dq-assert/README.md) | Data quality checks declared in JSON, compiled to read-only failing-row SQL; compile offline, run via DB-API, export to dbt or Glue DQDL | postgres, snowflake, databricks, redshift, dbt, aws |
| [recon](recon/README.md) | Source vs target reconciliation inside the database: bucketed counts, sums and row hashes, drilled only where they differ; reference-compare diffs CSV | postgres, snowflake, databricks, redshift, oracle, sqlserver |
| [schema-contract](schema-contract/README.md) | Infer a file contract from a sample, verify new files against it with a breaking/additive policy, and check landing-zone completeness | aws, databricks |
| [sql-lint](sql-lint/README.md) | Stdlib SQL linter for silent-wrong-result bugs (NOT IN NULL, BETWEEN on timestamps, missing tenant predicate, TRUNCATE in a transaction ...) with vendor packs | redshift, snowflake, databricks, postgres |

### Data sanitation

| Module | Purpose | Key vendors |
|---|---|---|
| [redact](redact/README.md) | The one PII engine: scan files (labels and counts, never values), redact text (mask, HMAC token, reversible placeholder with a local TTL vault), per-column CSV actions, built-in precision/recall selftest, and a redaction manifest | vendor-neutral |
| [safe-extract](safe-extract/README.md) | Make a query result fit to share (allowlist, masking, small-cell suppression, row cap) or refuse and write nothing | vendor-neutral |
| [sanitize](sanitize/README.md) | Rule-driven CSV cleansing (whitespace, Unicode, mojibake, nulls, dates, numbers, booleans, keys) with quarantine, flags and a hashed audit; the same rules as Postgres/Snowflake/Databricks SQL | postgres, snowflake, databricks |

### Data segregation

| Module | Purpose | Key vendors |
|---|---|---|
| [access-policy-test](access-policy-test/README.md) | Run queries as each role and fail on any cross-tenant row, unmasked value, small group or ungranted read; JUnit plus a Markdown evidence pack | postgres, snowflake, sqlserver, databricks |
| [mask-clone](mask-clone/README.md) | Plan, run and verify a masked, tenant-subset copy of a dataset for a lower environment | postgres, snowflake, databricks, redshift |
| [segregation-check](segregation-check/README.md) | Prove tenant and environment isolation against a declared model; negative probes against canaries | aws, azure, gcp |
| [sql-scope-guard-tenant](sql-scope-guard-tenant/README.md) | Parse-tree guard that a read query names its columns, narrows its rows, and pins every tenant-governed table to one tenant (bind parameter or session function) | vendor-neutral |
| [tenant-isolation](tenant-isolation/README.md) | Generate row policies, column masks, per-tenant roles and break-glass for five engines, and audit tenant tables for missing columns or policies | postgres, snowflake, databricks, redshift, sqlserver |

### AI and LLM

| Module | Purpose | Key vendors |
|---|---|---|
| [agent-loop](agent-loop/README.md) | Tool-using agent loop you own end to end: schema-checked tool args, effect-based approval (irreversible always approved), hard budgets, loop detection, untrusted-output wrapping, audit of every step | anthropic, openai-compatible |
| [claude-project-bootstrap](claude-project-bootstrap/README.md) | One command for a governed Claude Code project: CLAUDE.md, deny-by-default settings wired to the hook kit, agents, skills; drift check | aws, gcp, gateway |
| [injection-pack](injection-pack/README.md) | Prompt-injection test pack with seeded canary tokens, an untrusted-input screen, and llm-eval compatible export | vendor-neutral |
| [llm-audit](llm-audit/README.md) | Append-only hash-chained JSONL log of every model call: verify detects gaps, edits and reordering; report, CSV export, CEF/syslog | siem |
| [llm-client](llm-client/README.md) | One provider-neutral LLM call: stdlib HTTP, jittered retries, local cost and budget, mock/record/replay modes, redact and audit hooks | anthropic, aws, azure, gcp, openai-compatible, ollama |
| [llm-eval](llm-eval/README.md) | Regression-gated LLM evaluation: deterministic scorers plus a verified-evidence judge, attributed baselines, a CI gate in replay mode on PRs and live on a schedule | github, azure-devops, gitlab, jenkins |
| [mcp-stdio](mcp-stdio/README.md) | SDK-free MCP server (stdio JSON-RPC) with JSON-declared, schema-validated, audited, read-only-by-default tools, plus a contract probe | vendor-neutral |
| [model-registry-drift](model-registry-drift/README.md) | File-based model registry with gated, attributed promotion and hash verification, plus a pure-Python feature drift check (PSI, KS, chi-square, null-rate, schema) | mlflow, aws, gcp, azure |
| [prompt-registry](prompt-registry/README.md) | Versioned prompt files with strict {{var}} rendering and a lock that pins each prompt to the sha that passed evaluation; verify fails CI on drift | vendor-neutral |
| [rag-lite](rag-lite/README.md) | One-file SQLite retrieval index (BM25/FTS5 + optional vectors, RRF hybrid) with stable chunk-hash citations, a citation-checked answer command and retrieval evals | aws, azure, gcp, ollama, openai-compatible, postgres, opensearch |
| [structured-output](structured-output/README.md) | Stdlib JSON Schema subset validator with JSON-pointer errors, robust JSON extraction from model text, and a call-validate-repair loop | anthropic, azure |

### Workflow and operations

| Module | Purpose | Key vendors |
|---|---|---|
| [adr-log](adr-log/README.md) | Architecture decision records: new, supersede (bidirectional links), list, index, lint, and six filled-in starter decisions | vendor-neutral |
| [dag-spec](dag-spec/README.md) | One JSON DAG spec: validate it, render Mermaid and lineage CSVs, export to Airflow, Step Functions, Glue workflows, Databricks Jobs or cron, and run it locally today | airflow, aws, databricks, cron |
| [handover-pack](handover-pack/README.md) | Generate the day-one / day-90 handover set (architecture with Mermaid, components, environments, RACI by role, runbooks, on-call, SLOs, risks, printable HTML) from one manifest, with drift verification | vendor-neutral |
| [notify](notify/README.md) | Template-rendered, allowlisted, rate-limited notifications that are drafts unless --send is passed | teams, slack, aws, azure |
| [webhook-intake](webhook-intake/README.md) | Verified webhook receiver (HMAC, timestamp window, dedup, size cap) feeding a SQLite lease/ack queue with dead letters and idempotent dispatch | github, aws, azure, gcp |
| [workflow-runner](workflow-runner/README.md) | JSON-defined resumable state machine: cmd/python/llm/branch/approval steps, SQLite state, idempotent side effects, attributed approvals, exporters to orchestrators | aws, azure, gcp, github, airflow |

## Segregation, sanitation and quality

These modules work as one chain. Each layer assumes the layer beneath it could fail, so the controls overlap on purpose.

**Data layer: what the data is, and whether it is fit to move.**
- `data-profile` measures a CSV or table. With `--sensitive` it suppresses values for classified columns, and `synth-data` can build fake data from the profile alone.
- `dq-assert`, `recon`, `schema-contract`, `catalog-diff` and `sql-lint` decide whether the data and the SQL can be trusted.
- `sanitize` cleans files using rules, with quarantine and a hashed audit.
- `redact` is the single PII engine. It scans, masks, tokenizes per column and writes a redaction manifest.
- `safe-extract` makes a query result fit to share, or refuses.

**Data layer: who may see which rows.**
- `tenant-isolation` generates the row policies, column masks and per-tenant roles for each engine.
- `access-policy-test` runs queries as each role and fails on any cross-tenant row or unmasked value.
- `mask-clone` makes a masked, tenant-subset copy for a lower environment, then verifies that no raw value survived.

**Query layer: what a single query may do.**
- `sql-scope-guard-tenant` is a parse-tree gate, usable as an agent hook or in CI. A read query must name its columns, narrow its rows, and pin every tenant-governed table to one tenant.
- `sql-lint` flags a missing tenant predicate.

**Infrastructure layer: where data and people can reach.**
- `segregation-check` proves tenant and environment isolation against a declared model, covering accounts, networks, IAM, replication and sharing, with negative probes. It also checks data movement and separation of duties.
- `access-review`, `ci-oidc-federation`, `egress-allowlist` and `deploy-evidence` supply the entitlement, trust and deployment evidence it reads.

**End to end.** A lower environment needs realistic data from production.
1. `column-classify` (outside this kit) labels the sensitive columns.
2. `data-profile --sensitive` shows the data's shape without its values.
3. `mask-clone plan` maps every classified column to a masking action. Unmapped classes fail the plan.
4. `mask-clone run` copies one tenant's subset, and `mask-clone verify` proves nothing raw survived. For files, `redact columns` and `sanitize --classes` do the same and write a redaction manifest.
5. `segregation-check` accepts the prod-to-lower flow only because that manifest evidences it. An unevidenced copy is a violation.
6. In the lower environment, `tenant-isolation` policies and `access-policy-test` keep tenants apart, and `sql-scope-guard-tenant` stops a query that is not pinned to one tenant.
7. The deploy that ships the change goes through `deploy-promote`, which records to `deploy-evidence`. `segregation-check` then confirms that the person who approved it is not the person who deployed it.

`_integration/tests/` holds a test for each seam in this story.

## What was NOT executed here

The kit was built and tested on one workstation with no network, no cloud credentials in use, and no installs. Everything below is shipped as reviewed source, but it was **not** run:
- **Terraform.** No `terraform init/plan/apply` was run (tf-bootstrap, ci-oidc-federation, naming-tagging, deploy-evidence, segregation-check guardrails). The Python checks that read `terraform show -json` (policy-check, drift-watch, naming-tagging) were tested against fixture JSON only.
- **Docker, Podman, Kubernetes.** No image was built or run, and no manifest was applied. Dockerfiles and k8s manifests were checked only by `container-kit`'s linters. Base images carry `__PIN_DIGEST__` placeholders, which you fill from your own registry.
- **.NET and Java.** The C# and Java sources (service-skeleton, log-kit, config-contract loaders) were not compiled.
- **Vendor CLIs and SDKs.** No `aws`, `az`, `gcloud`, `gh`, `kubectl`, `databricks` or `psql` call was made. Vendor paths were tested only through injected fake runners and recorded fixtures. Exported JSON fixtures stand in for real accounts.
- **CI platforms.** No workflow ran on GitHub Actions, Azure DevOps, GitLab or Jenkins. Pipeline files were checked with `pipeline-lint`, and the first-party action SHAs were checked against their upstream tags. Each one still needs a first run on the real platform.
- **Live LLM providers.** Every model call used llm-client mock or replay fixtures. No provider endpoint was called.
- **Databases.** SQL for Postgres, Snowflake, Databricks, Redshift and SQL Server was generated and linted. Only SQLite was executed.

Run `_integration/run_all.py` to see what was executed; it writes the results to `_integration/out/RESULTS.md` (git-ignored).
