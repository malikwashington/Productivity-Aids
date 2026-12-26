# Contributing to {{project_name}}

## Workflow

1. Branch from `{{default_branch}}`: for example `feat/add-export`, `fix/null-date`, `chore/bump-deps`.
2. Commit with conventional messages: `feat(scope): summary`, `fix: summary`.
3. Run the pipeline locally before you push: `python ci.py --event pull_request`.
4. Open a pull request using the template. Fill in risk, test evidence, and a rollback plan.
5. Merge after CI is green and a code owner approves. History is linear (squash or rebase).

## Local setup

```bash
{{setup_command}}
```

Install the git hooks once: `sh .githooks/install.sh --apply`.

## Rules

- No secrets, credentials, or real data in the repository, including in tests and fixtures.
- Every change ships with tests or an explanation of why it cannot have them.
- Pipeline changes go through the same review as code.

## Tests

- Tests are written before the code they test, and ideally by a different author (a person or a separate model session) from the code's. An author who writes both tends to test what the code does rather than what it should do.
- Once a milestone's tests are reviewed and accepted, their files are frozen: a change that needs an accepted test to change says so in its pull request, and the test changes in a commit of its own.
- No test may need the network (beyond the loopback address), untracked local data, or a secret. A test that would needs a fixture instead.
- A test run leaves the repository unchanged: no file created, none modified. Tests write only to temporary folders. The `tests` check fails otherwise.
- A test that pins a requirement is listed in the project's test map, a file that names the requirement and the tests that pin it as `file::Class::method`. Where the project keeps maps, a check fails when a map cites a test that does not exist.
- Behaviour built without its test is listed in the project's missing-tests register in the same pull request.

## What each CI check guards

- `tests`: the interpreter is the exact Python version the project pins, the whole test suite passes, no test leaves a file, socket or connection open, and the run leaves the repository unchanged.
- `lint`: the pinned linter finds no syntax error, import-placement error, undefined name or other pyflakes fault. Formatting is not checked.
- `pins`: each golden-output pin table is the one its log last recorded, and every log line is a JSON object.
- `one-file-per-commit`: on the branches that use it, no commit except a merge changes more than the allowed number of files outside the tests folder. A rename counts as two files.
- Any project-specific check, and the one thing it guards.
