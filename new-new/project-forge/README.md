# Project Forge

One command from an empty folder to a governed repository whose own CI passes and whose service answers
its smoke probes, offline, in well under a minute.

**Technology:** Python 3.9+ (standard library only); composes the other `new-new/` modules; POSIX sh and PowerShell 5.1 demo wrappers

## Why

Answers *"how fast can we stand up a new project that is already reviewable, tested, scanned and
documented?"*. Most starts burn the first days on the same scaffolding: governance files, hooks,
config, logging, CI wrappers for whichever CI system the team uses, smoke tests, ADRs, a handover
manifest. Cookiecutter and friends would help, but in a locked-down environment they are an install
nobody approved, and the templates are someone else's code.

Here every file comes from a toolkit module you already own and test. A **recipe** says which modules
a kind of project needs. `forge.py` finds every `module.json`, renders the contributed files strictly
(an unknown variable writes nothing), refuses two modules writing one path, and then *proves* the
result: `git init`, the secrets scan, and the recipe's own verify commands, which are the generated
repo's CI run and, for services, a live smoke probe.

The generated repo also stays honest afterwards. `.forge/manifest.json` holds the sha256 of every
generated file, so `verify` lists what was hand-edited and what the toolkit now generates
differently, and `upgrade` re-renders only the files nobody touched.

## Usage

```bash
python forge.py list                                                   # modules (and bad manifests), recipes
python forge.py plan --recipe api-python --name orders-api             # file tree, source of each file, conflicts
python forge.py new  --recipe api-python --name orders-api --out ../orders-api              # preview
python forge.py new  --recipe api-python --name orders-api --out ../orders-api --apply --run-post
python forge.py new  --recipe data-pipeline --name sales-feed --out ../sales-feed --apply \
                     --var owner_role=data-platform-lead
python forge.py add feature-flags --project ../orders-api --apply      # a module after the fact
python forge.py verify  --project ../orders-api                        # hand-edited / missing / drift
python forge.py upgrade --project ../orders-api --apply                # refresh untouched files only
python forge.py plan --recipe my-recipe.json --name my-job             # your own recipe
```

### Inputs

| Input | Meaning |
|---|---|
| `--recipe` | a built-in name (`recipes/<name>.json`) or a path to your own recipe (`project-forge.example.json`) |
| `--name` | project name, lowercase kebab (`orders-api`); also `{{project_name}}` for modules that use it |
| `--var k=v` | a recipe variable; undeclared names are refused, required ones without a value are listed |
| `--out` | target folder; must be empty unless `--force` |
| `--apply` / `--run-post` | write (preview otherwise) / then run git init, post_steps, the secrets scan and verify |
| `--registry` | the `registry.json` listing the modules (default: the nearest one above this script) |

Recipe keys:

| Key | Meaning |
|---|---|
| `name`, `version`, `description`, `stack`, `targets` | `stack` + `targets` (CI and vendor tags such as `github`, `azure-devops`) select contributed files by their `stacks` and `vendor` |
| `vars` | `{name: {"default": ...}}` or `{"required": true}`; defaults may use earlier vars (`"{{name}}.example.com"`) and may be lists for `{{#each}}` |
| `modules` | a module name (its `contributes`, filtered), or `{"module", "files", "stacks", "exclude", "render"}`. `files` lists sources explicitly; `"render": false` copies byte-for-byte. A registered module that is not forge-marked (secrets-scan, a lib) can be named with `files`, since it has no `contributes` |
| `files` | forge-owned templates from `templates/`, same `from` / `to` / `render` / `merge` keys |
| `project` | the handover-pack manifest block, rendered into `project.json` |
| `post_steps`, `verify` | argv lists (no shell). Tokens: `{python}` and any `{{var}}` |

Templates (`_template.py`): `{{var}}`, `{{var|lower|upper|kebab|snake}}`, `{{#if v}}…{{else}}…{{/if}}`,
`{{#each list}}…{{this}} {{@index}} {{@last}}…{{/each}}`, dotted paths, and templated file names. `${{ … }}`
(GitHub Actions and Azure DevOps expressions) is never touched, and brace text that is not a tag, such
as JSON, stays literal. Two entries writing one path is an error unless the later one says `"merge": "append"`.

