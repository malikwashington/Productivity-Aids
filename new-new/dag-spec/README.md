# DAG Spec

Write a pipeline once as JSON, validate it, then export it to whatever scheduler the client runs, or
run it locally today.

**Technology:** Python 3.9+ (standard library only); exports target Airflow, AWS Step Functions /
Glue workflows, Databricks Jobs and cron

## Why

Answers *"is this pipeline well-formed, and can I stand it up on this client's scheduler by this
afternoon?"*

Every scheduler has its own DAG dialect, and the first week of a new project often goes on
re-learning one. Here the pipeline (tasks, dependencies, schedule, retries, timeouts, owner role,
SLA) is one JSON file. It is validated once, for the mistakes that fail late: a cycle, a dependency
spelled wrong, a task that can never run because something upstream can't, a task nobody owns. Then
it is rendered for the target. Until a scheduler is approved, `cron/run_dag.py` runs the same spec
on any box with Python.

## Usage

```bash
python dag_spec.py validate --spec dag-spec.example.json
python dag_spec.py render mermaid --spec dag-spec.example.json --out docs/dag.mmd
python dag_spec.py render lineage --spec dag-spec.example.json --out lineage_in/
#   then: python "Lineage/lineage graph/build_lineage.py" build --in lineage_in --out lineage_out

python dag_spec.py export airflow    --spec dag.json --out airflow_dags/nightly_orders.py
python dag_spec.py export aws-sfn    --spec dag.json --out deploy/nightly_orders.asl.json
python dag_spec.py export aws-glue   --spec dag.json --out deploy/nightly_orders.glue.json
python dag_spec.py export databricks --spec dag.json --out deploy/nightly_orders.job.json
python dag_spec.py export cron       --spec dag.json --project-dir /opt/<project>

# run it now: topological order, 2 at a time, resumable, single-instance
python cron/run_dag.py --spec dag.json --ds 2026-12-18 --workers 2 \
    --state runs/state.json --lock runs/dag.lock --run-dir runs
```

### Inputs

The spec (copy `dag-spec.example.json`):

| Key | Meaning |
|---|---|
| `name` | DAG id, `[A-Za-z][A-Za-z0-9_-]*` |
| `schedule` | 5-field cron, or `null` for on demand. Converted to AWS `cron(...)` and Quartz for Databricks |
| `timezone`, `start_date` | used by cron (`CRON_TZ`), Databricks and Airflow |
| `owner_role` | default owner for every task (a role, never a person) |
| `sla_minutes` | expected run time; see the table below for how each target uses it |
| `defaults` | `retries`, `retry_delay_seconds`, `timeout_seconds` for every task |
| `tasks[]` | `id`, `cmd` (argv list; `{ds}` = run date), `depends_on`, optional `owner`, `retries`, `retry_delay_seconds`, `timeout_seconds`, `reads`/`writes` (table ids for lineage), `glue_job`, `glue_arguments`, `databricks` (overrides the task body) |

`validate` checks: name and schedule shape, duplicate ids, cmd is a string list, non-negative
integer retries/timeouts, unknown dependencies, self-dependencies, cycles (printed as a path),
**unreachable** tasks (downstream of any of those), missing owners. Warnings: no `owner_role`, no
SLA, isolated tasks.

`run_dag.py` flags: `--ds`, `--workers`, `--state` (skip tasks that already succeeded), `--lock`
(exclusive lock file, works where `flock` does not), `--only a,b`, `--dry-run`, `--run-dir`.

## Output

| Target | Produces | Executed here? |
|---|---|---|
| `render mermaid` | `graph TD` text | yes |
| `render lineage` | `nodes.csv` + `edges.csv` for `Lineage/lineage graph/build_lineage.py`: `wf:<dag>` workflow, `job:<dag>.<task>` jobs, tables; edges `contains`, `triggers`, `reads`, `writes` | yes (the test feeds them to the builder when the repo has it) |
| `airflow/` | DAG file, `BashOperator` only, `retries`, `retry_delay`, `execution_timeout`, `{ds}` mapped to the `ds` macro | **not executed** (compiled for syntax only; Airflow is not installed) |
| `aws/` `aws-sfn` | Step Functions ASL: one Parallel state per topological level, Glue `startJobRun.sync` tasks with Retry and TimeoutSeconds | **not executed** (JSON and state links checked) |
| `aws/` `aws-glue` | Glue workflow + one SCHEDULED/ON_DEMAND start trigger + one CONDITIONAL (AND of SUCCEEDED) trigger per downstream task | **not executed** (JSON checked) |
| `databricks/` | Jobs API 2.1 JSON: `task_key`/`depends_on`, retries, timeouts, Quartz schedule, duration health rule for the SLA | **not executed** (JSON checked) |
| `cron/` | crontab lines with `flock -n` and `CRON_TZ`, calling `cron/run_dag.py` | crontab **not installed**; `run_dag.py` **is** executed by the tests |

`run_dag.py` writes a run record (`<dag>_<ds>_<timestamp>.json`) with status, attempts, rc, seconds
and stderr tail per task. A failed task's downstream tasks are `upstream_failed` and never start.

Exit codes: `dag_spec.py` 0 clean, 1 validation errors (render/export refuse an invalid spec), 2 bad
input. `run_dag.py` 0 all succeeded, 1 a task failed or the lock is held, 2 bad spec.

## Notes

- **SLA mapping differs per target.** Airflow: recorded in `doc_md` only (Airflow 3 removed task
  SLAs). Step Functions: in the Comment; alarm on the `ExecutionTime` metric. Databricks: a
  `RUN_DURATION_SECONDS` health rule plus a duration-warning notification. Cron: a comment.
- **Step Functions is conservative**: a task waits for its whole previous level, not only its own
  dependencies. Correct, sometimes slower. Hand-tune the ASL if a level holds one very slow task.
- **Glue retries live on the job** (`MaxRetries`, see `Utilities/glue-job-scaffold/deploy_glue_jobs.py`),
  not on triggers; the trigger action carries only `Timeout` in minutes. Glue passes no run date to
  jobs automatically.
- A day-of-week schedule is shifted to AWS/Quartz numbering (Sunday = 1). A schedule that sets both
  day-of-month and day-of-week is rejected for those targets.
- The double-brace scheduler macros are built at run time, so the files are safe to copy with
  `project-forge`'s strict `{{var}}` rendering.
- `run_dag.py` runs argv lists without a shell. `--lock` removes its lock on exit; a lock left by a
  killed run must be deleted by hand, after checking that nothing is still running.
