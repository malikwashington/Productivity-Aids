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
