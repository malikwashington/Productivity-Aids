# Productivity Aids

My own toolkit, which I carry from one AI-engineering engagement to the next: building blocks for putting language models into data pipelines, guards for Claude Code, finance-data helpers, test and CI tooling, and HTML generators for lineage graphs and reports.

Everything here is my own code and belongs to me. It contains no client code and no client data.

| Folder | What it is for | Needs |
|---|---|---|
| [`llmkit/`](llmkit/README.md) | Calling models and checking what comes back, on real data | Python 3.9+; numpy, PyYAML, gspread, mcp optional |
| [`finkit/`](finkit/README.md) | Reading financial statements: inline XBRL, units, metric definitions, statement labels, a company table | Python 3.9+ |
| [`xlkit/`](xlkit/README.md) | Reading Excel workbooks (cached values, formulas, defined names, VBA) and proving a Python port of a spreadsheet model matches them | Python 3.9+ |
| [`claude-hooks/`](claude-hooks/README.md) | Claude Code hooks that stop secrets leaking, unreviewed sends and unsafe clicks | Python 3.9+ |
| [`devtools/`](devtools/README.md) | A stricter test runner, test helpers, fixture tools, and CI, PR and contributing templates | Python 3.9+ |
| [`lineage graph/`](lineage%20graph/README.md) | An interactive HTML graph of data lineage, from CSVs or from code | Python 3.9+ |
| [`reports/root-cause/`](reports/root-cause/README.md) | Root-cause investigation reports as one HTML file, from a JSON model and a theme | Node.js |
| [`reports/finance/`](reports/finance/README.md) | The same generator for financial briefs, with logo and heading-font support and a peer-benchmark sample | Node.js |
| [`reports/md2docx/`](reports/md2docx/README.md) | A Word copy of a Markdown document, for readers who get a ZIP or an email rather than the repo | Node.js; `docx` from npm |

Each folder stands alone and has its own README. Copy the folder you need into a project, or put this repo on `PYTHONPATH`.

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
```

Run them from the repo root. All five pass on Python 3.9.6 and 3.14.8 (873 tests; those needing numpy or mcp are skipped when it is missing). `python3 devtools/run_tests.py <suite>/tests --fail-on-resource-warning` runs a suite the strict way. `reports/md2docx/` has its own Node tests (`npm test` in that folder, 13 tests). `lineage graph/` and the HTML report generators have no automated tests yet; see the roadmap.

## Optional dependencies

`pip install -r requirements.txt` installs everything optional. Each package is imported only by the module that needs it, and `requirements.txt` says which.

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
