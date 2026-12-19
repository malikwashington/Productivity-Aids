# CI Entrypoint

`ci.py` is one config-driven stage runner, and it *is* the pipeline: the same command runs on a laptop
and in GitHub Actions, Azure DevOps, GitLab, or Jenkins.

**Technology:** Python 3.9+ (standard library only); POSIX sh, PowerShell 5.1+, make shims; vendor YAML / Groovy wrappers

## Why

Answers *"will this pass CI?"* without pushing the change to find out. The usual pipeline keeps its
logic in vendor YAML. You can't run that YAML locally, it is different on every platform, and it has to
be rewritten every time the client's CI changes. This module moves the logic into `ci.json`, which is a
list of argv commands per stage. Each CI system then gets a wrapper that does one thing: call `ci.py`.

- **Same inputs everywhere.** The environment is stripped to an allowlist before every step, so a
  local run cannot pass because of something exported in your shell.
- **Fixed verbs.** Stages are always named `setup`, `lint`, `test`, `build`, `scan`, `package`,
  `deploy`, `smoke`, `clean`, or `doctor`. A `:suffix` is allowed, as in `test:unit` and `test:e2e`.
  Every repo you stand up therefore answers `make test` and `--stage deploy` the same way.
- **No shell.** Steps are argv lists, so there is no quoting, globbing, or injection surface. Anything
  that needs a shell has to call `sh -c` explicitly, where a reviewer will see it.
- **Changing CI platforms is a copy.** Moving from GitHub to Azure DevOps means copying a different
  wrapper. `ci.json` does not change.

## Usage

```bash
python ci.py --list                                 # stages, needs, events
python ci.py --event pull_request                   # what CI runs on a PR
python ci.py --stage test:unit --stage lint         # named stages (plus their needs)
python ci.py --event release --dry-run              # print the plan, argv, cwd, env NAMES; run nothing
python ci.py --stage doctor                         # built-in: every tool resolves, every cwd exists
python ci.py --preset python --list                 # use a preset with no ci.json yet
./ci.sh --event push        .\ci.ps1 --event push        make test        make ci EVENT=pull_request
```

### Inputs

`ci.json` (copy `ci.example.json`, or start from `"preset": "python"` and override):

| Key | Meaning |
|---|---|
| `preset` | base preset (`python`, `node`, `dotnet`, `java`, `sql-only`). `ci.json` replaces preset stages one by one, and `"stage": null` removes one |
| `env_allowlist` | env names or globs passed through from the caller. A glob never passes a credential-looking name (`*TOKEN*`, `*SECRET*`, `*PASSWORD*`, `*_KEY`). List those by exact name, on the one stage that needs them |
| `env` | fixed, non-secret values set for every stage |
| `default_timeout` / `reports_dir` | seconds per step (900) / output folder (`ci-reports`) |
| `stages.<verb[:suffix]>` | `steps` (list of argv lists), `needs`, `cwd`, `timeout`, `env`, `env_allowlist`, `allow_failure`, `os.{windows,linux,darwin}` overrides |
| `events.<event>` | stage list for `pull_request`, `push`, `release`, `schedule`, `local`... |

Tokens in argv, cwd, and env: `{python}` (the running interpreter), `{root}` (the config folder),
`{os}`, and `{reports}`. Flags: `--no-deps` runs only the named stages. `--keep-going` keeps running
unrelated stages after a failure, but dependents of the failed stage are still skipped. `--quiet`
stops output streaming; the output is still captured into JUnit.

The process-start variables Windows needs (`SYSTEMROOT`, `COMSPEC`, `PATHEXT`, `TEMP`...) always
pass through. They carry no project data.

## Output

```
ci: linux plan: setup -> lint -> test:unit -> build
[lint] 1 step(s) in /work/repo
  $ /usr/bin/python3 -m compileall -q src
[lint] passed
[test:unit] FAILED
[build] SKIPPED (needs failed stage test:unit)
```

- `ci-reports/ci-junit.xml` has one testcase per step. Failures carry the last 200 output lines, and
  skipped stages are marked.
- `ci-reports/ci-summary.md` is a stage table. When `$GITHUB_STEP_SUMMARY` is set, the table is also
  appended to it, so it shows on the run page.

Exit codes: 0 all passed, 1 a stage failed or was skipped, 2 bad config, unknown stage, or unknown event.

### Vendor wrappers (each one only calls `ci.sh` / `ci.ps1` and so `ci.py`)

| Folder | What | Hardening |
|---|---|---|
| `github-actions/` | `ci-reusable.yml` (`workflow_call`, OS matrix, separate `deploy` job with `environment:`) and the `ci.yml` caller (event name mapped to ci.json event) | `permissions: contents: read`, `actions/*` pinned by SHA with a `# vX` comment, `persist-credentials: false`, `timeout-minutes` on each job, inputs passed via `env:` |
| `azure-devops/` | `ci-template.yml` extends template (image matrix via `each`, optional deployment stage), `azure-pipelines.yml` caller | `persistCredentials: false`, `timeoutInMinutes`, event derived from `BUILD_REASON` at run time |
| `gitlab/` | `ci-template.yml` hidden `.ci-entrypoint` job, `.gitlab-ci.yml` caller via `include: local` | image pinned by `@sha256:<digest>`, `timeout`, JUnit report artifact |
| `jenkins/` | declarative `Jenkinsfile` | single-quoted `sh`, values via `withEnv`, no `${params.*}` interpolation; `timeout`; `junit` in `post` |

## Notes

- **The vendor files were not run here.** No CI runner was available. The tests line-scan them for
  the properties that matter (SHA pins, permissions, timeouts, credentials, and calling only ci.py).
  Run `new-new/pipeline-lint` over them too.
- **Verify the action SHAs before first use**, for example with
  `git ls-remote https://github.com/actions/checkout refs/tags/v4.2.2`. Then mirror them into the
  client's allowed-actions list.
- Presets are starting points that assume a hash-locked install (`--require-hashes`, `npm ci`,
  `--locked-mode`). The `sql-only` lint step calls `sqlfluff`. Remove that step if the tool isn't
  approved.
- If a `doctor` stage is defined in `ci.json`, it replaces the built-in check. The built-in check runs
  only when `doctor` is not configured.
- A step's output is streamed live. Only the last 200 lines are kept for the JUnit failure body.
