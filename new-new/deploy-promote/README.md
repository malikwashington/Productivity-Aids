# Deploy Promote

Build once, promote by digest: the artifact that reaches prod is byte-for-byte the one that passed
in the environment before it.

**Technology:** Python 3.9+ (standard library only); GitHub Actions, Azure DevOps, GitLab CI and
Jenkins wrappers

## Why

Answers *"is the thing going to prod the thing that passed in test?"*. Rebuilding per environment
means the prod build was never tested; tags such as `:latest` or `:1.4` can be moved after the fact.
A sha256 digest cannot. This tool makes the digest the only identity an artifact has, and refuses a
promotion unless that exact digest was recorded **healthy** in the required predecessor environment.

Every attempt, healthy or not, is appended to `ledger.jsonl`, so "what is deployed where, since
when, by whom, and what happened last time" is a file read, not an investigation. A failed smoke
test rolls back automatically to the environment's last healthy digest, and both events are
recorded.

## Usage

```bash
# will this promotion be allowed? (runs only the read-only checks)
python deploy_promote.py plan  --config promote.json --artifact sha256:<64-hex> --to test --approved-by reviewer-1

# preview, then deploy for real
python deploy_promote.py apply --config promote.json --artifact <64-hex> --to test --approved-by reviewer-1
python deploy_promote.py apply --config promote.json --artifact <64-hex> --to test --approved-by reviewer-1 \
    --version 1.4.0 --commit <sha> --change-ref CHG-0001 --apply

# what is deployed where
python deploy_promote.py status --config promote.json          # Markdown table
python deploy_promote.py status --config promote.json --json

# return an env to its previous healthy digest (or a named one)
python deploy_promote.py rollback --config promote.json --env prod --apply
python deploy_promote.py rollback --config promote.json --env prod --to <64-hex> --apply
```

### Inputs

| Flag / key | Meaning |
|---|---|
| `--config` | promote JSON: copy `promote.example.json`. Relative paths resolve beside it. |
| `envs[]` | ordered environments. `predecessor` must be declared earlier; `null` marks the entry env. |
| `envs[].approvals_required` | distinct approvers needed. The deployer (`--who`) never counts as their own approver. |
| `envs[].checks[]` | preflight gates: `{"name", "path_exists": "<path>"}` or `{"name", "command": [argv]}` (must exit 0). |
| `deploy`, `smoke` | argv lists (never shell strings) with `{digest}`, `{env}`, `{version}` placeholders. Run with `shell=False`. |
| `ledger`, `lock`, `evidence_ledger` | file paths (defaults `ledger.jsonl`, `.promote.lock`, `evidence.jsonl`). |
| `timeout_seconds` | per command (default 900). |
| `tenant`, `artifact_name` | copied into the evidence record. |
| `hooks.change_window` | `"required"` (default) or `"optional"`. Required fails closed: see the hook table below. |
| `hooks.change_window_args` | list of strings passed to `../change-window`. Relative paths after `--config` and `--overrides-log` resolve beside the promote config (not the change-window folder). The example points at `../change-window/change-window.example.json`, which is right inside this kit; in an installed repo (`deploy/promote.json`, `change-window.json` at the root) set it to `../change-window.json`. Must contain `--config` when `change_window` is `required`, else `apply --apply` (with hooks) exits 2; `plan`, `status`, `rollback` and `--no-hooks` do not check it. |
| `--artifact` | 64 hex characters, optional `sha256:` prefix; case-insensitive. Anything else is exit 2. |
| `--approved-by` | `NAME` or `NAME@<ISO-8601 with timezone>`, repeatable. The time may carry any offset; it is recorded as `approved_at` in UTC (`YYYY-MM-DDTHH:MM:SSZ`). |
| `--who` | deployer; defaults to `$PROMOTE_WHO`, then the OS user. |
| `--no-hooks` | skip the sibling hooks. |

## Output

- `plan` prints one line per gate (`predecessor`, `approvals`, each `check:<name>`) and `ALLOWED`
  or `REFUSED`.
- `apply` without `--apply` prints the gates and the exact argv it would run. With `--apply`:
  change-window hook, take the lock (`O_EXCL`; refuse if held), deploy, smoke, append to the
  ledger, release the lock, evidence hook.
