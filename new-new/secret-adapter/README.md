# Secret Adapter

Resolves `secret://<tenant>/<env>/<name>` through an ordered list of backends. It fails closed, stays inside one namespace, keeps
values redacted and caches in memory only.

**Technology:** Python 3.9+ (stdlib only). Vendor backends call the `aws`, `az` or `gcloud` CLI, or Vault over HTTPS.

## Why

Answers *"can this process get the secrets it needs from the store it is allowed to use, without a value ever being printed,
cached to disk, or fetched from another tenant or environment?"*

Code that reads secrets usually grows one `if cloud == ...` branch per environment. It also tends to fall back to a stale value
when the real store is down, and ends up printing a password in a debug log. This adapter gives the app one call. The store is a
config choice: env vars on a laptop, mounted files in a container, or a cloud vault in production. The application code does not
change.

The reference format matches `../config-contract/`, so a contract key declared `secret` holds a `secret://` ref and the app resolves
it here.

## Usage

```python
from secret_adapter import Resolver
r = Resolver.from_config("secret-adapter.json")          # bound to one tenant + env
pw = r.get_secret("secret://tenant-a/dev/db-password")    # -> Secret
print(pw)                                                 # Secret(secret://tenant-a/dev/db-password: <redacted>)
connect(password=pw.reveal())                             # revealing is explicit and greppable
```

```bash
# Readiness check at deploy time: prints ok / missing / refused / error per ref and never a value.
python secret_adapter.py --config secret-adapter.json --check secrets.json
```

`get_secret(ref)` at module level uses `$SECRET_ADAPTER_CONFIG`. If that is not set, it uses an env-only resolver bound to
`$SECRET_ADAPTER_TENANT` and `$SECRET_ADAPTER_ENV`.

### Inputs

`secret-adapter.json`, copied from `secret-adapter.example.json`:

| Field | Meaning |
|---|---|
| `tenant`, `env` | the namespace this process is bound to. Any other tenant or env is refused. |
| `mode` | `deployed` (default) or `local`. Only `local` permits the `dotenv` backend. |
| `ttl_seconds` | in-memory cache lifetime. `0` turns caching off. |
| `backends[]` | tried in order. The first backend that has the secret wins. |

| Backend `type` | Where | Key options |
|---|---|---|
| `env` | env var, default `SECRET_{TENANT}_{ENV}_{NAME}`: upper case, non-alphanumerics become `_` | `pattern` |
| `file` | `<root>/<layout>`, default `/run/secrets` + `{tenant}/{env}/{name}`. For a CSI mount use `layout: "{name}"`. Exactly one trailing newline is stripped. | `root`, `layout` |
| `dotenv` | a `SECRET_*=` file, **local mode only** | `path`, `pattern` |
| `aws-secretsmanager` | `aws secretsmanager get-secret-value` (`aws/`) | `region`, `profile`, `name_template` |
| `aws-ssm` | `aws ssm get-parameter --with-decryption` (`aws/`) | `region`, `profile`, `name_template` (`/...`) |
| `azure-keyvault` | `az keyvault secret show` (`azure/`). `_ . /` become `-`. | `vault` or `vault_template`, `name_template`, `subscription` |
| `gcp-secretmanager` | `gcloud secrets versions access` (`gcp/`). `. /` become `_`. | `project`, `name_template`, `version` |
| `vault-kv2` | `GET /v1/<mount>/data/<path>` (`vault/`), with the token read from an env var | `addr`, `mount`, `path_template`, `field`, `token_env`, `namespace`, `ca_file` |

Templates use `{tenant} {env} {name}`, or the upper-case forms `{TENANT} {ENV} {NAME}`.

## Output

- `get_secret` returns a `Secret`.
  - `str`, `repr`, `format` and f-strings are all redacted.
  - `.reveal()` returns the value.
  - Equality is constant-time (`hmac.compare_digest`).
  - It cannot be hashed, pickled or `len()`'d.
- Errors are `SecretNotFound`, `NamespaceError`, `BackendError` and `ConfigError`, all subclasses of `SecretError`. A message names
  the ref and the backend. It never includes a value or raw CLI output.
- `--check` prints `ok`, `missing`, `refused`, `invalid` or `error` for each ref, then a summary.

Exit codes: 0 all resolved, 1 any not resolved, 2 bad config or input.

## Notes

- **Fails closed.** A backend *error* such as a timeout, access denied or an expired token raises at once. It does not fall through to
  a lower-priority backend, because that would silently serve a stale or shadow copy. Only a clean "not found" moves on to the next
  backend.
- **Namespace binding** is checked before any backend is asked, so a dev process cannot even probe for prod names.
- **Vendor CLIs.**
  - The argv is always a list (`shell=False`), and the CLI runs by its full resolved path, so the Windows `.cmd` shims work.
  - Every interpolated value passes `safe_arg`: no leading `-`, no whitespace and no shell metacharacters. A crafted name therefore
    cannot become a flag such as `--endpoint-url`.
  - CLI stderr is classified into not-found, denied or exit code, and is never echoed.
  - AWS uses `--output json`, so a binary or null secret is an error rather than the string `None`.
- **Vault** refuses plain `http://` except to a loopback dev server. It sends the token as `X-Vault-Token` and never puts it in config.
  A soft-deleted latest version counts as not found.
- **Not executed here.** The `aws`, `az`, `gcloud` and Vault backends were **not run against real services**. The tests mock the
  subprocess runner and the HTTP function, and assert the exact argv and URL. Check the argv against your CLI version before
  relying on it, especially `--query` paths.
- **Cache.** The cache is per resolver, in process memory, and holds `Secret` objects, so it lasts only as long as the process.
  Rotation is picked up when the TTL expires or after `clear_cache()`.
