# Change window: GitLab

How `change-window.json` maps onto GitLab **Deploy Freezes**, and the job snippet that covers the rest.

**Technology:** GitLab CI/CD, Deploy freezes (`$CI_DEPLOY_FREEZE`)

## Why

GitLab Deploy Freezes (*Settings > CI/CD > Deploy freezes*) are cron pairs plus a timezone. While one is
active, GitLab sets `$CI_DEPLOY_FREEZE` in every pipeline. They fit **recurring** freezes well. They can't
express a one-off dated freeze without recurring it every year, and they have no override record and no
per-environment windows. The script covers those gaps.

## Usage

**1. Generate the freeze periods** from the config. Review each one before you enter it:

```bash
python ../change_window.py gitlab-freezes --config change-window.json --env prod
# [{"freeze_start": "0 0 19 12 *", "freeze_end": "0 0 4 1 *", "cron_timezone": "America/Chicago", "_name": "year-end"}]
```

Enter each pair in the UI, or through the Freeze Periods API with your approved API client:
`POST /projects/:id/freeze_periods` with `freeze_start`, `freeze_end`, `cron_timezone`.

**2. Gate the deploy job** using both the native freeze and the script:

```yaml
deploy-prod:
  stage: deploy
  image: registry.example.com/base/python:3.12-slim@sha256:__PIN_DIGEST__
  environment: production
  timeout: 30 minutes
  rules:
    - if: $CI_DEPLOY_FREEZE != null && $OVERRIDE_TICKET == null
      when: never                       # native freeze active, no override requested
    - if: $CI_COMMIT_TAG
  script:
    - |
      set -- --config change-window.json --env prod
      if [ -n "$OVERRIDE_TICKET" ]; then
        set -- "$@" --override-ticket "$OVERRIDE_TICKET" --by "$GITLAB_USER_LOGIN" --overrides-log overrides.jsonl
      fi
      python tools/change-window/change_window.py check "$@"
    - ./deploy.sh
  artifacts:
    when: always
    paths: [overrides.jsonl]
    expire_in: 1 year
```

### Inputs

| change-window.json | GitLab |
|---|---|
| `freezes[]` with `start`/`end` | `freeze_start` / `freeze_end` cron (minute hour day month *), recurring **yearly** |
| `environments.<env>.timezone` | `cron_timezone` (IANA name) |
| `windows[]` | no native equivalent. The script enforces them |
| `allow_override: false` | no native equivalent. The script refuses the override |

## Output

`$CI_DEPLOY_FREEZE` drops the job while a native freeze is active. Otherwise the script exits 1 when the
env is frozen or closed, and prints the next opening. An override is set by the `OVERRIDE_TICKET`
pipeline variable, attributed to `$GITLAB_USER_LOGIN`, and kept as a job artifact.

## Notes

- **Not executed here.** There was no GitLab instance in the authoring environment.
- A dated freeze turned into cron recurs every year. Delete it from GitLab after it ends, or keep it
  only in `change-window.json`.
- Protect the `production` environment and restrict who may set `OVERRIDE_TICKET` (protected variables
  and manual jobs), so an override is an approved act and not a free text box.
