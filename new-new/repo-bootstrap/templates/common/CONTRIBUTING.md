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
