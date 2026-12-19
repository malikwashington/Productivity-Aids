#!/usr/bin/env python3
"""dag_spec.py - one JSON DAG spec; validate it, draw it, and export it to any scheduler.

Answers "is this pipeline well-formed, and can I hand it to whatever scheduler this client runs?":
tasks, dependencies, schedule, retries, timeouts, owner role and SLA are written once, checked once
(cycles, unknown dependencies, tasks that can never run, missing owners), then rendered for Airflow,
Step Functions, Glue workflows, Databricks Jobs or plain cron - and run locally today with
cron/run_dag.py when there is no scheduler at all.

Usage:
    python dag_spec.py validate --spec dag.json [--format json]
    python dag_spec.py render mermaid --spec dag.json [--out dag.mmd]
    python dag_spec.py render lineage --spec dag.json --out <folder>        (nodes.csv, edges.csv)
    python dag_spec.py export airflow|aws-sfn|aws-glue|databricks|cron --spec dag.json [--out FILE]
                              [--project-dir /opt/<project>]                 (cron only)

Inputs:
    --spec     the DAG spec JSON (see dag-spec.example.json):
               {"name", "schedule" (5-field cron or null), "timezone", "owner_role", "sla_minutes",
                "start_date", "defaults": {"retries", "retry_delay_seconds", "timeout_seconds"},
                "tasks": [{"id", "cmd": [argv...], "depends_on": [...], "owner", "retries",
                           "timeout_seconds", "reads": [...], "writes": [...],
                           "glue_job", "glue_arguments", "databricks": {...}}]}
               "{ds}" in a cmd is the run date; each exporter maps it to its scheduler's macro.

Outputs:
    validate   one line per problem: ERROR|WARN <task> <message>
    render     Mermaid "graph TD" text; or nodes.csv + edges.csv in the input format of
               Lineage/lineage graph/build_lineage.py (workflow -> job contains, job -> job triggers,
               table -> job reads, job -> table writes)
    export     airflow  : a Python DAG file using BashOperator only
               aws-sfn  : Step Functions ASL JSON (Glue startJobRun.sync tasks)
               aws-glue : Glue workflow + triggers JSON (create-workflow / create-trigger shapes)
               databricks: Jobs API 2.1 JSON
               cron     : a crontab line with flock locking that calls cron/run_dag.py

Exit codes: 0 clean, 1 the spec has validation errors, 2 bad input (unreadable spec, unknown target).
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]*$")
EXPORTERS = {"airflow": ("airflow", "export_airflow"), "aws-sfn": ("aws", "export_aws"),
             "aws-glue": ("aws", "export_aws"), "databricks": ("databricks", "export_databricks"),
             "cron": ("cron", "export_cron")}
DEFAULTS = {"retries": 0, "retry_delay_seconds": 60, "timeout_seconds": 3600}


class BadInput(Exception):
    pass


def load_spec(path) -> dict:
    try:
        spec = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BadInput(f"cannot read spec {path}: {e}")
    if not isinstance(spec, dict) or not isinstance(spec.get("tasks"), list):
        raise BadInput("spec must be an object with a 'tasks' list")
    return spec


def task_setting(spec: dict, task: dict, key: str):
    """A task value, else the spec default, else the built-in default."""
    if key in task:
        return task[key]
    return spec.get("defaults", {}).get(key, DEFAULTS[key])


def owner_of(spec: dict, task: dict):
    return task.get("owner") or spec.get("owner_role")


# ---------------------------------------------------------------- validate
def find_cycle(ids, deps):
    """Return one cycle as a list of ids, or None. deps: id -> [ids it depends on]."""
    state, stack = {}, []

    def visit(n):
        state[n] = 1
        stack.append(n)
        for d in deps.get(n, []):
            if d not in deps:
                continue
            if state.get(d) == 1:
                return stack[stack.index(d):] + [d]
            if not state.get(d):
                c = visit(d)
                if c:
                    return c
        stack.pop()
        state[n] = 2
        return None

    for n in ids:
        if not state.get(n):
            c = visit(n)
            if c:
                return c
    return None


def validate(spec: dict) -> list:
    """Return [(level, task_or_dag, message)]; level is ERROR or WARN."""
    out = []
    name = spec.get("name")
    if not name or not ID_RE.match(str(name)):
        out.append(("ERROR", "<dag>", "name missing or not [A-Za-z][A-Za-z0-9_-]*"))
    sched = spec.get("schedule")
    if sched is not None and len(str(sched).split()) != 5:
        out.append(("ERROR", "<dag>", f"schedule {sched!r} is not a 5-field cron expression (or null)"))
    if not spec.get("owner_role"):
        out.append(("WARN", "<dag>", "no owner_role: every task must then name its own owner"))
    if spec.get("sla_minutes") is None:
        out.append(("WARN", "<dag>", "no sla_minutes: nobody will be told the run is late"))
    tasks = spec["tasks"]
    if not tasks:
        out.append(("ERROR", "<dag>", "no tasks"))
    ids, deps = [], {}
    for i, t in enumerate(tasks):
        tid = t.get("id") if isinstance(t, dict) else None
        if not tid or not ID_RE.match(str(tid)):
            out.append(("ERROR", f"tasks[{i}]", "id missing or not [A-Za-z][A-Za-z0-9_-]*"))
            continue
        if tid in deps:
            out.append(("ERROR", tid, "duplicate task id"))
            continue
        ids.append(tid)
        deps[tid] = list(t.get("depends_on") or [])
        cmd = t.get("cmd")
        if not (isinstance(cmd, list) and cmd and all(isinstance(x, str) for x in cmd)):
            out.append(("ERROR", tid, "cmd must be a non-empty argv list of strings"))
        if not owner_of(spec, t):
            out.append(("ERROR", tid, "no owner (set task owner or dag owner_role)"))
        for k in ("retries", "retry_delay_seconds", "timeout_seconds"):
            v = task_setting(spec, t, k)
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                out.append(("ERROR", tid, f"{k} must be a non-negative integer"))
    blocked = set()
    for tid in ids:
        for d in deps[tid]:
            if d == tid:
                out.append(("ERROR", tid, "depends on itself"))
                blocked.add(tid)
            elif d not in deps:
                out.append(("ERROR", tid, f"unknown dependency {d!r}"))
                blocked.add(tid)
    cyc = find_cycle(ids, {k: [d for d in v if d != k] for k, v in deps.items()})
    if cyc:
        out.append(("ERROR", cyc[0], "cycle: " + " -> ".join(cyc)))
        blocked.update(cyc)
    # unreachable: anything downstream of a blocked task can never be scheduled
    changed = True
    while changed:
        changed = False
        for tid in ids:
            if tid not in blocked and any(d in blocked for d in deps[tid]):
                blocked.add(tid)
                changed = True
                out.append(("ERROR", tid, "unreachable: an upstream task can never run"))
    if len(ids) > 1:
        dependents = {d for v in deps.values() for d in v}
        for tid in ids:
            if not deps[tid] and tid not in dependents:
                out.append(("WARN", tid, "isolated: no dependencies and no dependents"))
    return out


def errors(spec) -> list:
    return [p for p in validate(spec) if p[0] == "ERROR"]


def topo_levels(spec: dict) -> list:
    """Kahn's algorithm, grouped into levels; ids sorted within a level for stable output."""
    deps = {t["id"]: set(t.get("depends_on") or []) for t in spec["tasks"]}
    done, levels = set(), []
    while len(done) < len(deps):
        ready = sorted(t for t, d in deps.items() if t not in done and d <= done)
        if not ready:
            raise BadInput("spec has a cycle; run validate")
        levels.append(ready)
        done.update(ready)
    return levels