## Output

- **plan / preview:** every file with the module and source it comes from, then `N files from M sources; conflicts: 0`.
- **new --apply:** the project, plus
  - `project.json`: handover-pack's manifest fields (`name`, `purpose`, `components`, `envs`, `data_classes`,
    `slos`, `raci`, `risks`, `oncall`) plus `stack`, `modules` with versions, and `forge` (recipe, versions).
    `tools/handover_pack.py check --manifest project.json` runs in every generated CI.
  - `registry.json`: the project's own module registry (build_registry.py's format), so generated tools
    find their siblings by name inside the project and never walk up to a kit's registry. Each module's
    `path` is the folder its code landed in (several modules may share one, such as `tools/`); exports
    are kept when the exported file landed in that folder; `depends_on` / `optional_depends_on` keep only
    modules the project has. Any generated `.py` file that imports `_kitpath` gets a `_kitpath.py` next
    to it, so recipes need not list it.
  - `.forge/manifest.json` (forge and recipe versions, toolkit digest and module versions, vars, sha256 per
    file) and `.forge/recipe.json` (the recipe used).
- **--run-post:** `PASS|FAIL step ms` per step, then `post: PASSED in Ns`.
- **verify:** `hand-edited`, `missing`, `upstream-changed`, `new-upstream`, `orphaned` lines, or `verify: clean`.
- **upgrade:** `update`, `create`, `skip (hand-edited)`, `orphaned (left in place)` per file.

Exit codes: 0 clean, 1 a post step or verify failed / drift found, 2 bad input, unknown variable, conflict
or refused write (nothing is written).

### Recipes

| Recipe | Stack | What the generated repo contains | Proven by |
|---|---|---|---|
| `api-python` | python | repo-bootstrap governance files, git-hooks, config-contract (+ generated Python loader), `src/service.py` (service-skeleton), `src/log_kit.py`, `ci.py` + python preset + GitHub Actions and Azure DevOps wrappers, pipeline-lint, smoke-probe with healthz/readyz/version probes and `scripts/smoke_local.py`, six seed ADRs, `project.json`, container-kit Dockerfile (+ `src/app.py` entry), supply-chain pin check, `tests/test_service.py` | `ci.py --event pull_request`: lint (config check dev+prod, pipeline-lint, adr lint, handover check), unittest, local smoke, secrets + pin scan |
| `api-node` | node | the same shape on `src/service.js` and `src/log_kit.js`, `package.json` with an empty lockfile, `scripts/build.js` (writes `dist/server.js` for the container), `node --test` tests, Node config loader | same, with `node --check` and `node --test` |
| `data-pipeline` | sql | `data/{raw,staging,curated,serve}/`, `migrations/V0001` (sql-migrate) + `V0002__layers.sql`, a load-patterns spec, `dq/suite.json` (incl. a cross-tenant check), a schema contract, a two-tenant synth-data spec, sql-lint config, `tests/test_pipeline.py` | lint: sql-lint, sql-migrate verify, dq-assert compile, synth-data validate, load-patterns render; test: synth -> contract verify -> migrations -> dq-assert run on sqlite |
| `agent-tool-mcp` | python | mcp-stdio server (`mcp/server.json`, `tools.json`, `handlers.py` with an example tool), `mcp/calls.jsonl`, `.mcp.json`, llm-client in mock mode, claude-project-bootstrap `locked` profile (CLAUDE.md, `.claude/`) | `mcp_stdio.py check`, unit tests, `mcp_probe.py` replaying 10 calls (16 checks), `claude_project_bootstrap.py check` |
| `rag-app` | python | rag-lite, redact (masks before indexing), `scripts/build_index.py`, llm-client (mock), prompt-registry prompt + lock, `evals/` cases, scripted responses and gate | retrieval tests (no contact detail reaches the index), `llm_eval.py run` + `gate` |
| `static-docs` | docs | repo-bootstrap, git-hooks, adr-log seeds + index, handover pack built from `project.json`, `scripts/md_check.py` (titles, links, anchors, fences) | md_check, adr lint, handover check and **verify** (drift fails CI) |

