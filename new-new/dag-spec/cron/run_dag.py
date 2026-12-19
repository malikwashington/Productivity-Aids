#!/usr/bin/env python3
"""run_dag.py - execute a dag-spec DAG locally: topological order, bounded parallelism, retries, timeouts.

Answers "can I run this pipeline today, on this box, before any scheduler is approved?". Yes: every
task's argv runs as a subprocess (no shell) once all its dependencies succeed. A failed task's
downstream tasks are marked upstream_failed and never start. Standalone: standard library only,
does not need dag_spec.py next to it.

Usage:
    python run_dag.py --spec dag.json [--ds 2026-12-18] [--workers 2] [--run-dir runs]
                      [--state state.json] [--lock dag.lock] [--only task1,task2] [--dry-run]

Inputs:
    --spec     the dag-spec JSON (cmd argv, depends_on, retries, retry_delay_seconds, timeout_seconds)
    --ds       run date substituted for "{ds}" in every argv element (default: today, UTC)
    --workers  how many tasks may run at once (default 1)
    --state    resume file: tasks recorded "success" there are skipped; rewritten after each task
    --lock     lock file created exclusively; a second run exits 1 while the first holds it
               (portable stand-in for flock, works on Windows too)
    --only     run just these tasks (their dependencies are assumed done)

Outputs:
    one line per task attempt on stdout; a run record JSON in --run-dir
    (<dag>_<ds>_<timestamp>.json: status, attempts, rc, seconds, stderr tail per task).

Exit codes: 0 every task succeeded, 1 a task failed / lock held, 2 bad spec.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path


def now():
    return dt.datetime.now(dt.timezone.utc)


def load(path):
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    tasks = {t["id"]: t for t in spec["tasks"]}
    for t in tasks.values():
        for d in t.get("depends_on") or []:
            if d not in tasks:
                raise ValueError(f"task {t['id']} depends on unknown task {d}")
    # cycle check: Kahn
    deps = {k: set(v.get("depends_on") or []) for k, v in tasks.items()}
    done = set()
    while len(done) < len(deps):
        ready = [k for k, v in deps.items() if k not in done and v <= done]
        if not ready:
            raise ValueError("the DAG has a cycle; run dag_spec.py validate")
        done.update(ready)
    return spec, tasks


def setting(spec, task, key, default):
    return task.get(key, spec.get("defaults", {}).get(key, default))


def run_task(spec, task, ds_value):
    argv = [a.replace("{ds}", ds_value).replace("{dag}", spec["name"]).replace("{task}", task["id"])
            for a in task["cmd"]]
    retries = setting(spec, task, "retries", 0)
    delay = setting(spec, task, "retry_delay_seconds", 60)
    timeout = setting(spec, task, "timeout_seconds", 3600)
    rec = {"attempts": 0}
    t0 = time.time()
    for attempt in range(retries + 1):
        rec["attempts"] = attempt + 1
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
            rc, tail = p.returncode, (p.stderr or "")[-500:]
            if p.stdout:
                sys.stdout.write("".join(f"    [{task['id']}] {l}\n" for l in p.stdout.splitlines()))
        except subprocess.TimeoutExpired:
            rc, tail = -1, f"timed out after {timeout}s"
        except OSError as e:
            rc, tail = -2, f"could not start: {e}"
        rec.update(rc=rc, stderr_tail=tail.strip())
        if rc == 0:
            break
        if attempt < retries:
            print(f"retry   {task['id']} rc={rc} attempt {attempt + 1}/{retries + 1}", flush=True)
            time.sleep(delay)
    rec["status"] = "success" if rec["rc"] == 0 else "failed"
    rec["seconds"] = round(time.time() - t0, 3)
    return rec


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--ds", default=now().date().isoformat())
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--run-dir")
    ap.add_argument("--state")
    ap.add_argument("--lock")
    ap.add_argument("--only")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    try:
        spec, tasks = load(a.spec)
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"error: bad spec: {e}", file=sys.stderr)
        return 2
    lock_fd = None
    if a.lock:
        try:
            lock_fd = os.open(a.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(lock_fd, str(os.getpid()).encode())
        except FileExistsError:
            print(f"lock {a.lock} is held: another run is in progress (delete it only if it is stale)",
                  file=sys.stderr)
            return 1
    try:
        return execute(a, spec, tasks)
    finally:
        if lock_fd is not None:
            os.close(lock_fd)
            os.remove(a.lock)


def execute(a, spec, tasks):
    state = {}
    if a.state and Path(a.state).exists():
        state = json.loads(Path(a.state).read_text(encoding="utf-8")).get("tasks", {})
    results = {k: dict(v) for k, v in state.items() if v.get("status") == "success"}
    for k in results:
        results[k]["status"] = "success"
        print(f"skip    {k} (success in {a.state})")
    selected = set(tasks) if not a.only else set(a.only.split(","))
    unknown = selected - set(tasks)
    if unknown:
        print(f"error: unknown --only tasks {sorted(unknown)}", file=sys.stderr)
        return 2
    for k in set(tasks) - selected:
        results.setdefault(k, {"status": "success", "note": "not selected (--only); treated as done"})
    deps = {k: set(tasks[k].get("depends_on") or []) for k in tasks}
    started = now()

    def save():
        if a.state:
            Path(a.state).write_text(json.dumps({"dag": spec["name"], "ds": a.ds, "tasks": results}, indent=2),
                                     encoding="utf-8")

    if a.dry_run:
        order, done = [], {k for k, v in results.items() if v["status"] == "success"}
        while True:
            ready = sorted(k for k in tasks if k not in done and deps[k] <= done)
            if not ready:
                break
            order += ready
            done.update(ready)
        for k in order:
            print(f"would run {k}: {' '.join(x.replace('{ds}', a.ds) for x in tasks[k]['cmd'])}")
        return 0

    running = {}
    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
        while True:
            ok = {k for k, v in results.items() if v["status"] == "success"}
            bad = {k for k, v in results.items() if v["status"] != "success"}
            for k in sorted(tasks):
                if k not in results and k not in running and deps[k] & bad:
                    results[k] = {"status": "upstream_failed", "blocked_by": sorted(deps[k] & bad)}
                    print(f"skip    {k} upstream_failed ({', '.join(sorted(deps[k] & bad))})", flush=True)
            ready = sorted(k for k in tasks if k not in results and k not in running and deps[k] <= ok)
            for k in ready[:max(0, a.workers - len(running))]:
                print(f"start   {k}", flush=True)
                running[k] = pool.submit(run_task, spec, tasks[k], a.ds)
            if not running:
                break
            finished, _ = wait(list(running.values()), return_when=FIRST_COMPLETED)
            for k in [k for k, f in running.items() if f in finished]:
                results[k] = running.pop(k).result()
                print(f"{results[k]['status']:7} {k} rc={results[k]['rc']} {results[k]['seconds']}s", flush=True)
                save()
    save()
    failed = sorted(k for k, v in results.items() if v["status"] != "success")
    record = {"dag": spec["name"], "ds": a.ds, "started_at": started.isoformat(), "finished_at": now().isoformat(),
              "status": "failed" if failed else "success", "tasks": results}
    if a.run_dir:
        Path(a.run_dir).mkdir(parents=True, exist_ok=True)
        out = Path(a.run_dir) / f"{spec['name']}_{a.ds}_{started.strftime('%Y%m%dT%H%M%S%fZ')}.json"
        out.write_text(json.dumps(record, indent=2), encoding="utf-8")
        print(f"run record -> {out}")
    print(f"dag {spec['name']} {record['status']}: {len(tasks) - len(failed)} ok, {len(failed)} not ok")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