def topo_order(spec: dict) -> list:
    return [t for lvl in topo_levels(spec) for t in lvl]


def tasks_by_id(spec: dict) -> dict:
    return {t["id"]: t for t in spec["tasks"]}


# ---------------------------------------------------------------- cron conversions (used by exporters)
def _split_cron(expr: str):
    f = str(expr).split()
    if len(f) != 5:
        raise BadInput(f"not a 5-field cron expression: {expr!r}")
    return f


def _dow_plus_one(dow: str) -> str:
    """cron day-of-week (0-7, Sunday 0 or 7) -> AWS/Quartz (1-7, Sunday 1)."""
    return re.sub(r"\d+", lambda m: str(int(m.group()) % 7 + 1), dow)


def cron_to_aws(expr: str) -> str:
    m, h, dom, mon, dow = _split_cron(expr)
    if dom != "*" and dow != "*":
        raise BadInput("AWS cron cannot set both day-of-month and day-of-week")
    if dow == "*":
        dow = "?"
    else:
        dow, dom = _dow_plus_one(dow), "?"
    return f"cron({m} {h} {dom} {mon} {dow} *)"


def cron_to_quartz(expr: str) -> str:
    m, h, dom, mon, dow = _split_cron(expr)
    if dom != "*" and dow != "*":
        raise BadInput("Quartz cron cannot set both day-of-month and day-of-week")
    if dow == "*":
        dow = "?"
    else:
        dow, dom = _dow_plus_one(dow), "?"
    return f"0 {m} {h} {dom} {mon} {dow}"


# ---------------------------------------------------------------- render
def render_mermaid(spec: dict) -> str:
    order = topo_order(spec)
    key = {tid: f"t{i}" for i, tid in enumerate(order)}
    byid = tasks_by_id(spec)
    lines = ["graph TD"]
    for tid in order:
        label = f"{tid}<br/>owner: {owner_of(spec, byid[tid])}".replace('"', "'")
        lines.append(f'  {key[tid]}["{label}"]')
    for tid in order:
        for d in byid[tid].get("depends_on") or []:
            lines.append(f"  {key[d]} --> {key[tid]}")
    return "\n".join(lines) + "\n"


