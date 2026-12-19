# Change Detect

Maps the files a change touches to the modules that must be rebuilt and retested, then emits a
list or a ready-made CI matrix for GitHub, Azure DevOps, GitLab, or Jenkins.

**Technology:** Python 3.9+ (standard library only); git

## Why

Answers *"what does this change actually affect?"*. A monorepo pipeline that rebuilds everything gets
slow until people stop waiting for it. A pipeline that rebuilds only the changed folder misses the
service that depends on the library you just edited. This tool does both halves:

1. Changed files are matched to modules by glob. `*` stays within a path segment, and `**` crosses
   segments.
2. Every module that **depends on** a changed module is added, transitively. A change to `lib-core`
   brings in `api`, then `web`, which depends on `api`.
3. A **global trigger**, such as the CI config, a lockfile, or a workflow file, marks every module
   changed. It is the one case where "only what changed" would be wrong.
4. Files on the `ignore` list (docs, `*.md`) trigger nothing.

The diff is `base...head`, three dots, which means from the merge base. Commits that landed on the
base branch after you branched are not counted as your change.

## Usage

```bash
python change_detect.py --config change-detect.json --base origin/main --explain
python change_detect.py --config change-detect.json --base origin/main --format matrix
python change_detect.py --config change-detect.json --files libs/core/a.py docs/x.md
git diff --name-only A...B | python change_detect.py --config change-detect.json --files-from -
python change_detect.py --config change-detect.json --all --format matrix      # nightly / release
```

### Inputs

| Key / flag | Meaning |
|---|---|
| `modules.<name>.paths` | globs owned by the module (name: `[A-Za-z0-9._-]+`; it becomes a job name) |
| `modules.<name>.depends_on` | module names this one builds on. An unknown name is exit 2. Cycles are tolerated, and both sides are selected |
| `modules.<name>.*` | any other field (`path`, `stack`...) is copied into the matrix entry |
| `global_triggers` / `ignore` | globs |
| `gitlab.job_template` / `gitlab.extends` | what the generated child jobs include and extend |
| `--base`/`--head`, `--files`, `--files-from`, `--all` | exactly one source of changed files |
| `--format` | `list`, `matrix`, `ado-matrix`, `gitlab-child`, `github-output` |
| `--explain` | why each module was selected, plus any files that matched no module (stderr) |

## Output

```
["api", "lib-core", "web", "worker"]                                       # list
{"include": [{"module": "api", "path": "services/api", "stack": "python"}]} # matrix
modules=[...]  matrix={...}  any=true                                       # github-output -> $GITHUB_OUTPUT
```

`ado-matrix` is `{name: {module, path, ...}}`, the shape `strategy.matrix` expects. `gitlab-child`
is a child-pipeline YAML with one job per module, each extending `.module-job`. Extra fields become
`MODULE_<FIELD>` variables. When nothing changed, it emits a no-op job, because GitLab rejects an
empty child pipeline.

Exit codes: 0 ok, including when nothing changed; 2 bad config, unknown module, or git failure.

| Vendor | Snippet |
|---|---|
| `github-actions/changes.yml` | `detect` job → `outputs` → `strategy.matrix: ${{ fromJSON(needs.detect.outputs.matrix) }}`, skipped when `any` is false. Event SHAs are passed through `env:`, and a new branch (before = zeros) falls back to `--all` |
| `azure-devops/changes.yml` | `##vso[task.setvariable variable=matrix;isOutput=true]` → `matrix: $[ dependencies.detect.outputs['changes.matrix'] ]` |
| `gitlab/.gitlab-ci.yml` + `module-job.yml` | generate `child-pipeline.yml` as an artifact → `trigger: include: artifact:` with `strategy: depend` |
| `jenkins/Jenkinsfile` | `--format matrix` → `readJSON` → a map of closures → `parallel branches` |

## Notes

- **The vendor snippets were not run here.** The tests line-scan them, and they pass the sibling
  `pipeline-lint`, except for the GitLab file's deliberate `<digest>` placeholder. The Jenkins
  snippet needs the Pipeline Utility Steps plugin for `readJSON`.
- CI checkouts must have history: use `fetch-depth: 0`, `fetchDepth: 0`, or `GIT_DEPTH: "0"`. A
  shallow clone has no merge base, and the tool exits 2 with a hint rather than guessing.
- Refs are validated before they reach git. A ref that looks like an option (`--upload-pack=...`) is
  refused.
- A file that matches no module is not an error, but `--explain` lists it. Many unmatched files
  usually mean the config is missing a module.
