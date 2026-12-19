# Pipeline Lint

A security and hygiene lint for CI pipeline files: GitHub Actions, Azure Pipelines, GitLab CI, and
Jenkins. It uses only the standard library.

**Technology:** Python 3.9+ (standard library only, line and indentation scanner, no YAML library)

## Why

Answers *"can this pipeline be hijacked, run forever, or deploy without a gate?"* before it merges.
Pipeline files run with the most privileged credentials in the repo, yet they are the files reviewed
least carefully. The failures are always the same:

- an action pinned to a tag someone can move;
- a token with `write-all`;
- a PR title pasted into a shell;
- `pull_request_target` running the contributor's code;
- a job with the 6-hour default timeout;
- a deploy job with no approval gate.

Every one of those is a short, mechanical check. Third-party linters for this need a package install
or a container, and a locked-down environment may allow neither. This one is a single file plus four
rule files that you can read in ten minutes.

| Rule | Platform | Finding |
|---|---|---|
| GHA001 | GitHub Actions | `uses:` not pinned to a 40-hex SHA, or a `docker://` image without a digest |
| GHA002 | GitHub Actions | action owner not in `allowed_owners` (default: `actions`) |
| GHA003 | GitHub Actions | no `permissions:` at the workflow level or on the job |
| GHA004 | GitHub Actions | `permissions: write-all`, or `: write` scopes at the workflow level |
| GHA005 | GitHub Actions | `pull_request_target` together with a checkout of the PR head (`ref:` from `pull_request.head`, `github.head_ref`, `refs/pull/`, `gh pr checkout`) |
| GHA006 | GitHub Actions | `${{ github.event.* }}`, `${{ inputs.* }}`, or `${{ github.head_ref }}` inside a `run:` (inline or block scalar) |
| GHA007 | GitHub Actions | a job without `timeout-minutes` (reusable-workflow calls are exempt) |
| GHA008 | GitHub Actions | a job whose id or name matches `deploy_job_pattern` but has no `environment:` |
| GHA009 | GitHub Actions | `actions/checkout` without `persist-credentials: false` |
| ADO001 | Azure Pipelines | a `resources.repositories` entry with no `ref:`, or a `ref:` that is not `refs/tags/...` |
| ADO002 | Azure Pipelines | a container image without `@sha256:<64 hex>` |
| ADO003 | Azure Pipelines | a macro an attacker can control (`$(System.PullRequest.SourceBranch)`, `$(Build.SourceVersionMessage)`...) inside `script`, `bash`, or `powershell` |
| GL001 | GitLab CI | `include: remote`, or an include given as a URL |
| GL002 | GitLab CI | an `image:` (string or `name:`) without a digest. A `<digest>` placeholder counts as unpinned |
| GL003 | GitLab CI | `include: project` without `ref:` |
| JK001 | Jenkins | `@Library('x')` or `library 'x'` without `@version` |
| JK002 | Jenkins | `${params.*}` inside a double-quoted or `"""` `sh` / `bat` / `powershell` string, where Groovy interpolates it into the shell |

## Usage

```bash
python pipeline_lint.py .                                  # walk the repo
python pipeline_lint.py .github/workflows azure-pipelines.yml --config pipeline-lint.json
python pipeline_lint.py ci/ --format json > lint.json
python pipeline_lint.py templates/build.yml --kind azure-devops   # force a rule set
python pipeline_lint.py --list-rules
```

### Inputs

| Input | Meaning |
|---|---|
| paths | files or folders. Folders are walked, skipping `.git`, `node_modules`, and venvs |
| `--config` | copy `pipeline-lint.example.json`. It holds `allowed_owners`, `disable` (rule ids), `ignore` (`{rule, path glob, reason}`), and `deploy_job_pattern` |
| `--kind` | force one rule set. Without it, files are classified by name (`.github/workflows/*.yml`, `azure-pipelines*.yml`, `*.gitlab-ci.yml`, `Jenkinsfile*`) and then by content |
| inline | `# pipeline-lint: ignore GHA006 <reason>` (`//` in Jenkinsfiles) on the line itself or the line above it |

## Output

```
.github/workflows/ci.yml:15 GHA006 ${{ github.event.pull_request.title }} inside run:; pass it through env: and quote "$VAR"
Jenkinsfile:9 JK002 ${params.*} in a double-quoted shell string; use single quotes and "$VAR"
```

`--format json` prints `[{"path", "line", "rule", "kind", "message"}]`.
Exit codes: 0 clean, 1 findings, 2 bad input (a missing path, a bad config).

## Notes

- **It is a line scanner, not a YAML parser.** That is a deliberate trade-off so the tool needs no
  third-party library. It models block-style YAML the way pipelines are actually written: nested
  maps, `- ` lists (indentless ones included), and `|` / `>` block scalars. It does **not** model
  flow-style maps (`{a: 1}`), anchors and aliases, multi-document files, or template expansion. A
  construct it cannot see is a missed finding, not a crash. Pair it with the platform's own validator.
- It is **not executed against a live CI system**. The tests run it over fixtures, and over this
  toolkit's own `ci-entrypoint` wrappers, where the only expected finding is the deliberate `<digest>`
  placeholder.
- A finding you accept needs a reason. Put it in the config `ignore` entry or the inline comment, so
  the next reviewer can see why.
- Rules live in `<vendor>/rules.py`. Each file exposes `RULES`, `detect(path, text)` and
  `check(ctx, cfg)`. To add a rule, add an id to `RULES` and append `(line, id, message)`.