def render_lineage(spec: dict, out_dir: Path) -> tuple:
    name, src = spec["name"], f"dag spec {spec['name']}.json"
    wf = f"wf:{name}"
    nodes = {wf: {"id": wf, "type": "workflow", "label": name, "workflow": name,
                  "owner": spec.get("owner_role", ""), "schedule": spec.get("schedule") or "manual"}}
    edges = []

    def edge(s, t, typ):
        edges.append({"source": s, "target": t, "type": typ, "certainty": "workflow definition",
                      "n_columns": "", "evidence": src})

    for tid in topo_order(spec):
        t = tasks_by_id(spec)[tid]
        jid = f"job:{name}.{tid}"
        nodes[jid] = {"id": jid, "type": "job", "label": tid, "workflow": name,
                      "owner": owner_of(spec, t) or "", "schedule": ""}
        edge(wf, jid, "contains")
        for d in t.get("depends_on") or []:
            edge(f"job:{name}.{d}", jid, "triggers")
        for tbl in t.get("reads") or []:
            nodes.setdefault(tbl, {"id": tbl, "type": "table", "label": tbl, "workflow": "", "owner": "", "schedule": ""})
            edge(tbl, jid, "reads")
        for tbl in t.get("writes") or []:
            nodes.setdefault(tbl, {"id": tbl, "type": "table", "label": tbl, "workflow": "", "owner": "", "schedule": ""})
            edge(jid, tbl, "writes")
    out_dir.mkdir(parents=True, exist_ok=True)
    for fname, rows, cols in (("nodes.csv", list(nodes.values()), ["id", "type", "label", "workflow", "owner", "schedule"]),
                              ("edges.csv", edges, ["source", "target", "type", "certainty", "n_columns", "evidence"])):
        with open(out_dir / fname, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
    return len(nodes), len(edges)


def load_exporter(target: str):
    if target not in EXPORTERS:
        raise BadInput(f"unknown export target {target!r}; choose from {', '.join(EXPORTERS)}")
    folder, mod = EXPORTERS[target]
    path = HERE / folder / f"{mod}.py"
    if not path.exists():
        raise BadInput(f"exporter {path} is missing; this copy of dag-spec does not include {folder}/")
    spec_ = importlib.util.spec_from_file_location(f"dag_spec_{mod}", path)
    m = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(m)
    return m


def export(spec: dict, target: str, project_dir: str = "<project-dir>"):
    """Return the exported artefact as text."""
    m = load_exporter(target)
    me = sys.modules[__name__]
    if target == "aws-sfn":
        return json.dumps(m.export_sfn(spec, me), indent=2) + "\n"
    if target == "aws-glue":
        return json.dumps(m.export_glue(spec, me), indent=2) + "\n"
    if target == "databricks":
        return json.dumps(m.export(spec, me), indent=2) + "\n"
    if target == "cron":
        return m.export(spec, me, project_dir)
    return m.export(spec, me)


def write_or_print(text: str, out) -> None:
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(text, encoding="utf-8")
        print(f"wrote {out}", file=sys.stderr)
    else:
        sys.stdout.write(text)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--spec", required=True); v.add_argument("--format", choices=["text", "json"], default="text")
    r = sub.add_parser("render")
    r.add_argument("what", choices=["mermaid", "lineage"])
    r.add_argument("--spec", required=True); r.add_argument("--out")
    e = sub.add_parser("export")
    e.add_argument("target"); e.add_argument("--spec", required=True); e.add_argument("--out")
    e.add_argument("--project-dir", default="<project-dir>")
    a = ap.parse_args(argv)
    try:
        spec = load_spec(a.spec)
        problems = validate(spec)
        errs = [p for p in problems if p[0] == "ERROR"]
        if a.cmd == "validate":
            if a.format == "json":
                print(json.dumps([{"level": l, "task": t, "message": m} for l, t, m in problems], indent=2))
            else:
                for l, t, m in problems:
                    print(f"{l:5} {t} {m}")
                print(f"{len(spec['tasks'])} tasks, {len(errs)} errors, {len(problems) - len(errs)} warnings")
            return 1 if errs else 0
        if errs:
            for l, t, m in errs:
                print(f"{l:5} {t} {m}", file=sys.stderr)
            print("refusing to render an invalid spec; fix the errors above", file=sys.stderr)
            return 1
        if a.cmd == "render" and a.what == "mermaid":
            write_or_print(render_mermaid(spec), a.out)
        elif a.cmd == "render":
            if not a.out:
                raise BadInput("render lineage needs --out <folder>")
            n, m = render_lineage(spec, Path(a.out))
            print(f"wrote {n} nodes, {m} edges -> {a.out}")
        else:
            write_or_print(export(spec, a.target, a.project_dir), a.out)
        return 0
    except BadInput as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
