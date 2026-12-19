"""export_databricks.py - render a dag-spec JSON as a Databricks Jobs API 2.1 job definition.

Answers "what does this DAG look like as one multi-task Databricks job?".

NOT EXECUTED here: the tests check the JSON is well-formed and that depends_on matches the spec.
Deploy with:  databricks jobs create --json @dag.databricks.json   (or reset, for an existing job id)

Mapping:
    task id        -> task_key;  depends_on -> depends_on [{task_key}]
    retries        -> max_retries; retry_delay_seconds -> min_retry_interval_millis
    timeout        -> timeout_seconds
    schedule       -> quartz_cron_expression (seconds field 0; day-of-week shifted to Quartz 1-7)
    sla_minutes    -> health rule RUN_DURATION_SECONDS GREATER_THAN, which fires the
                      on_duration_warning_threshold_exceeded notification
    cmd            -> spark_python_task when cmd[0] is python/python3 (python_file = cmd[1]),
                      otherwise a placeholder python_file. A task's "databricks" object overrides
                      everything (use it for notebook_task, sql_task, environment_key ...).
    "{ds}"         -> the job.start_time.iso_date dynamic value reference
Called by dag_spec.py: export(spec, ds) -> dict.
"""

DS_REF = "{" * 2 + "job.start_time.iso_date" + "}" * 2   # in pieces: no literal double braces in this file


def _task_body(task):
    cmd = [a.replace("{ds}", DS_REF) for a in task["cmd"]]
    if cmd[0] in ("python", "python3") and len(cmd) > 1:
        body = {"spark_python_task": {"python_file": cmd[1], "parameters": cmd[2:]}}
    else:
        body = {"spark_python_task": {"python_file": f"<workspace-path>/{task['id']}.py", "parameters": cmd}}
    body["job_cluster_key"] = "main"
    return body


def export(spec, ds):
    byid = ds.tasks_by_id(spec)
    tasks = []
    for tid in ds.topo_order(spec):
        t = byid[tid]
        entry = {"task_key": tid,
                 "depends_on": [{"task_key": d} for d in t.get("depends_on") or []],
                 "max_retries": ds.task_setting(spec, t, "retries"),
                 "min_retry_interval_millis": ds.task_setting(spec, t, "retry_delay_seconds") * 1000,
                 "retry_on_timeout": False,
                 "timeout_seconds": ds.task_setting(spec, t, "timeout_seconds")}
        entry.update(_task_body(t))
        entry.update(t.get("databricks") or {})
        tasks.append(entry)
    job = {"name": spec["name"],
           "description": spec.get("description", ""),
           "tags": {"owner_role": str(spec.get("owner_role", "")), "generated_by": "dag-spec"},
           "max_concurrent_runs": 1,
           "job_clusters": [{"job_cluster_key": "main", "new_cluster": {
               "spark_version": "<spark-version>", "node_type_id": "<node-type>", "num_workers": 1}}],
           "tasks": tasks}
    if spec.get("schedule"):
        job["schedule"] = {"quartz_cron_expression": ds.cron_to_quartz(spec["schedule"]),
                           "timezone_id": spec.get("timezone", "UTC"), "pause_status": "UNPAUSED"}
    if spec.get("sla_minutes"):
        job["health"] = {"rules": [{"metric": "RUN_DURATION_SECONDS", "op": "GREATER_THAN",
                                    "value": int(spec["sla_minutes"]) * 60}]}
        job["email_notifications"] = {"on_duration_warning_threshold_exceeded": ["<alerts@example.com>"],
                                      "on_failure": ["<alerts@example.com>"]}
    return job
