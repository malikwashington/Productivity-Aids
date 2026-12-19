# Change window: Azure DevOps

How `change-window.json` maps onto Azure DevOps Environments, and where the script still has to run.

**Technology:** Azure Pipelines (YAML), Environments, the "Business Hours" check

## Why

Azure DevOps already has a native gate for allowed windows: the **Business Hours** check on an
Environment. Use it, because a check on the Environment can't be bypassed by editing the pipeline. It
cannot express dated freezes, overrides or a "next opening" message, so `change_window.py` runs as the
first step of the deployment job and covers what the check can't.

## Usage

**1. Windows go to Business Hours.** Open *Pipelines > Environments > prod > Approvals and checks > + >
Business Hours*.

| change-window.json | Business Hours check |
|---|---|
| `environments.prod.timezone` | Time zone. ADO uses Windows zone names, for example `Central Standard Time` for `America/Chicago` |
| `windows[].days` | Days |
| `windows[].start` / `end` | Start time / End time |
| a window that crosses midnight, or several windows | not supported in a single check. Add one check per window, or rely on the script step |

**2. Freezes and overrides go to the script.** It runs inside the deployment job:

```yaml
- deployment: deploy_prod
  environment: prod            # Business Hours (+ approvals) evaluated here
  timeoutInMinutes: 30
  strategy:
    runOnce:
      deploy:
        steps:
          - checkout: self
          - script: |
              set -- --config change-window.json --env prod
              if [ -n "$OVERRIDE_TICKET" ]; then
                set -- "$@" --override-ticket "$OVERRIDE_TICKET" --by "$OVERRIDE_BY" \
                  --overrides-log "$(Agent.TempDirectory)/overrides.jsonl"
              fi
              python tools/change-window/change_window.py check "$@"
            displayName: Change freeze gate
            env:
              OVERRIDE_TICKET: $(overrideTicket)    # queue-time variables, empty by default
              OVERRIDE_BY: $(overrideBy)
```

### Inputs

`change-window.json`, plus the queue-time variables `overrideTicket` / `overrideBy`, which are set only
for an emergency.

## Output

The Business Hours check makes the stage wait, up to the check timeout, until the window opens. The
script step fails the job inside a freeze and prints the next opening. When an override is used, it
appends to `overrides.jsonl`. Publish that file as a pipeline artifact to keep the record.

## Notes

- **Not executed here.** There was no Azure DevOps organisation in the authoring environment. The check
  names and fields follow the documented UI.
- An alternative for freezes is a second check of type *Invoke REST API* or *Azure Function* that wraps
  `change_window.py`. That makes the freeze non-bypassable too, but you then have to host it.
- Keep `change-window.json` in a repo whose changes need review. Otherwise the freeze calendar is only as
  strong as the least-reviewed commit.
