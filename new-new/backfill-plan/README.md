# Backfill Plan

Split a backfill into chunks, run one command per chunk resumably, and plan partition retention.

**Technology:** Python 3.9+ (standard library only); presets call the `aws` / `databricks` CLIs

## Why

Answers *"how do I reload two years of history without babysitting it, and resume exactly where it
stopped when one chunk fails at 3am?"*

A backfill run as one giant statement either finishes or leaves you guessing. Cut into chunks, each
chunk is small enough to retry, and a ledger file says which are done, so a re-run skips them. The
command runs as an argv list with no shell, so a chunk boundary can never become a command. Pair it
with an idempotent load (`../load-patterns/`) so a chunk that half-ran and is re-run converges.

Retention is the same problem the other way round: list what is older than N days, review it, and
only then print the drop statements.

## Usage

```bash
# 1. plan: one chunk per ISO week (end dates are exclusive, so chunks never overlap)
python backfill_plan.py plan --start 2026-01-01 --end 2026-03-31 --grain week --ledger backfill/ledger.json
python backfill_plan.py plan --key-start 1 --key-end 500000 --keys-per-chunk 25000 --ledger backfill/keys.json

# 2. look before you run
python backfill_plan.py run --ledger backfill/ledger.json --preset backfill-plan.example.json --dry-run

# 3. run with 4 workers, 2 retries, exponential backoff 5s, 10s, ...
python backfill_plan.py run --ledger backfill/ledger.json \
    --cmd '["python", "load.py", "--from", "{start}", "--to", "{end}"]' --workers 4 --retries 2 --backoff 5

# 4. it died / a chunk failed: run the same command again, done chunks are skipped
python backfill_plan.py status --ledger backfill/ledger.json
python backfill_plan.py run --ledger backfill/ledger.json --preset backfill-plan.example.json --only-failed

# retention: preview, then print the drop statements for review
python backfill_plan.py retention --partitions partitions.txt --days 400
python backfill_plan.py retention --partitions partitions.txt --days 400 --apply \
    --drop-template "ALTER TABLE <schema>.<table> DROP IF EXISTS PARTITION (dt='{date}');" --out drops.sql
```

### Inputs

| Flag | Meaning |
|---|---|
| `plan --start/--end --grain` | inclusive date range cut by `day`, `week` (ISO, Monday boundaries) or `month` |
| `plan --key-start/--key-end --keys-per-chunk` | integer key range cut into N keys per chunk |
| `run --cmd` | JSON argv list (or a string, split with `shlex`). `{start}`, `{end}`, `{chunk_id}` are replaced inside each element |
| `run --preset` | JSON file with a `cmd` list: `backfill-plan.example.json`, `aws/*.preset.json`, `databricks/*.preset.json` |
| `run --workers` | bounded parallelism (default 1). Keep it at or below what the target can absorb |
| `run --retries --backoff --timeout` | per chunk: retries (default 2), base backoff seconds doubled per attempt, timeout seconds |
| `run --only-failed` | re-run only chunks marked `failed` |
| `status --strict` | also exit 1 when any chunk is not `done` |
| `retention --partitions --days [--today]` | text file, one partition per line containing `YYYY-MM-DD`, `YYYY/MM/DD` or `YYYYMMDD` |
| `retention --apply --drop-template [--out]` | print statements with `{partition}` (the line) and `{date}` (parsed date) |

### Vendor presets

| File | What it runs | Status |
|---|---|---|
| `aws/athena_insert.preset.json` + `aws/athena_wait.py` | one Athena `INSERT INTO ... WHERE dt >= {start} AND dt < {end}` per chunk, waiting for `SUCCEEDED` | **not executed** here |
| `aws/glue_job_run.preset.json` | `aws glue start-job-run --arguments {"--start": ...}` (asynchronous; see notes) | **not executed** here |
| `databricks/run_now.preset.json` | `databricks jobs run-now <job-id> --json {"job_parameters": ...}` (waits by default) | **not executed** here |

## Output

The ledger JSON, rewritten atomically (temp file + rename) after every state change:

```json
{"kind": "date", "grain": "week", "end_is_exclusive": true,
 "chunks": [{"id": "c01", "start": "2026-01-01", "end": "2026-01-05", "status": "done",
             "attempts": 2, "last_rc": 0, "started_at": "...", "finished_at": "..."}]}
```

`run` prints `done` / `FAILED` per chunk. `status` prints counts and each failed chunk with the tail of
its stderr. Exit codes: 0 clean, 1 a chunk failed / partitions expired, 2 bad input.

## Notes

- A chunk left `running` (the process was killed) is re-run next time. That is why the load itself
  must be idempotent: delete-then-insert the chunk's window, or merge.
- `plan` refuses to overwrite an existing ledger without `--force`: the ledger is the progress.
- A command that uses neither `{start}` nor `{end}` is rejected: every chunk would do the same thing.
- Asynchronous CLIs (`aws glue start-job-run`, `aws athena start-query-execution`) return 0 when the
  work is *accepted*. Wrap them in a wait (as `aws/athena_wait.py` does) or the ledger will say
  `done` for work that later failed.
- `retention` never executes anything. Lines without a recognisable date are kept and counted.
