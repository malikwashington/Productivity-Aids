# Config Contract

Declare configuration once, then check, document, diff, render and load it the same way in every stack.

**Technology:** Python 3.9+ (stdlib only). Generated loaders: Python, Node, .NET 6+, Java 11+, POSIX sh, Windows PowerShell 5.1.

## Why

Answers *"is this environment's configuration complete, typed, free of literal secrets, and free of
production values that leaked into a non-production overlay?"*

Configuration usually fails in one of three ways:

- a key is missing and nobody finds out until the code path that needs it runs;
- a password ends up in a committed JSON file;
- a dev overlay points at a production host because somebody copied a file.

This module declares every key once in `config.json`. It then refuses all three failures before a deploy, and lists
**every** problem in one run so you do not have to fix them one at a time. It never prints a value: an error names the key, the
layer and the problem.

Layers are deep-merged in this order. Later layers win:

```
contract default -> base.json -> <env>.json -> local.json (gitignored) -> APP_* environment variables
```

## Usage

```bash
# Check one environment. Exit 1 lists every error. --explain shows which layer set each key.
python config_contract.py check --config config.json --env dev --explain

# Write .env.example, CONFIG.md and the preflight gate checks.
python config_contract.py example   --config config.json --out .env.example
python config_contract.py doc       --config config.json --out CONFIG.md
python config_contract.py preflight --config config.json --env prod --out preflight.json

# Compare .env.example with a developer's .env, or with the live environment. Values are never printed.
python config_contract.py env-diff --example .env.example --env-file .env
python config_contract.py env-diff --example .env.example --environ --prefix APP_ --strict

# The resolved file layers for one env, as dotenv. Secrets appear only as secret:// refs.
# Refused unless check passes.
python config_contract.py render --config config.json --env prod --out prod.env

# A typed, fail-fast loader for the app itself.
python config_contract.py loader --config config.json --lang python --out src/config_loader.py
```

Try it on the bundled example: `python config_contract.py check --config config-contract.example.json --env dev --explain`.

### Inputs

| Field (contract) | Meaning |
|---|---|
| `prefix` | env var prefix (default `APP_`). `db.host` maps to `APP_DB_HOST`. |
| `environments` / `prod_environments` | allowed `--env` values, and which of them count as production |
| `prod_markers` | regexes that identify production-only values, such as hosts, `/prod/` and account ids. A match in a non-prod env is an error. |
| `layers_dir` | folder holding `base.json`, `<env>.json` and `local.json`, relative to the contract |
| `keys[]` | `name` (lower dotted), `type` (`str int float bool url enum path duration`), `required`, `secret`, `default`, `allowed`, `pattern` (full match), `description`, and `env: {<env>: {<attr>: ...}}` per-env overrides |
| `allow_local_in_prod` | default false: a `local.json` present for a prod env is an error |

In layer files, keys are nested objects (`{"db": {"host": ...}}`). Durations are `30s`, `5m`, `2h`, `1d`, `250ms`, or plain seconds.

### What `check` refuses

| Refusal | Why |
|---|---|
| a secret key holding a literal in a file layer | it must be `secret://<tenant>/<env>/<name>`, resolved at run time by `../secret-adapter/` |
| a credential-shaped value on a non-secret key (token shapes, `user:pw@` URLs, `Password=`) | it is a secret that was not declared as one |
| a key whose name reads as a credential but is not declared `secret` | catches the misdeclaration before a value turns up |
| a `prod_markers` match while `--env` is not production | **segregation tripwire**: a non-prod environment must never reach production |
| `local.json` present for a production env | developer overrides do not belong in production |
| unknown keys, type, enum and pattern violations, missing required keys | the usual failures, all reported in one run |

## Output

- `check`: one `ERROR  <key>  [<layer>]  <problem>` line per error, then a summary. `--json` gives the same data as JSON,
  and `--explain` adds the source of each key. Secret literals show as `<redacted>`.
- `example`: `.env.example` with a description and type comment for each key. Non-secret defaults are filled in and secrets are left empty.
- `env-diff`: `MISSING`, `EMPTY`, `DUPLICATE` and `EXTRA` lines. Missing, empty and duplicate keys fail. Extra keys fail only with `--strict`.
- `doc`: `CONFIG.md` with a Markdown table of key, env var, type, required, secret, default, constraint, per-env overrides and description.
- `preflight`: `{"preflight": {"checks": [{"name", "type": "envVarSet", "var"}]}}`, the shape that
  the claude-hooks module's `phase-gates/preflight-checks.ps1` reads. It covers every key that is required in that env and has no default.
- `loader`: the template from `templates/<lang>/`, rendered with the key table. Each loader reads environment variables, applies defaults,
  converts types and fails once with every problem, naming variables and never values. Secrets come back wrapped:
  `Secret` with a redacted repr and `.reveal()` in Python, Node, .NET and Java, and `SecureString` in PowerShell. The sh loader only validates and exports defaults.

Exit codes: 0 clean, 1 errors found, 2 bad contract or input.

## Notes

- `load_env(path=".env", override=False)` is a stdlib dotenv loader. Existing environment variables win by default. It
  handles `export`, quotes, `\n` escapes in double quotes, and trailing `# comments`.
- The loaders read **environment variables only**. Layer files are for checking and rendering, and `render` produces what a deploy
  injects. That keeps the running app free of file-layer logic and identical in every stack.
- Secret values injected through `APP_*` env vars are accepted at run time. A literal secret in a **file** is not.
- The Python, Node, sh and PowerShell loaders were rendered and run here. The Python and Node loaders are also exercised in the tests.
  The .NET and Java loaders were rendered but **not compiled here**, because no SDK is installed.
- In the sh loader, patterns use `grep -E`, so keep contract patterns ERE-compatible. The other languages use their own
  regex engines with a full match. Avoid lookarounds if you want the same result everywhere.
- Add `local.json`, `.env` and `*.env` to `.gitignore`.