## 60-second demo

```bash
sh demo.sh            # or .\demo.ps1, or python demo.py
python demo.py --all  # every recipe (api-node needs node on PATH)
python -m unittest tests.test_e2e -v   # the same proof as a test
```

For `api-python` (full): `forge new --apply --run-post`, then `python ci.py --stage test` in the generated
repo, then the generated service on an ephemeral port with the generated probes against it, then
`forge verify` (must be clean). `data-pipeline` and `agent-tool-mcp` get `forge new --apply`,
`ci.py --stage lint --stage test` and `forge verify`. Measured on a Windows laptop (Python 3.14, Node 24,
antivirus on), each recipe run on its own:

| Recipe | Mode | Seconds |
|---|---|---|
| api-python | full (generate, git init, secrets scan, full PR pipeline, test stage, live probes, verify) | ~20 |
| api-node | full | ~21 |
| data-pipeline | light | ~11 |
| agent-tool-mcp | light | ~9 |
| rag-app | light | ~12 |
| static-docs | generate + post steps + PR pipeline + verify | ~12 |

Rendering is under half a second; the rest is the generated repo proving itself.

## Notes

- **Nothing is downloaded and nothing is installed.** Generated repos are standard library only. The
  presets' hash-locked install steps are replaced by a `--version` setup step until a dependency is approved.
- **A recipe vendors the helpers it needs** (for example `service-skeleton/python/service.py` into `src/`),
  so a generated repo stands alone without the toolkit beside it.
- **Strictness is the point.** A contributed file with a `{{word}}` the recipe does not define fails the
  whole render. Files that keep their own placeholders for run time (prompt-registry prompts,
  claude-project-bootstrap templates and script) are copied with `"render": false`.
- **Workarounds for sibling content** (until those modules change):
  - `log-kit/SCHEMA.md` is excluded: git-hooks' `url-credentials` pattern flags its `scheme://user:pass@` example.
  - `redact.py` trips the same pattern in two documentation lines. `rag-app` ships secrets-scan's own
    `secrets_scan.py` as `.githooks/secrets_scan.py` (a recipe module entry; there is no forge copy of the
    patterns), and `.githooks/secrets-baseline.json`, which lists `(path, kind)` = `tools/redact/redact.py`,
    `url-credentials` with a reason. A secret of another kind, or in another file, blocks as usual.
  - The post-run secrets scan for a project without git-hooks loads secrets-scan's `scan_text` by name
    (`depends_on`; `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py`, drift group `kitpath`). When
    secrets-scan is missing, the run exits 2.
  - git-hooks depends on secrets-scan and release-version, so every recipe that ships git-hooks lists the
    two files it resolves: `secrets_scan.py` into `.githooks/` and `release.py` into `tools/release-version/`.
  - The container-kit Dockerfiles use `FROM ${ARG}` with `__PIN_DIGEST__`, which `pin_check.py` cannot resolve.
    `supply-chain-check.json` ignores `^Dockerfile$`, and `project.json` carries it as risk R-01 until the digest is filled in.
  - Some modules contribute nothing in `module.json` (`claude-project-bootstrap`, `schema-contract`),
    only an example config, or more than a recipe wants (`repo-bootstrap` also ships its renderer). The
    recipes therefore list explicit files for most modules. That keeps a generated repo stable when a
    module's manifest changes; `ShippedRecipes` in the tests catches a source file that moved.
- **post_steps output is not tracked** (for example `src/config_loader.py`, `CLAUDE.md`, `prompts.lock.json`,
  `docs/handover/`). Each comes from a tool that has its own `check` or `verify`, and CI runs that.
- `verify` exits 1 on any finding, hand-edits included. Hand-editing is expected; the list tells you which
  files `upgrade` will leave alone.
- Custom recipes: `add`, `verify` and `upgrade` use the copy in `.forge/recipe.json`. Pass `--recipe` to
  point them at your edited recipe. Built-in recipes always use the current version.
- Never run with real data or a live account. Every generated config holds env-var names and `secret://`
  references only, and the llm-client configs start in `mock` mode.
