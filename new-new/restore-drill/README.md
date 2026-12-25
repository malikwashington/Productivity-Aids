# Restore Drill

Run backup restore drills into a scratch target in the same tenant and env, time them against RPO and RTO, and keep the results in a sha256-chained log.

**Technology:** Python 3.9+ (standard library only); vendor presets call the `aws` / `az` / `gcloud` CLIs

## Why

Answers *"if we had to restore today, would it work, and how long would it take?"*

Every backup policy says "daily, 35 days retention". Almost none can say when it was last restored,
how long the restore took, or how much data the copy was missing. That gap only shows up during
the incident. A drill is a restore you do on purpose, on a calm day, against an objective, and
write down. This tool makes that cheap enough to run monthly, and makes the record hard to fake:
every result is chained to the one before it by sha256.

Guardrails:

- The **target is scratch, in the same tenant and env as the source**. Otherwise the plan exits 2. A
  drill never copies data across a tenant or environment boundary.
- The target **never restores over the source**: the same name is refused.
- **Preview by default.** Nothing runs without `--apply`. Cleanup runs only with `--cleanup`.

## Usage

```bash
python restore_drill.py run --plan drill.json                          # preview every rendered command
python restore_drill.py run --plan drill.json --apply                  # run, time, verify, log
python restore_drill.py run --plan drill.json --apply --cleanup        # ...and delete the drill target
python restore_drill.py report --log drills.jsonl --out drills.md      # summary for the evidence pack
python restore_drill.py verify-log --log drills.jsonl                  # chain intact?
```

### Inputs

`restore-drill.example.json`:

| Key | Meaning |
|---|---|
| `drill_id` | stable id, so the report can show the latest result per drill |
| `source`, `target` | `{name, tenant, env}`. The target also needs `scratch: true` |
| `objectives` | `rpo_minutes`, `rto_minutes` |
| `restore_point` | ISO-8601 UTC, or `latest`. It is the reference point for measured data loss |
| `preset`, `params` | `aws/rds-pitr`, `aws/s3-version-restore`, `aws/backup-restore-job`, `azure/sql-pitr`, `azure/blob-soft-delete`, `gcp/cloudsql-clone`, `gcp/gcs-version-restore`. Each preset lists the `params` it needs; its steps run before the plan's own |
| `steps[]` | `{name, argv, timeout_s, capture: {var, json_key}, until: {stdout_equals, fail_stdout, interval_s, max_s}}` |
| `verify[]` | `row_counts`: `source_argv` and `target_argv` print `table count` lines; `tolerance` (rows) or `tolerance_pct` allowed. `command`: `argv` + `expect_exit`, e.g. the `reference-compare` module's `reference_compare.py` (`reports/reference-compare/` in this repo) for report parity. A relative path in `argv` is relative to the folder you run the drill from, not to the plan file: the example's `../../reports/...` assumes you run it from this module's folder |
| `rpo_probe` | `argv` that prints the newest committed timestamp in the restored copy |
| `cleanup[]` | steps run only with `--cleanup` |

Commands are argv lists, run **without a shell**. `{{placeholders}}` are filled from `params`, from
earlier `capture`s, and from builtins (`source`, `target`, `tenant`, `env`, `restore_point`,
`drill_date`, `drill_id`). An unknown placeholder is an error. Values after `--password`-style flags,
and `password=`/`token=` inline values, are shown and logged as `***`.

## Output

```
restore to point in time     rc=0     300.0s
wait until available         rc=0    1815.0s
verify row counts vs source  pass
verify report parity         pass
RTO 36.25 min (objective 120)  RPO 8.0 min (objective 15)
verdict: PASS  {'steps': True, 'verify': True, 'rto': True, 'rpo': True}
logged as #7 in drills.jsonl (sha256 3f9a0c...)
```

**RTO** is measured from the start of the first restore step to the end of verification.
**Data loss** is the restore point (or the drill start, for `latest`) minus the newest data in the
copy. A drill passes only if:

- every step succeeded;
- every verification passed;
- RTO is within its objective;
- RPO was **measured** and is within its objective. An unmeasured RPO is a fail, not a pass.

Each `drills.jsonl` record holds the rendered (redacted) argv, rc, attempts and seconds per step, a
stdout sha256 (never the output itself), verification details, `seq`, `prev_sha256` and `sha256`. If a
record is edited, deleted or reordered, `verify-log` and `report` say so.

`DR-RUNBOOK.md` is the human side: roles, decision tree, communication drafts (a human sends them),
and failback. It carries `last_updated` front matter.

Exit codes: 0 pass (or the preview is fine, or the log is intact), 1 drill failed or chain broken, 2 bad plan.

## Notes

- **No vendor command was executed while building this.** Every test uses an injected fake runner and
  clock. The preset argv were written from the CLI references and have not been run. Run each preset once in a
  sandbox, read the preview first, and adjust flags for your CLI version.
- Row counts against a live source drift away from the restore point. Use `tolerance_pct`, or compare
  against counts captured at the restore point.
- `azure/blob-soft-delete` exercises the soft-delete mechanism on a canary blob in a scratch container.
  Undelete restores in place, so it must never point at live data.
- The hash chain shows tampering; it does not prevent it. Commit `drills.jsonl`, or ship it to
  write-once storage, so an attacker would have to rewrite history in two places.
