# Roadmap

What this toolkit does not cover yet. Roughly in priority order: the first four are where a client engagement is most likely to go wrong or cost too much.

## 1. Personal and sensitive data

Nothing detects or masks personal data before it reaches a model, a log or a report. `llmkit.untrusted` protects the model from the data; nothing protects the data from the model. On client data this is usually the first question in a security review.

Shape: detectors for emails, phone numbers, national IDs, card numbers (pattern plus checksum) and configurable column names; consistent pseudonyms (a keyed hash per value) so joins and counts still work after masking; a report of what was found and where. Optionally a `claude-hooks` guard that asks before a tool call sends unmasked data out.

## 2. Profiling and contracts for tabular data

Nothing looks at a CSV or table before it is used. `filtercheck` and `drift` assume the input is already trusted.

Shape: a profiler (inferred types, null rates, distinct counts, min/max, outliers, sample values) whose output fits in a prompt, and a data contract checker (required columns, types, uniqueness, foreign keys, allowed values, row-count bounds) that exits non-zero on a breach, so it can gate a pipeline the way `provenance ingest` does.

## 3. Database access

The report generators print "SELECT-only", but nothing enforces it. Parts of this now exist: `claude-hooks/kit` has SQL gates for Claude's tool calls (`sql_guardrail.py` also works as a library), and `lineage graph/catalog-harvest` and `evidence-fetchers/snapshot_catalog.js` dump schemas. What is left is the general driver layer.

Shape: a thin layer over DB-API drivers that allows read-only statements only, caps rows and time, and logs every query to `runlog`; plus a schema dump (tables, columns, types, keys, row counts) sized for a model's context. That covers both hand analysis and letting a model write SQL.

## 4. Provider batch APIs

Anthropic and OpenAI both run bulk jobs through their batch endpoints at roughly half the price. `batching.py` splits work into files for subagents; nothing submits, polls and collects a provider batch job.

Shape: `submit(requests) -> job id`, `poll`, `collect` with results matched back by custom id, failed items listed for a retry, costs recorded through `pricing`, and the prompt-cache accounting kept.

## 5. PDF, Word and Excel text

`llmkit.htmltext` covers HTML, and `xlkit` now reads Excel workbooks (cached values, formulas, defined names and VBA source, standard library only). Client documents are mostly PDFs, so PDF and Word are what is left.

Shape: text extraction with page positions kept, so `cite` can point at a page, and a way for `cite` to point at an `xlkit` cell; optional dependencies (`pypdf` or `pdfplumber`, `python-docx`).

## 6. One command to check the whole repo

Each part has its own test command; the README lists them. The PowerShell tests in `claude-hooks/` have only been run where PowerShell is installed. `devtools/templates` holds CI workflows that this repo does not use itself.

Shape: one entry point that runs every suite (llmkit, finkit, claude-hooks, devtools, plus a render check of both report generators and the lineage example), and a CI workflow for this repo built from the templates.

## 7. Packaging

Copying a folder works, but on a client machine `pip install -e .` is easier to get right.

Shape: a `pyproject.toml` with optional extras (`[embed]`, `[yaml]`, `[sheets]`, `[mcp]`) replacing `requirements.txt`.

## 8. An evaluation runner

The pieces exist (`provenance`, `drift`, `retrieval.summarise`, `pins`), but nothing runs prompt or model variants over a fixed test set and reports what got better or worse since the last run.

Shape: a test set file, a runner over variants that records outputs and costs through `runlog` and `manifest`, scorers supplied by the caller, and a comparison against the previous run's pinned results.

## Smaller

- A response cache shared across modules. Only `provenance` caches verdicts today; the same keyed-on-content cache would save repeat calls in any runner.
- `sttm-extract`, three known gaps in reading report SQL. T-SQL `select Total = sum(amt)` on a tab left at the default dialect is read as a comparison and gives a false source column; mark a bare `name = expression` as unknown. A table is missed, without a note, when a comma join has an alias equal to a schema name (`from hr.emp hr, hr.dept d`). `datediff` on a tab set to postgres can lose a column.
