# Env Doctor

Day-one machine readiness report: every finding comes with its fix.

**Technology:** Python 3.9+ (stdlib only); Windows PowerShell 5.1 for the `powershell/` subset

## Why

Answers *"can this machine build and ship the stack today, and if not, what exactly do I do?"*.
On a locked-down laptop the first day usually goes like this: `pip install` fails with
`CERTIFICATE_VERIFY_FAILED`, `npm` cannot see the registry because `NO_PROXY` is empty, a git
checkout dies on a 261-character path, and line endings churn every file. Each problem is easy once
you have named it, and slow while you have not.

This runs every one of those checks in a few seconds and prints the remediation beside each finding.
That makes the report the to-do list for the access request or the service-desk ticket.

It is **offline by default**. Network checks only run with `--online`, so the report is safe on a
machine whose outbound traffic is monitored or blocked.

## Usage

```bash
# copy and edit the config, then pick the stack(s)
python env_doctor.py --config env-doctor.json --stack python --stack node

# machine-readable, for a ticket or a dashboard
python env_doctor.py --config env-doctor.json --stack python --json > readiness.json

# allow the network checks: TLS verify, package index, clock skew
python env_doctor.py --config env-doctor.json --stack python --online

# interop with the claude-hooks module's phase-gates
python env_doctor.py --config env-doctor.json --stack node --emit-preflight gates.preflight.json
python env_doctor.py --config env-doctor.json --stack node --preflight ../some-project/gates.json --root ../some-project

# before Python exists: the Windows subset, plus export of the trusted root CAs to PEM
powershell -NoProfile -File powershell/env-doctor.ps1
powershell -NoProfile -File powershell/env-doctor.ps1 -ExportCaBundle .\ca-bundle.pem
```

### Inputs

| Flag | Meaning |
|---|---|
| `--config` | env-doctor JSON. Copy `env-doctor.example.json`. |
| `--stack` | stack name from `stacks` in the config. Repeatable. The `base` stack is always included. |
| `--target-dir` | folder that must be writable. Defaults to the config's `target_dir`, then the current folder. |
| `--offline` / `--online` | `--offline` is the default. `--online` allows the network checks. |
| `--json` | JSON output instead of text |
| `--preflight` | also run the checks from a `{"preflight": {"checks": [...]}}` file. A failed check counts as a blocker. |
| `--root` | base folder for relative paths in `--preflight` checks |
| `--emit-preflight` | write the selected tools and `required_env` as preflight checks (`commandExists`, `envVarSet`, `pathExists`) |

Config keys: `stacks.<name>[]` (`name`, `alternatives`, `version_args`, `min`, `severity`
`blocker`\|`warn`, `fix`), `min_free_gb`, `expected_autocrlf`, `corporate_ca_required`,
`internal_https_url`, `package_index_urls`, `clock_url`, `max_clock_skew_seconds`, `required_env`.

### Checks

| Id | What | Network |
|---|---|---|
| `tool:<name>` | on PATH (or an alternative, e.g. podman for docker), runs, version >= `min` | no |
| `proxy:*` | `HTTP(S)_PROXY` are valid URLs without embedded credentials; `NO_PROXY` covers localhost | no |
| `ca:<VAR>` | `REQUESTS_CA_BUNDLE`, `SSL_CERT_FILE`, `NODE_EXTRA_CA_CERTS`, `PIP_CERT` and git `http.sslCAInfo` point to existing files | no |
| `ca:verify` | Python `ssl` can verify `internal_https_url` with the configured bundle | `--online` |
| `index:<host/path>` | each package mirror answers a HEAD | `--online` |
| `windows:long-paths` | `LongPathsEnabled` is 1, read through `winreg` on Windows only | no |
| `write:target` | a probe file can be created and removed in the target folder | no |
| `git:autocrlf` | matches `expected_autocrlf` | no |
| `disk:free` | free space >= `min_free_gb` | no |
| `clock` | local clock vs the HTTPS `Date` header of `clock_url`, within `max_clock_skew_seconds` | `--online` |

## Output

```
OK       tool:node                    node 24.16.0
WARN     ca:any                       corporate CA trust required but no CA bundle variable is set
                                      fix: see REMEDIATIONS.md#corporate-ca: ...
SKIP     ca:verify                    offline: would verify TLS to https://<internal-host>.example.com
7 ok, 3 warn, 0 blocker, 9 skip
```

`--json` gives `{"summary": {"ok", "warn", "blocker", "skip"}, "online": false, "findings": [{"id",
"status", "detail", "fix"}]}`.

Exit codes: **0** no blockers (warnings are allowed), **1** at least one blocker, **2** bad config,
an unknown stack, or an empty preflight file (fails closed).

## Notes

- Environment variable **values are never printed**. Proxy URLs are reduced to scheme and host, with
  `<credentials>` in place of any user or password. CA variables report only whether the file exists.
- Tools are run by their resolved full path. On Windows `npm` is `npm.cmd`, which `CreateProcess`
  cannot start by its bare name. Running a shim by bare name is a classic false "not installed".
- A network failure during `ca:verify` is a **warning**. Only an actual certificate verification
  failure is a blocker, because "unreachable" and "untrusted" have different fixes.
- `--emit-preflight` writes `commandExists` for the tool's primary `name`. If you rely on an
  alternative (`python3`, `podman`), edit the emitted check.
- `REMEDIATIONS.md` has the full fix for each finding, with anchors that the report links to.
- What was verified here: the Python checks were run on Windows against the real registry, git and
  disk. The network paths were tested only through an injected opener, never against a live host.
  `powershell/env-doctor.ps1` was run on Windows PowerShell 5.1, and the PEM it exported loaded into
  Python `ssl`. Machines with a restrictive execution policy may need
  `-ExecutionPolicy Bypass` for a local script, if policy allows it.
