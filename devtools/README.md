# devtools

Test and CI tooling to copy into a project. Standard library only (Python 3.9+); `testkit.serve_asgi` needs uvicorn, imported only when called.

| File | Use it for |
|---|---|
| `run_tests.py` | Running a unittest suite so that a run with no tests, or with test files discovery never loaded (a folder missing `__init__.py`), fails instead of passing. Appends each run and each failure to JSONL logs under `audit/tests/`, with paths relative to the project. `--fail-on-resource-warning` turns every leaked file or socket into a failure that names the test it leaked in. `python3 devtools/run_tests.py [START_DIR] [--audit-dir DIR] [--fail-on-resource-warning]`. It assumes nothing about where it lives. |
| `testkit.py` | Test helpers. `assert_matches(case, actual, expected)` is exact deep equality (key order, types, `True` is not `1`, NaN matches NaN) with the path of the first difference in the message. `patched_constants(module, ...)` swaps a module's path constants for one test. `no_resource_warnings(case)`. `serve_asgi(app)` runs an ASGI app on a loopback port for the length of a `with` block. |
| `fixtures.py` | Small, checkable fixtures. `subset_sqlite(src, dst, where_by_table)` copies a database's full schema and only the rows you select. `write_manifest` and `verify_manifest` record and check the sha256 and size of every fixture file. CLI: `python3 -m devtools.fixtures subset\|manifest\|verify`. |
| `check_map.py` | Keeping requirement-to-test maps honest: `python3 devtools/check_map.py tests/maps/*.md` fails when a map cites a test that does not exist or is defined twice. |
| `library_checklist.py` | Picking the pattern-library entries that matter for some code before writing its tests: `python3 devtools/library_checklist.py PATH [PATH ...] [--library DIR] [--root DIR] [--top N] [--kind pattern\|anti-pattern] [--json]`. Entries that cite the target files come first, as regression tests to pin. Entries that only share rare words with the code come after, as leads to read. Anti-patterns lead each tier. The library is read, never written. It defaults to `$PATTERN_LIBRARY`, else `~/Documents/Projects/pattern library`. |
| `skills/test-writer/` | A Claude skill that writes tests from that checklist. Each test is proved to fail without the fix, the tests are mapped with `check_map.py`, and new failure modes go back to the pattern librarian. To install it, link the folder into your skills folder: `ln -s "$PWD/devtools/skills/test-writer" ~/.claude/skills/test-writer`. |
| `templates/` | CI workflows and formats for test maps, seam tests and a missing-tests register. The PR template and CONTRIBUTING moved to `new-new/repo-bootstrap`. [`templates/README.md`](templates/README.md) says when to use each. |

## Tests

```bash
python3 -m unittest discover -s devtools/tests -t .
```

From the repo root. 86 tests, on Python 3.9.6 and 3.14.8; the real-uvicorn test is skipped when uvicorn is not installed.
