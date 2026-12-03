# devtools

Test and CI tooling to copy into a project. Standard library only (Python 3.9+); `testkit.serve_asgi` needs uvicorn, imported only when called.

| File | Use it for |
|---|---|
| `run_tests.py` | Running a unittest suite so that a run with no tests, or with test files discovery never loaded (a folder missing `__init__.py`), fails instead of passing. Appends each run and each failure to JSONL logs under `audit/tests/`, with paths relative to the project. `--fail-on-resource-warning` turns every leaked file or socket into a failure that names the test it leaked in. `python3 devtools/run_tests.py [START_DIR] [--audit-dir DIR] [--fail-on-resource-warning]`. It assumes nothing about where it lives. |
| `testkit.py` | Test helpers. `assert_matches(case, actual, expected)` is exact deep equality (key order, types, `True` is not `1`, NaN matches NaN) with the path of the first difference in the message. `patched_constants(module, ...)` swaps a module's path constants for one test. `no_resource_warnings(case)`. `serve_asgi(app)` runs an ASGI app on a loopback port for the length of a `with` block. |
| `fixtures.py` | Small, checkable fixtures. `subset_sqlite(src, dst, where_by_table)` copies a database's full schema and only the rows you select. `write_manifest` and `verify_manifest` record and check the sha256 and size of every fixture file. CLI: `python3 -m devtools.fixtures subset\|manifest\|verify`. |
| `check_map.py` | Keeping requirement-to-test maps honest: `python3 devtools/check_map.py tests/maps/*.md` fails when a map cites a test that does not exist or is defined twice. |
| `templates/` | CI workflows, PR template, CONTRIBUTING rules, and formats for test maps, seam tests and a missing-tests register. [`templates/README.md`](templates/README.md) says when to use each. |

## Tests

```bash
python3 -m unittest discover -s devtools/tests -t .
```

From the repo root. 73 tests, on Python 3.9.6 and 3.14.8; the real-uvicorn test is skipped when uvicorn is not installed.
