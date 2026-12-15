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
