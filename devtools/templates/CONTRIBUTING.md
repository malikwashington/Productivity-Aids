# Contributing to <PROJECT>

## Set up and run the tests

From the repository root:

```sh
<SETUP COMMAND>                                   # e.g. uv sync --frozen --no-install-project
python --version                                  # must print: Python <X.Y.Z>
python <RUNNER> <TESTS_DIR> --fail-on-resource-warning   # or: python -m unittest discover -s <TESTS_DIR> -t .
git status --porcelain                            # must print nothing
```

Python is exactly <X.Y.Z>. <Why: e.g. pinned outputs depend on that interpreter's HTML parser>, so no other version may stand in.

The other checks CI runs can be run the same way:

```sh
uvx ruff@<VERSION> check --isolated --no-cache --select <RULES> --ignore <RULES> .
sh <SCRIPTS>/one_file_per_commit.sh origin/main..HEAD
```

## Branches and pull requests

`main` is protected: every change arrives by pull request, and merges only when the checks below pass. <Merge style: merge commits / squash.>

<Branch names, e.g. `build/<milestone>` for product code, `fix/<topic>`, `docs/<topic>` for the rest.>

## Commits

<On `build/*` branches each commit changes at most <N> file(s) outside `<TESTS_DIR>/`; a commit that changes only tests may change several. Subject line: `<TASK-ID>: <the one change>`.>

## Tests

- Tests are written before the code they test, and ideally by a different author (a person or a separate model session) from the code's. An author who writes both tends to test what the code does rather than what it should do.
- Once a milestone's tests are reviewed and accepted, their files are frozen: a change that needs an accepted test to change says so in its pull request, and the test changes in a commit of its own.
- No test may need the network (beyond the loopback address), the untracked `<DATA_DIR>/` folder, or a secret. A test that would needs a fixture instead.
- A test run leaves the repository unchanged: no file created, none modified. Tests write only to temporary folders. The `tests` check fails otherwise.
- A test that pins a requirement is listed in `<TESTS_DIR>/maps/`, and `python devtools/check_map.py <TESTS_DIR>/maps/*.md` must pass.
- Behaviour built without its test is listed in `<TESTS_DIR>/MISSING-TESTS.md` in the same pull request.

## What each CI check guards

- `tests`: the interpreter is Python <X.Y.Z>, the whole suite under `<TESTS_DIR>/` passes, no test leaves a file, socket or connection open, and the run leaves the repository unchanged.
- `lint`: ruff <VERSION> finds no syntax error, import-placement error, undefined name or other pyflakes fault (rules `<RULES>`, less those ignored in `lint.yml`). Formatting is not checked.
- `pins`: each golden-output pin table is the one its log last recorded, and every log line is a JSON object.
- `one-file-per-commit`: on <branches>, no commit except a merge changes more than <N> file(s) outside `<TESTS_DIR>/`. A rename counts as two files.
- <Any project-specific check, and the one thing it guards.>
