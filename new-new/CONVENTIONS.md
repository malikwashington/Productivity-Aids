# new-new module conventions

Every module in `new-new/` follows this contract. `project-forge` relies on it to find modules and combine them.

## Layout
```
new-new/<module-name>/            kebab-case
  README.md                       # Title, one-line summary, **Technology:** line, then
                                  # ## Why / ## Usage / ### Inputs / ## Output / ## Notes
  <module_name>.py                # stdlib-only Python 3.9+ entry point (snake_case)
  <module-name>.example.json      # copy-and-edit config, placeholders in <angle brackets>
  module.json                     # manifest (below)
  tests/test_<module_name>.py     # unittest, offline, deterministic
  <vendor>/...                    # vendor-specific material only
```

## Entry-point script
- Starts with a docstring that answers one question ("Answers ..."), then Usage, Inputs, Outputs and Exit codes. See `new stuff/report-pin/report_pin.py`.
- Exit codes: **0** clean, **1** finding / drift / failed check, **2** bad input or config (fail closed).
- Previews by default. Anything that changes state outside the working folder needs `--apply`.
- Secrets: a config holds the *name* of an env var or a `secret://` reference, never the value. A secret value is never printed.
- Root code uses the standard library only. Vendor SDKs may appear only inside vendor subfolders, and they must be optional. Vendor scripts call the approved CLI (`aws`, `az`, `gcloud`, `gh`, `psql`...) rather than an SDK.
- Never run a real vendor CLI (`aws`, `az`, `gcloud`, `gh`, `terraform`, `kubectl`...) while building or testing, not even a read-only call. The machine may be logged in to a live account. Vendor paths are tested only through an injected fake runner.
- No network access in tests. Any live call has a mock/fixture path.
- Small helpers (JUnit writer, SQL normalizer, HMAC tokenizer, tiny JSON-schema subset) are copied into each module that uses them, so every module stands alone.
- Never give a helper file a name the standard library already uses, even with a leading underscore: `_tokenize`, `tokenize`, `json`, `secrets`, `types`, `logging`, `select`, `string`, `ast`. A built-in module takes precedence over a local file, so the wrong code loads with no error (CPython 3.12+ ships `_tokenize`). Use names like `_tokenizer.py` or `_tfjson.py`.
- `__pycache__/` is never committed. Compiled `.pyc` files embed the absolute path they were built from.
- A module may optionally use a sibling (`../<sibling>/`) at run time. If the sibling is missing, it degrades with a clear message and never crashes.

## module.json
```json
{
  "name": "config-contract",
  "version": "0.1.0",
  "category": "foundation | security | iac | deploy | data-quality | data-sanitation | data-segregation | data-platform | app | ai | workflow",
  "purpose": "one line",
  "stacks": ["any"],
  "entrypoints": {"check": "python config_contract.py check --config config.json"},
  "contributes": [{"from": "templates/python/config_loader.py", "to": "src/config_loader.py", "stacks": ["python"]}],
  "vars": {"project_name": "required"},
  "post_steps": ["python config_contract.py check --config config.json"],
  "tests": "python -m unittest discover -s tests",
  "vendors": ["aws", "azure", "gcp"]
}
```
`contributes` lists the files `project-forge` copies into a new project. The `{{var}}` placeholders in those files are rendered strictly, so an unknown variable is an error. Some files must be left unrendered:
- `${{ ... }}`, a GitHub Actions or Azure expression, is never rendered. The `$` prefix exempts it.
- A contribute entry with `"render": false` is copied byte-for-byte. Use this for templates that keep their own `{{ }}` placeholders for runtime.

Contribute `stacks` names (an entry is copied when any of its stacks is selected, or it says `any`). The module-level `stacks` picks the module, and the entry-level `stacks` picks the files:
- languages and runtimes: `python`, `node`, `dotnet`, `java`, `sql`, `sh`, `powershell`, `terraform`, `kubernetes`, `docker`, `airflow`, `dbt`, `linux`, `windows`;
- code hosts and CI platforms: `github` (Actions workflows and `.github/` files), `azure-devops`, `gitlab`, `jenkins`;
- clouds and data platforms: `aws`, `azure`, `gcp`, `postgres`, `snowflake`, `databricks`, `redshift`.
Two entries may not write the same `to` path when their stacks can both be selected. CI files that a module contributes go under `ci/<platform>/` or `pipelines/`, and only `ci-entrypoint` owns the root `.gitlab-ci.yml`, `azure-pipelines.yml` and `Jenkinsfile`. `../kit/system_tests_runner/tests/test_manifests.py` checks these rules.

## Content rules
- No company, industry, client, person, host, account or brand identifiers anywhere. Use `example.com`, `<placeholder>` values, account `123456789012`, and roles such as `data-owner`, never names.
- "Regulated environment" stays generic. Do not refer to any specific industry or regulator.
- Default Anthropic model ids: `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`.
- GitHub Actions: `actions/*` and `astral-sh/*` only, pinned to a full commit SHA with a `# vX.Y.Z` comment (`standards/ACTION-PINNING.md`). Least-privilege `permissions:`, `timeout-minutes` on every job, event data passed through `env:`.
