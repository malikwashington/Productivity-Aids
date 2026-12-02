# Productivity Aids

A collection of reusable tools and utilities for technical documentation and analysis workflows.

## Tools

### Lineage Graph

An interactive visualization tool for mapping and exploring data lineage across systems. Shows end-to-end connections from sources through transformations to consumers, with evidence tracking and searchable navigation.

**Location:** `lineage graph/`  
**Technology:** Python 3.9+  
**Purpose:** Generate interactive HTML graphs showing data flow, dependencies, and column-level mappings

See [`lineage graph/README.md`](lineage%20graph/README.md) for detailed usage.

### Root Cause Analysis Report Generator

A themeable HTML report renderer for creating structured investigation reports. Separates content (JSON model) from presentation (theme), making reports consistent and rebrandable.

**Location:** `reports/root-cause/`  
**Technology:** Node.js  
**Purpose:** Generate self-contained HTML reports from JSON models with custom branding

See [`reports/root-cause/README.md`](reports/root-cause/README.md) for detailed usage.

### Finance report generator

The root-cause generator plus an inline SVG logo and a separate heading font in the theme, with a peer-benchmark sample (EBITDA margins of six restaurant companies, built from their SEC filings) to start a financial brief from.

**Location:** `reports/finance/`  
**Technology:** Node.js  

See [`reports/finance/README.md`](reports/finance/README.md).

### llmkit

Building blocks for LLMs in data pipelines, standard library unless noted: a prompt-injection data fence, a strict output validator, atomic writes with a write allowlist, model runners (Claude CLI with no tools, OpenAI-compatible HTTP) with prompt-cache and dollar-cost accounting, answers whose figures and quotes can only come from served evidence, a budget for an agent's tool calls, embeddings and a resumable vector index (numpy; the real embedders need an API key), retrieval helpers with a chance baseline, golden-output pin tables, a provenance gate for generated text, grader drift checks, filter regression and false-negative audits, near-duplicate folding, run journals and fingerprints, and Sheets request builders.

**Location:** `llmkit/`  
**Technology:** Python 3.9+  

See [`llmkit/README.md`](llmkit/README.md).

### Claude Code hooks

A PreToolUse guard (secrets, send actions, confined subagents, browser clicks, protected data) and a Stop hook that blocks ending a turn while a QA step is pending. Copy into a client project and tune the JSON configs.

**Location:** `claude-hooks/`  
**Technology:** Python 3.9+ (stdlib only)  

See [`claude-hooks/README.md`](claude-hooks/README.md).

### devtools

`run_tests.py`: a unittest runner that fails a run with no tests or with test files discovery never loaded (a folder missing `__init__.py`), and appends each run and each failure to JSONL logs under `audit/tests/`. Copy it into a project; it assumes nothing about where it lives.

**Location:** `devtools/`  
**Technology:** Python 3.9+ (stdlib only)  

## Getting Started

Each tool is self-contained with its own documentation. Navigate to the respective directory and follow the README instructions.

## Requirements

- **Python 3.9+** (for lineage graph, llmkit, claude-hooks, devtools)
- Optional: `pip install -r requirements.txt` for numpy (llmkit embeddings and vector index), PyYAML and gspread
- **Node.js** (for RCA report generator)

## License

These tools are maintained for personal and professional productivity workflows.
