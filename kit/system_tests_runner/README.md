# Kit integration

Runs the whole kit as one system. It runs every module's own tests, the cross-module seam tests, the kit-wide hygiene scans and the copied-helper drift check, and then writes one results table.

**Technology:** Python 3.9+ (standard library only); Node `node --test` for the `*.test.js` files when Node is on PATH; `golden-run drift` for helper copies.

## Why

Answers *"does the kit still work together right now, and can I show the evidence?"*.

Each module was tested on its own. The failures that cost time show up between modules. One module guesses another's output format. A CI file calls a script that no module contributes. Two modules write the same path into a new project. A copied helper quietly forks. This folder catches all of these, and `run_all.py` reduces it to one exit code and one Markdown table.

## Usage

```sh
python kit/system_tests_runner/run_all.py                         # everything; writes kit/system_tests_runner/out/RESULTS.md
python kit/system_tests_runner/run_all.py --only redact --only segregation-check   # partial: out/RESULTS.md untouched
python kit/system_tests_runner/run_all.py --no-integration --no-drift   # module suites only
python -B -m unittest discover -s kit/system_tests_runner/tests -v      # just the seams and scans
python new-new/golden-run/golden_run.py drift --config kit/system_tests_runner/golden-drift.json
```

### Inputs

| Input | Meaning |
|---|---|
| `registry.json` | Discovery. Every registered module whose `module.json` is marked `"forge": true` is a kit module, wherever it lives, and its `tests` command is run with `python -B`. This folder is itself registered as `integration` (no forge marker). |
| `--only NAME` | Run only these modules (repeatable). Integration and drift still run unless you switch them off. A partial run never overwrites `out/RESULTS.md`. |
| `--no-node`, `--no-integration`, `--no-drift`, `--no-write` | Skip the Node test files, the seam tests or the drift check, or don't write `out/RESULTS.md`. |
| `--timeout SECS` | Timeout for each command (default 600). |
| `golden-drift.json` | Groups of files that must stay byte-identical (line endings normalized): the registry bootstrap copies (`_kitpath.py`, `_libpath.py`) and the service-skeleton `.dockerignore` files. |
| `tests/` | Seam tests and kit scans. Each skips cleanly when a sibling module it needs is missing. |

The tests in `tests/`:

| File | Proves |
|---|---|
| `test_manifests.py` | Every `module.json` is valid and has the required keys. `name` matches the folder, and `category` and the stack names are allowed. Every `from` path and entry-point script exists. Renderable contributes parse with project-forge's strict engine and use only declared vars. No two entries write the same path. Every script that a contributed CI file calls is contributed too. |
| `test_kit_scans.py` | Over every kit module and this one, enumerated from `registry.json`: Python 3.9 grammar, pipeline-lint, container-lint, first-party action pins, README house sections, and generic identifier rules (sector terms, non-reserved email domains, non-test AWS accounts). Secrets-scan findings may only be fixtures or docs. |
| `test_seam_profile_synth.py` | synth-data accepts data-profile's real output and never replays suppressed values. |
| `test_seam_column_classify.py` | column-classify output drives `redact columns`, `mask-clone plan`, `sanitize --classes` and `data-profile --sensitive`. |
| `test_seam_injection_eval.py` | injection-pack's export and run output is a valid llm-eval `cases.jsonl`. |
| `test_seam_llm_client.py` | The real llm-client in mock mode behind agent-loop, rag-lite, structured-output, llm-eval and workflow-runner. |
| `test_seam_redact_segregation.py` | A redact manifest evidences a prod-to-lower flow for segregation-check. |
| `test_seam_promote_evidence_sod.py` | The deploy-promote ledger is checked by deploy-evidence and by segregation-check's separation-of-duties check. |
| `test_seam_dag_lineage.py` | dag-spec lineage CSVs build a graph with the repo's lineage tool. |
| `test_seam_access_review_segregation.py` | An access-review entitlements CSV is checked by segregation-check. |
| `test_seam_service_smoke_contract.py` | A live service-skeleton on 127.0.0.1 passes smoke-probe and `contract-check validate --live`. |
| `test_seam_sql_pipeline.py` | Rendered load-patterns SQL is sql-lint clean, and a catalog-diff draft migration passes `sql-migrate verify`. |
| `test_missing_dependency_exit.py` | A CLI copied into a kit without a required module exits 2 with `required module missing`, not 1 with a traceback (dq-assert's lazy column-classify loader included). |

## Output

- **stdout:** one line per suite, then a summary table with columns module, category, pass, fail, skip and seconds, and a TOTAL row.
- **`kit/system_tests_runner/out/RESULTS.md`** (git-ignored; written by each full run, not committed): the same table, a timestamp and the Python version, and the tail of any failing output. Local absolute paths are replaced with `<kit>` and `<home>`.

Exit codes: **0** all green, **1** any failure, error, timeout or drift, **2** an unknown `--only` module.

## Notes

- Tests run with `python -B`, and `__pycache__` folders are removed at the end. Compiled files embed the local absolute path.
- Two seam tests read tools outside this folder, without changing them: `column-classify` (in `new stuff/`) and the lineage graph builder (in `Lineage/`). The secrets scan uses the repo's `Gates and Hooks/secrets-scan`. Each test skips if its tool is absent.
- The service seam binds an ephemeral port on 127.0.0.1 only. Nothing else uses the network. No vendor CLI is ever run.
- Accepted lint findings are kept narrow and stated in the tests. pipeline-lint allows only an image pinned to a `__PIN_DIGEST__` or `<digest>` placeholder. container-lint runs with `--allow-placeholder-digest`.
- To add a seam, write `tests/test_seam_<a>_<b>.py`. Skip with `skipUnless((KIT / "<module>").is_dir(), ...)`, and work in a temp directory.