- `ledger.jsonl`, one JSON object per line:
  `{env, digest, version, who, when, action: deploy|rollback, result, detail, ledger_version}`
  where `result` is `healthy`, `deploy_failed`, `smoke_failed` or `rollback_failed`.
  After the evidence step `apply --apply` also appends
  `{action: evidence, evidence: recorded|incomplete|skipped (--no-hooks), for_env, digest, version, who, when,
  ledger_version}`. It has no `env` or `result`, so `status`, rollback and the predecessor gate ignore it.
- `status` shows, per env, the latest entry and the last healthy digest.

Exit codes: 0 allowed / deployed healthy with evidence recorded (or `--no-hooks`), 1 refused, failed or rolled back,
2 bad input or config, 3 deployed healthy but the evidence record is incomplete.

### Optional sibling hooks

| Sibling | When | Behaviour |
|---|---|---|
| `../change-window/change_window.py check --env <env>` | before the lock | exit 0 proceeds, exit 1 refuses. Any other exit, or a missing script, refuses with `REFUSED: change-window check could not decide (<reason>)` unless `hooks.change_window` is `"optional"`, which prints one `note:` line and proceeds |
| `../deploy-evidence/deploy_evidence.py record --from-json <tmp> --ledger <evidence_ledger>` | after the deploy | records who, trigger, committer, approvers (`name`, `checked_at` = the gate time, and `approved_at` only for an approver given as `NAME@<time>`), commit, artifact digest, env, tenant, `deployed_at`, `change_ref` |

A missing deploy-evidence sibling prints a note, and a failing evidence record prints a warning. The deploy ledger
entry still stands, but the run ends `release: healthy; evidence: incomplete` with exit 3. `--no-hooks` is
`evidence: skipped (--no-hooks)` and exits 0. Either way the deploy ledger gets a follow-up row (see Output).

A record counts as written only when a line appended to the evidence ledger parses and matches this deploy (who, env,
digest, `deployed_at`, result).

In `--approved-by`, text after the last `@` that is an ISO-8601 time with a timezone (extended or compact) is the
approval time. A time without a timezone, an empty suffix, a mistyped time (only digits, `T`, `Z`, `W`, `:`, `+`, `-`,
`.` or spaces that does not parse) or two times is exit 2. Otherwise the `@` belongs to the name, so an email address
works.

The committer (`--committer`) never counts as an approver, as the deployer does not. Names are what the caller asserts.
The gate stops the same asserted identity, under any spelling the normalization covers (Unicode NFKC, case, format
characters, dashes, whitespace), from counting twice or approving its own change; it does not verify who the caller is.

`PROMOTE_TRIGGER` sets the evidence `trigger` (default `manual`).

## Vendor wrappers (not executed here)

None of the CI files below were executed in the authoring environment; they are written to each
platform's documented syntax and need a dry run in the target before relying on them. Each one
maps the platform's own approval gate onto `--approved-by`, so the two cannot disagree.

| Folder | Approval gate | Serialisation |
|---|---|---|
| `github-actions/promote.yml` | Environment required reviewers; approvals read from the run's `approvals` API | `concurrency: promote-<env>` |
| `azure-devops/azure-pipelines.promote.yml` | Environment approvals and checks; `deployment` job | Environment exclusive lock, `lockBehavior: sequential` |
| `gitlab/.gitlab-ci.promote.yml` | Protected environments, `when: manual` | `resource_group: promote-<env>` |
| `jenkins/Jenkinsfile.promote` | `input` step with `submitter` | `disableConcurrentBuilds()` |

Replace `<fetch-ledger-command>` / `<store-ledger-command>`: CI runners are ephemeral, so the ledger
must live in a protected, append-friendly store (a protected branch, an object-locked bucket, an
artifact feed). The platform's approval list must contain at least `approvals_required` people, or
the gate will refuse.

## Notes

- Health is "this digest has a `healthy` entry in the predecessor env", not "it is the digest
  currently live there". That allows promoting a release while the predecessor has moved on.
- A failed **deploy** command is recorded but not rolled back, because nothing is confirmed to have
  changed. A failed **smoke** rolls back. If there is no earlier healthy digest, a
  `rollback_failed` entry is written and manual recovery is needed.
- A stale lock (crashed run) is never broken automatically. Confirm no deploy is running, then
  delete the lock file; the lock contents show who took it, where and when.
- The ledger is append-only by convention, not by force. For tamper evidence, pair it with
  `../deploy-evidence` (hash-chained) or store it in WORM storage.
- `smoke` can be `../smoke-probe` (see the example config) or any command that exits non-zero on
  failure.
