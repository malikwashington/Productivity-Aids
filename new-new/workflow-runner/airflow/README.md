# workflow-runner -> Apache Airflow DAG

`python workflow_runner.py export --workflow wf.json --target airflow --out dags/<name>.py`

**Generated, NOT executed.** Uses only `BashOperator`, so it needs no provider packages.

| workflow-runner | Airflow |
|---|---|
| cmd | `BashOperator` with the shlex-quoted argv |
| python | `BashOperator` running `python -c` with the step args as JSON |
| approval | `BashOperator` gate `test -f <approvals-dir>/<step>.approved`, retried every 300 s until the step timeout; exhausting retries fails the task (rejected, never approved) |
| branch | placeholder task; translate to `BranchPythonOperator` by hand |
| llm | placeholder command |
| needs | `a >> b` |
| retry / timeout | `retries`, `retry_delay`, `execution_timeout` |

`{{params.x}}` templates in argv are emitted literally: map them to Airflow `params`/Jinja by hand.
`on_fail: continue` has no direct mapping; set `trigger_rule="all_done"` on dependents if you need it.
