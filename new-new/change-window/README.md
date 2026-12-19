# Change Window

Gate a deployment on freeze periods and allowed change windows for each environment. When it says no,
it also says when the next opening is.

**Technology:** Python 3.9+ standard library (`zoneinfo`, with a fixed-offset fallback when tzdata is missing)

## Why

Answers *"are we allowed to deploy to this environment right now, and if not, when?"*. Change
calendars usually live in a wiki and in people's heads, and the pipeline knows nothing about them. The
first sign of a freeze is then a change board asking why prod changed on the last day of the year.

This tool keeps the calendar as reviewed config. The pipeline stops by itself. An emergency still goes
through, but only with a ticket and a name, and it leaves an audit line.

## Usage

```bash
python change_window.py check --config change-window.json --env prod             # now
python change_window.py check --config change-window.json --env prod --at 2026-12-22T10:00
python change_window.py check --config change-window.json --env prod --json       # for pipelines

# emergency: needs both a ticket and who approved it; appended to overrides.jsonl
python change_window.py check --config change-window.json --env prod \
  --override-ticket CHG-1234 --by incident-commander --reason "sev1 rollback"

python change_window.py list --config change-window.json --days 90 [--env prod]    # upcoming freezes
python change_window.py gitlab-freezes --config change-window.json --env prod      # GitLab Deploy Freezes JSON
```

### Inputs

Copy `change-window.example.json`.

| Key | Meaning |
|---|---|
| `default_timezone` | IANA name used where none is given (default `UTC`) |
| `fallback_utc_offsets` | `{"America/Chicago": "-06:00"}`. Used when `zoneinfo` cannot load the zone, which is common on Windows without the `tzdata` package. It applies **no DST**, and a warning is printed |
| `environments.<env>.timezone` | the zone the windows are written in |
| `environments.<env>.windows` | `[{days: [Mon..Sun], start: "HH:MM", end: "HH:MM"}]`. `end` is exclusive, `"24:00"` is allowed, and `end <= start` crosses midnight (for example Sat 22:00 to Sun 04:00). **No `windows` key means always open**, apart from freezes |
| `freezes[]` | `{name, start, end, envs: [...] or "*", timezone, allow_override, reason}`. A naive ISO time is read in the freeze's `timezone` |
| `allow_override: false` | a hard freeze. Overrides are refused (exit 1) |
| `override_ticket_pattern` | regex the ticket must match, for example `^(CHG\|INC)-\d+$` |
| `overrides_log` | default `overrides.jsonl` beside the config. `--overrides-log` overrides it |
| `--at` | instant to evaluate. A naive value is read in the env's timezone, and `Z` / offsets are honoured |
| `--tz-fallback` / `CHANGE_WINDOW_TZ_FALLBACK=1` | force the fixed offsets, to test what a host without tzdata does |

## Output

```
OPEN  prod at Wed 2026-12-16 10:00 CST (2026-12-16T16:00Z); closes Wed 2026-12-16 15:00 CST (2026-12-16T21:00Z)
FROZEN  prod: year-end until Mon 2027-01-04 00:00 CST (2027-01-04T06:00Z)
  next opening: Tue 2027-01-05 09:00 CST (2027-01-05T15:00Z)
CLOSED  prod: outside the allowed change windows at Fri 2027-01-08 10:00 CST (2027-01-08T16:00Z)
  next opening: Sat 2027-01-09 22:00 CST (2027-01-10T04:00Z)
```

"Next opening" is the first instant, within 400 days, that is both outside every freeze and inside a
window. An accepted override appends one JSON line to the log, with these fields: `logged_at`,
`evaluated_at`, `env`, `blocked_by`, `ticket`, `by`, `reason`, and `ci_run` (from the GitHub, Azure or
GitLab run id).

Exit codes: 0 open or overridden, 1 frozen / closed / override refused, 2 bad input or config. Missing
`--by`, a ticket that fails the pattern, or an unknown env all count as bad input.

## Notes

- **Vendor material, not executed here:**
  - `github-actions/change-window-gate.yml` is a reusable `workflow_call` gate. Inputs reach the
    script through `env:`, and the override record is uploaded as an artifact.
  - `azure-devops/README.md` maps windows to the Environment **Business Hours** check and runs the
    script for freezes and overrides.
  - `gitlab/README.md` maps freezes to **Deploy Freezes** (`$CI_DEPLOY_FREEZE`) and covers the rest with
    a script job.

  The GitHub workflow contains `${{ }}` expressions, so it is not in `contributes`. Copy it by hand.
- Fixed-offset fallback is right for half the year in a DST zone. Install `tzdata` on build agents where
  you can, and treat the warning as a defect.
- Overrides are logged only when they were needed. An override passed while the window is open is
  ignored and not logged.
- Tests: `python -m unittest discover -s tests` runs 13 tests. They use UTC and fixed offsets, so they
  pass without tzdata. One DST test runs only when tzdata is present.
