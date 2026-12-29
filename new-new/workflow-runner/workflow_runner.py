#!/usr/bin/env python3
"""workflow_runner.py - a JSON-defined, resumable state machine with approvals and idempotent steps.

Answers "can I run this multi-step job, stop half way, get a human sign-off, and pick up again
without any side effect running twice?". A workflow is a JSON list of steps with dependencies.
State lives in one SQLite file (runs, steps, outputs, approvals, effects), so `resume` skips what
already succeeded and a side-effect step whose explicit idempotency key has succeeded before - in ANY
run - returns its recorded output instead of running again. The effect is recorded as `started` before
dispatch and `done` after; a step left `started` by a crash becomes `needs_review` on resume and runs
only when re-run with `--force <step>`. A force applies to that one resume of that one run; for a
`handler` step it runs the handler even though its trigger (a failed step's goto) did not fire.

Step fields:
    id, type          cmd (argv list, no shell) | python ("module:function") | approval | llm | branch
                      cmd return code: 0 = success; > 0 = the command reported failure (CmdExit, a
                      NotApplied: retried); < 0 = killed by a signal on POSIX (ambiguous, see effect).
                      On a non-zero code stdout is not read. On 0, output that does not decode fails the
                      step and is not passed on; output.json only if stdout is JSON.
    needs             ids this step waits for
    retry             {"max": 2, "backoff": 5}   retries after the first attempt; exponential backoff s
    timeout           seconds (cmd/python/llm: per attempt; approval: deadline, then REJECTED)
    idempotency_key   template; key = sha256(step id + rendered template). With no key the default is
                      sha256(step id + run id + resolved inputs): once per run, never across runs
    on_fail           stop (default) | continue | goto:<step-id>  (run that step, its descendants, stop)
    handler           true = only ever runs as a goto target (rollback / cleanup / alert)
    effect            read | write | irreversible.  write/irreversible steps are idempotency-cached.
                      Such a step is NOT retried after an ambiguous failure (any exception that is not
                      NotApplied, and not a positive cmd exit code, e.g. a lost reply after the call
                      went out, or a cmd killed by a signal):
                      it goes to needs_review with the effect kept 'started'; recover with --force <step>.
                      A python step raises NotApplied (a StepFailed subclass) to say it changed nothing,
                      which keeps the retry.
                      An irreversible step must have an approval among its transitive needs.
    dedupes           true = the destination deduplicates on the key the runner passes, so an ambiguous
                      failure is retried anyway. Must be the JSON boolean true or false; any other value
                      is a validation error, and so is true on a step that is not cmd or python (the
                      runner passes no key to it). For a python step the target must declare
                      idempotency_key, or run/resume refuses the workflow (WorkflowError naming the
                      step); every attempt checks again the callable it is about to call, and raises
                      NotApplied without calling it if that callable does not declare the key. This check
                      is a preflight, with these costs: the target module of every such step is
                      imported before any step runs, so its import side effects happen before approvals
                      and earlier steps; an import failure stops the run (exit 2) even if that step is
                      never reached; a module that an earlier step generates cannot be used with
                      dedupes; and the check runs again on every resume.
The key is passed only to a cached step (non-read effect, or an idempotency_key): to cmd as env
WORKFLOW_IDEMPOTENCY_KEY, to python as keyword idempotency_key, and only if the callable actually called
(its own signature, not followed through __wrapped__) declares it as a keyword-passable parameter.
A bare **kwargs is not a declaration. An uncached read step never gets a key.
Templates: "{{params.x}}", "{{steps.<id>.output.<key>}}", "{{steps.<id>.status}}", "{{run.id}}".
Unknown names are errors. A string that is exactly one placeholder keeps the value's JSON type.

Usage:
    python workflow_runner.py validate --workflow wf.json
    python workflow_runner.py plan     --workflow wf.json [--param k=v ...]
    python workflow_runner.py run      --workflow wf.json [--param k=v ...] [--run-id ID] [--by ROLE]
    python workflow_runner.py resume   --workflow wf.json --run ID [--force STEP ...]
    python workflow_runner.py status   [--run ID]
    python workflow_runner.py approve  --run ID --step STEP --by ROLE [--note TEXT]
    python workflow_runner.py reject   --run ID --step STEP --by ROLE [--note TEXT]
    python workflow_runner.py graph    --workflow wf.json            (Mermaid on stdout)
    python workflow_runner.py export   --workflow wf.json --target step-functions|airflow|azure-data-factory|github-actions [--out FILE]
  common: --state-dir DIR (default .wfstate: state.db + approvals/), --client-config FILE (llm steps)

Inputs:
    workflow JSON (see workflow-runner.example.json); --param values (strings).
Outputs:
    <state-dir>/state.db; <state-dir>/approvals/<run>/<step>.request.json and .decision.json;
    status / plan tables on stdout; Mermaid for graph; generated skeletons for export (NOT executed).

Exit codes: 0 succeeded (or paused waiting for approval: see the printed status), 1 failed /
rejected / invalid workflow (validate), 2 bad input or config.
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import hashlib
import importlib
import importlib.util
import inspect
import json
import locale
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

VERSION = "0.1.0"
TYPES = ("cmd", "python", "approval", "llm", "branch")
EFFECTS = ("read", "write", "irreversible")
DONE = ("succeeded", "skipped")
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_.\-]+)\s*\}\}")
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve as resolve_module  # noqa: E402

if __name__ == "__main__":  # a step doing `import workflow_runner` must get this module, not a second copy
    sys.modules.setdefault("workflow_runner", sys.modules[__name__])


class WorkflowError(Exception):
    """Bad workflow definition or bad input (exit 2)."""


class StepFailed(Exception):
    pass


class NotApplied(StepFailed):
    """The step says definitively that it changed nothing, so a retry cannot repeat an effect."""


class CmdExit(NotApplied):
    """A cmd step exited non-zero. Treated as not applied: the process reported a refusal, not a lost reply."""


class StepTimeout(StepFailed):
    """The attempt was abandoned or killed at its deadline; it may have acted before that."""


class CmdSignalled(StepFailed):
    """A cmd step was ended by a signal (negative return code). It reported nothing, so it may have acted."""


def declares_keyword(fn, name) -> bool:
    """True if the callable that will actually be called names `name` as a keyword-passable parameter.

    The signature is not followed through `__wrapped__` (a decorator may be the one that takes the key),
    and a bare **kwargs is not a declaration (it may forward the keyword somewhere that rejects it).
    """
    try:
        p = inspect.signature(fn, follow_wrapped=False).parameters.get(name)
    except (TypeError, ValueError):
        return False
    return p is not None and p.kind in (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)


def decode_output(data: bytes, errors="strict") -> str:
    """Decode captured output as `subprocess.run(text=True)` would: locale encoding, universal newlines."""
    text = data.decode(locale.getpreferredencoding(False), errors)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def utcnow() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- loading and validation
def load_workflow(path) -> dict:
    p = Path(path)
    try:
        wf = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WorkflowError(f"cannot read workflow {p}: {exc}")
    if not isinstance(wf, dict) or not isinstance(wf.get("steps"), list):
        raise WorkflowError("workflow must be an object with a 'steps' list")
    wf.setdefault("name", p.stem)
    wf["_path"] = str(p.resolve())
    wf["_sha256"] = sha256(canon({k: v for k, v in wf.items() if not k.startswith("_")}))
    return wf


def step_map(wf) -> dict:
    return {s.get("id"): s for s in wf["steps"]}


def effect_of(step) -> str:
    if "effect" in step:
        return step["effect"]
    return "write" if step.get("type") in ("cmd", "python") else "read"


def goto_target(step):
    of = step.get("on_fail", "stop")
    return of.split(":", 1)[1] if isinstance(of, str) and of.startswith("goto:") else None


def topo_order(wf) -> list:
    steps = step_map(wf)
    order, state = [], {}

    def visit(sid, chain):
        if state.get(sid) == 2:
            return
        if state.get(sid) == 1:
            raise WorkflowError("dependency cycle: " + " -> ".join(chain + [sid]))
        state[sid] = 1
        for n in steps[sid].get("needs", []):
            if n in steps:
                visit(n, chain + [sid])
        state[sid] = 2
        order.append(sid)

    for s in wf["steps"]:
        visit(s["id"], [])
    return order


def ancestors(wf, sid) -> set:
    steps, seen, todo = step_map(wf), set(), list(step_map(wf)[sid].get("needs", []))
    while todo:
        n = todo.pop()
        if n in seen or n not in steps:
            continue
        seen.add(n)
        todo.extend(steps[n].get("needs", []))
    return seen


def descendants(wf, sid) -> set:
    out, changed = {sid}, True
    while changed:
        changed = False
        for s in wf["steps"]:
            if s["id"] not in out and set(s.get("needs", [])) & out:
                out.add(s["id"])
                changed = True
    out.discard(sid)
    return out


def template_refs(obj) -> set:
    refs = set()
    if isinstance(obj, str):
        for m in PLACEHOLDER.finditer(obj):
            parts = m.group(1).split(".")
            if parts[0] == "steps" and len(parts) > 1:
                refs.add(parts[1])
    elif isinstance(obj, list):
        for v in obj:
            refs |= template_refs(v)
    elif isinstance(obj, dict):
        for v in obj.values():
            refs |= template_refs(v)
    return refs


def expr_refs(expr: str) -> set:
    return set(re.findall(r"steps\s*(?:\.\s*|\[\s*['\"])([A-Za-z0-9_\-]+)", expr or ""))


def validate(wf) -> list:
    """Return a list of problems (empty = valid)."""
    errs, ids = [], []
    for i, s in enumerate(wf["steps"]):
        if not isinstance(s, dict) or not s.get("id"):
            errs.append(f"step #{i}: missing id")
            continue
        ids.append(s["id"])
    dup = {x for x in ids if ids.count(x) > 1}
    if dup:
        errs.append(f"duplicate step ids: {sorted(dup)}")
    if errs:
        return errs
    steps = step_map(wf)
    for s in wf["steps"]:
        sid, t = s["id"], s.get("type")
        if t not in TYPES:
            errs.append(f"{sid}: type must be one of {TYPES}")
            continue
        for n in s.get("needs", []):
            if n not in steps:
                errs.append(f"{sid}: needs unknown step '{n}'")
        if effect_of(s) not in EFFECTS:
            errs.append(f"{sid}: effect must be one of {EFFECTS}")
        if t == "cmd" and not (isinstance(s.get("argv"), list) and s["argv"]
                               and all(isinstance(a, str) for a in s["argv"])):
            errs.append(f"{sid}: cmd needs 'argv' as a non-empty list of strings (no shell)")
        if t == "python" and not re.fullmatch(r"[A-Za-z_][\w.]*:[A-Za-z_]\w*", str(s.get("target", ""))):
            errs.append(f"{sid}: python needs 'target' as 'module:function'")
        if t == "llm" and not s.get("prompt"):
            errs.append(f"{sid}: llm needs 'prompt'")
        if t == "branch":
            if not s.get("expr"):
                errs.append(f"{sid}: branch needs 'expr'")
            else:
                try:
                    check_expr(s["expr"])
                except WorkflowError as exc:
                    errs.append(f"{sid}: {exc}")
            for side in ("then", "else"):
                for tid in s.get(side, []):
                    if tid not in steps:
                        errs.append(f"{sid}: {side} names unknown step '{tid}'")
                    elif sid not in steps[tid].get("needs", []):
                        errs.append(f"{sid}: '{tid}' is in {side} so it must list '{sid}' in needs")
        if t == "approval" and effect_of(s) == "irreversible":
            errs.append(f"{sid}: an approval step cannot itself be irreversible")
        if "dedupes" in s and not isinstance(s["dedupes"], bool):
            errs.append(f"{sid}: dedupes must be the JSON boolean true or false, not {s['dedupes']!r}")
        elif s.get("dedupes") is True and t not in ("cmd", "python"):
            errs.append(f"{sid}: dedupes is valid only on a cmd or python step, where the runner delivers the "
                        f"key; a {t} step gets no key, so its destination cannot deduplicate")
        of = s.get("on_fail", "stop")
        if not (of in ("stop", "continue") or goto_target(s)):
            errs.append(f"{sid}: on_fail must be stop | continue | goto:<step-id>")
        elif goto_target(s) and goto_target(s) not in steps:
            errs.append(f"{sid}: on_fail goto unknown step '{goto_target(s)}'")
        r = s.get("retry", {})
        if r and not (isinstance(r, dict) and int(r.get("max", 0)) >= 0 and float(r.get("backoff", 0)) >= 0):
            errs.append(f"{sid}: retry must be {{max>=0, backoff>=0}}")
    try:
        topo_order(wf)
    except WorkflowError as exc:
        errs.append(str(exc))
        return errs
    for s in wf["steps"]:
        sid, anc = s["id"], ancestors(wf, s["id"])
        fields = {k: v for k, v in s.items() if k not in ("id", "needs", "then", "else")}
        refs = template_refs(fields) | (expr_refs(s.get("expr", "")) if s.get("type") == "branch" else set())
        for r in sorted(refs):
            if r not in steps:
                errs.append(f"{sid}: template refers to unknown step '{r}'")
            elif r not in anc:
                errs.append(f"{sid}: template refers to '{r}', which is not among its needs")
        if effect_of(s) == "irreversible" and not any(steps[a]["type"] == "approval" for a in anc):
            errs.append(f"{sid}: effect irreversible but no approval step among its needs - "
                        "put an approval in front of it")
    return errs


def warnings(wf) -> list:
    """Advice that does not make a workflow invalid."""
    out = []
    for s in wf["steps"]:
        if s.get("type") in ("cmd", "python", "llm") and effect_of(s) != "read" and "idempotency_key" not in s:
            out.append(f"{s['id']}: write step has no idempotency_key, so it runs once per run and is not "
                       "deduplicated across runs; add idempotency_key if a repeat must not run it again")
    return out


# ---------------------------------------------------------------- templating and expressions
def lookup(path: str, ctx: dict):
    parts, cur = path.split("."), ctx
    for i, part in enumerate(parts):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            raise WorkflowError(f"unknown template name '{path}' (failed at '{'.'.join(parts[:i + 1])}')")
    return cur


def render(obj, ctx):
    if isinstance(obj, str):
        m = PLACEHOLDER.fullmatch(obj.strip())
        if m:
            return lookup(m.group(1), ctx)

        def sub(mm):
            v = lookup(mm.group(1), ctx)
            return v if isinstance(v, str) else json.dumps(v, sort_keys=True)
        return PLACEHOLDER.sub(sub, obj)
    if isinstance(obj, list):
        return [render(v, ctx) for v in obj]
    if isinstance(obj, dict):
        return {k: render(v, ctx) for k, v in obj.items()}
    return obj


_ALLOWED = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.Compare, ast.Eq,
            ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Name, ast.Load,
            ast.Constant, ast.Attribute, ast.Subscript, ast.List, ast.Tuple)


def check_expr(expr: str):
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise WorkflowError(f"branch expr does not parse: {exc.msg}")
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise WorkflowError(f"branch expr uses a disallowed construct: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id not in ("steps", "params", "run"):
            raise WorkflowError(f"branch expr may only read steps / params / run, not '{node.id}'")
    return tree


def eval_expr(expr: str, ctx: dict):
    tree = check_expr(expr)

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, ast.Name):
            return ctx[n.id]
        if isinstance(n, (ast.List, ast.Tuple)):
            return [ev(e) for e in n.elts]
        if isinstance(n, ast.Attribute):
            base = ev(n.value)
            if not isinstance(base, dict) or n.attr not in base:
                raise WorkflowError(f"branch expr: no key '{n.attr}'")
            return base[n.attr]
        if isinstance(n, ast.Subscript):
            base, key = ev(n.value), ev(n.slice)
            try:
                return base[key]
            except (KeyError, IndexError, TypeError):
                raise WorkflowError(f"branch expr: no key {key!r}")
        if isinstance(n, ast.UnaryOp):
            return not ev(n.operand)
        if isinstance(n, ast.BoolOp):
            vals = (ev(v) for v in n.values)
            return all(vals) if isinstance(n.op, ast.And) else any(vals)
        if isinstance(n, ast.Compare):
            left = ev(n.left)
            for op, comp in zip(n.ops, n.comparators):
                right = ev(comp)
                ok = {ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b,
                      ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b,
                      ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b,
                      ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}[type(op)](left, right)
                if not ok:
                    return False
                left = right
            return True
        raise WorkflowError(f"branch expr: unsupported {type(n).__name__}")
    return ev(tree)


# ---------------------------------------------------------------- state
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, workflow TEXT, workflow_sha256 TEXT,
  params TEXT, status TEXT, started_by TEXT, started_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS steps(run_id TEXT, step_id TEXT, status TEXT, attempts INTEGER DEFAULT 0,
  idem_key TEXT, started_at TEXT, ended_at TEXT, error TEXT, PRIMARY KEY(run_id, step_id));
CREATE TABLE IF NOT EXISTS outputs(run_id TEXT, step_id TEXT, output TEXT, cached INTEGER DEFAULT 0,
  PRIMARY KEY(run_id, step_id));
CREATE TABLE IF NOT EXISTS approvals(run_id TEXT, step_id TEXT, status TEXT, requested_at TEXT,
  deadline REAL, decided_by TEXT, note TEXT, decided_at TEXT, approvers TEXT, forbid_self INTEGER,
  PRIMARY KEY(run_id, step_id));
CREATE TABLE IF NOT EXISTS effects(idem_key TEXT PRIMARY KEY, step_id TEXT, run_id TEXT, output TEXT,
  at TEXT, status TEXT DEFAULT 'done');
"""


class State:
    def __init__(self, state_dir):
        self.dir = Path(state_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.dir / "state.db"))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        if "status" not in {r["name"] for r in self.q("PRAGMA table_info(effects)")}:
            # state written before effects were recorded ahead of dispatch: every row there was a finished effect
            self.x("ALTER TABLE effects ADD COLUMN status TEXT DEFAULT 'done'")

    def q(self, sql, args=()):
        return self.db.execute(sql, args).fetchall()

    def x(self, sql, args=()):
        self.db.execute(sql, args)
        self.db.commit()

    def run(self, run_id):
        r = self.q("SELECT * FROM runs WHERE run_id=?", (run_id,))
        return dict(r[0]) if r else None

    def set_run(self, run_id, status):
        self.x("UPDATE runs SET status=?, updated_at=? WHERE run_id=?", (status, utcnow(), run_id))

    def steps(self, run_id) -> dict:
        return {r["step_id"]: dict(r) for r in self.q("SELECT * FROM steps WHERE run_id=?", (run_id,))}

    def set_step(self, run_id, sid, **kw):
        if not self.q("SELECT 1 FROM steps WHERE run_id=? AND step_id=?", (run_id, sid)):
            self.x("INSERT INTO steps(run_id, step_id, status) VALUES(?,?,?)", (run_id, sid, "pending"))
        cols = ", ".join(f"{k}=?" for k in kw)
        self.x(f"UPDATE steps SET {cols} WHERE run_id=? AND step_id=?", (*kw.values(), run_id, sid))

    def outputs(self, run_id) -> dict:
        return {r["step_id"]: json.loads(r["output"]) for r in
                self.q("SELECT * FROM outputs WHERE run_id=?", (run_id,))}

    def set_output(self, run_id, sid, output, cached=False):
        self.x("INSERT OR REPLACE INTO outputs VALUES(?,?,?,?)", (run_id, sid, canon(output), int(cached)))

    def approval(self, run_id, sid):
        r = self.q("SELECT * FROM approvals WHERE run_id=? AND step_id=?", (run_id, sid))
        return dict(r[0]) if r else None


# ---------------------------------------------------------------- execution
def load_client(client_config):
    """Build a client from the llm-client module if present. Returns None with a message if unavailable."""
    if not client_config:
        return None
    try:
        sib = resolve_module("llm-client", start=HERE)
    except LookupError as exc:
        raise WorkflowError(f"llm steps need the llm-client module ({exc}); pass a client in code instead")
    sys.path.insert(0, str(sib))
    try:
        mod = importlib.import_module("llm_client")
        cfg = json.loads(Path(client_config).read_text(encoding="utf-8"))
        # relative paths in the client config (fixtures_dir, ledger, pricing) resolve beside that file
        return mod.Client.from_config(cfg, base_dir=Path(client_config).resolve().parent)
    except Exception as exc:  # degrade with a message, never a traceback
        raise WorkflowError(f"cannot build llm client from {client_config}: {exc}")


def make_request(model, messages, system, max_tokens):
    sib = resolve_module("llm-client", start=HERE, optional=True, fallback="building requests as plain dicts")
    if sib is not None:
        if str(sib) not in sys.path:
            sys.path.insert(0, str(sib))
        try:
            mod = importlib.import_module("llm_client")
            return mod.Request(model=model, messages=messages, system=system, max_tokens=max_tokens)
        except Exception:
            pass
    return {"model": model, "messages": messages, "system": system, "max_tokens": max_tokens}


class Runner:
    def __init__(self, wf, state: State, client=None, sleep=time.sleep, clock=time.time, log=None):
        self.wf, self.state, self.client = wf, state, client
        self.sleep, self.clock = sleep, clock
        self.steps = step_map(wf)
        self.order = topo_order(wf)
        self.force_run, self.force = None, frozenset()  # set only for the length of one forced resume
        self.log = log or (lambda msg: print(msg, file=sys.stderr))

    # -- public
    def start(self, params=None, run_id=None, by="operator"):
        errs = validate(self.wf)
        if errs:
            raise WorkflowError("invalid workflow:\n  " + "\n  ".join(errs))
        self.check_dedupes_targets()
        run_id = run_id or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S-") + uuid.uuid4().hex[:6]
        if self.state.run(run_id):
            raise WorkflowError(f"run '{run_id}' exists - use resume")
        params = dict(self.wf.get("params", {}), **(params or {}))
        self.state.x("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)",
                     (run_id, self.wf["name"], self.wf["_sha256"], canon(params), "running", by,
                      utcnow(), utcnow()))
        for sid in self.order:
            self.state.set_step(run_id, sid, status="pending")
        return self.execute(run_id)

    def resume(self, run_id, allow_changed=False, force=()):
        run = self.state.run(run_id)
        if not run:
            raise WorkflowError(f"no run '{run_id}'")
        if run["workflow_sha256"] != self.wf["_sha256"] and not allow_changed:
            raise WorkflowError("workflow definition changed since this run started; "
                                "start a new run or pass --allow-changed")
        if run["status"] in ("succeeded", "rejected"):
            if force:
                raise WorkflowError(f"--force {sorted(force)[0]}: run is {run['status']}, no step is needs_review")
            self.log(f"run {run_id} already {run['status']}")
            return run["status"]
        self.check_dedupes_targets()
        self.force_run, self.force = run_id, frozenset(force or ())
        try:
            return self.resume_run(run_id)
        finally:  # however the resume ends, the force does not outlive it
            self.force_run, self.force = None, frozenset()

    def check_dedupes_targets(self):
        """A python step with "dedupes": true must have a target that declares idempotency_key."""
        for s in self.wf["steps"]:
            if s.get("dedupes") is True and s.get("type") == "python":
                try:
                    fn = self.load_target(s["target"])
                except Exception as exc:
                    raise WorkflowError(f"{s['id']}: \"dedupes\": true but target {s['target']} cannot be "
                                        f"loaded to check it: {type(exc).__name__}: {exc}") from None
                if not declares_keyword(fn, "idempotency_key"):
                    raise WorkflowError(f"{s['id']}: \"dedupes\": true but {s['target']} does not declare an "
                                        f"idempotency_key parameter, so the destination cannot deduplicate")

    def load_target(self, target):
        mod_name, fn_name = target.split(":")
        wf_dir = str(Path(self.wf["_path"]).parent)
        if wf_dir not in sys.path:
            sys.path.insert(0, wf_dir)
        return getattr(importlib.import_module(mod_name), fn_name)

    def forced(self, run_id, sid):
        """True only for a step named by --force, inside the resume of the run it was given for."""
        return run_id == self.force_run and sid in self.force

    def resume_run(self, run_id):
        for sid, row in self.state.steps(run_id).items():
            if row["status"] == "running" and self.effect_started(row["idem_key"]):
                # the process died after the effect was recorded as started and before it was marked done
                self.state.set_step(run_id, sid, status="needs_review", error=self.review_message(sid))
                self.log(f"{sid}: was running with its effect started; now needs_review")
        steps_now = self.state.steps(run_id)
        for sid in sorted(self.force):
            if sid not in steps_now:
                raise WorkflowError(f"--force: run '{run_id}' has no step '{sid}'")
            if steps_now[sid]["status"] != "needs_review":
                raise WorkflowError(f"--force {sid}: step is {steps_now[sid]['status']}, not needs_review")
        for sid, row in self.state.steps(run_id).items():
            if row["status"] == "needs_review":
                if not self.forced(run_id, sid) and self.effect_started(row["idem_key"]):
                    self.log(self.review_message(sid))  # still unresolved: stays needs_review
                else:  # forced, or another run finished the shared key since: run_step decides
                    self.state.set_step(run_id, sid, status="pending", error=None)
                continue
            upstream_skip = row["status"] == "skipped" and (row["error"] or "").startswith(
                ("an upstream", "handler not triggered"))
            if row["status"] in ("failed", "not_run", "running") or upstream_skip:
                self.state.set_step(run_id, sid, status="pending", error=None)
        for sid in self.order:
            if sid not in self.state.steps(run_id):
                self.state.set_step(run_id, sid, status="pending")
        self.state.set_run(run_id, "running")
        return self.execute(run_id)

    def effect_started(self, key):
        return bool(key) and bool(self.state.q(
            "SELECT 1 FROM effects WHERE idem_key=? AND status='started'", (key,)))

    @staticmethod
    def review_message(sid):
        return f"step {sid}: side effect may have run; review then re-run with --force {sid}"

    # -- core loop
    def context(self, run_id):
        run = self.state.run(run_id)
        outs, rows = self.state.outputs(run_id), self.state.steps(run_id)
        return {"params": json.loads(run["params"]), "run": {"id": run_id, "started_by": run["started_by"]},
                "steps": {sid: {"status": r["status"], "output": outs.get(sid)} for sid, r in rows.items()}}

    def execute(self, run_id):
        failed, stopped, goto = False, False, None
        allowed = None  # after a goto, only the target and its descendants may run
        handlers = set()
        for s in self.wf["steps"]:
            if s.get("handler"):
                handlers |= {s["id"]} | descendants(self.wf, s["id"])
        progress = True
        while progress and not stopped:
            progress = False
            rows = self.state.steps(run_id)
            for sid in self.order:
                st = rows[sid]["status"]
                if st not in ("pending", "waiting_approval"):
                    continue
                if allowed is not None and sid not in allowed:
                    continue
                if allowed is None and sid in handlers and not self.forced(run_id, sid):
                    continue
                step = self.steps[sid]
                need_st = [rows[n]["status"] for n in step.get("needs", [])]
                if sid != goto:
                    if any(s in ("skipped", "failed", "rejected", "not_run", "needs_review") for s in need_st):
                        self.state.set_step(run_id, sid, status="skipped", error="an upstream step did not succeed")
                        progress = True
                        rows = self.state.steps(run_id)
                        continue
                    if not all(s == "succeeded" for s in need_st):
                        continue
                outcome = self.run_step(run_id, step)
                rows = self.state.steps(run_id)
                if outcome in ("succeeded", "skipped"):
                    progress = progress or True
                    continue
                if outcome == "waiting_approval":
                    continue
                if outcome == "needs_review":  # never carried past, whatever on_fail says
                    failed = stopped = True
                    break
                failed = True
                progress = True
                of = step.get("on_fail", "stop")
                if goto_target(step) and allowed is None:
                    goto = goto_target(step)
                    allowed = {goto} | descendants(self.wf, goto)
                    self.log(f"{sid} failed -> goto {goto}")
                    break
                if of == "stop" or allowed is not None:
                    stopped = True
                    break
        for sid in handlers:
            if self.state.steps(run_id)[sid]["status"] == "pending" and (allowed is None or sid not in allowed):
                self.state.set_step(run_id, sid, status="skipped", error="handler not triggered")
        for sid in sorted(self.force if run_id == self.force_run else ()):
            # a forced step the loop never ran stays awaiting review
            if self.state.steps(run_id)[sid]["status"] in ("pending", "skipped"):
                msg = f"{self.review_message(sid)} (forced, but not reached in this run)"
                self.state.set_step(run_id, sid, status="needs_review", error=msg)
                self.log(msg)
        rows = self.state.steps(run_id)
        statuses = {r["status"] for r in rows.values()}
        if stopped or allowed is not None:
            for sid in self.order:
                rows = self.state.steps(run_id)
                if rows[sid]["status"] != "pending":
                    continue
                bad = any(rows[n]["status"] in ("skipped", "failed", "rejected", "not_run", "needs_review")
                          for n in self.steps[sid].get("needs", []))
                if bad:
                    self.state.set_step(run_id, sid, status="skipped", error="an upstream step did not succeed")
                else:
                    self.state.set_step(run_id, sid, status="not_run")
            rows = self.state.steps(run_id)
        if "rejected" in statuses:
            final = "rejected"
        elif "needs_review" in statuses:
            final = "needs_review"
        elif failed or "failed" in statuses:
            final = "failed"
        elif "waiting_approval" in statuses:
            final = "paused"
        elif all(r["status"] in DONE for r in rows.values()):
            final = "succeeded"
        else:
            final = "failed"
        self.state.set_run(run_id, final)
        return final

    def run_step(self, run_id, step):
        sid, t = step["id"], step["type"]
        ctx = self.context(run_id)
        if t == "approval":
            return self.approval_step(run_id, step, ctx)
        if t == "branch":
            try:
                result = bool(eval_expr(step["expr"], ctx))
            except WorkflowError as exc:
                return self.fail(run_id, sid, str(exc))
            take, drop = ("then", "else") if result else ("else", "then")
            for other in step.get(drop, []):
                self.state.set_step(run_id, other, status="skipped", error=f"branch {sid} took {take}")
            self.state.set_output(run_id, sid, {"result": result, "took": take})
            self.state.set_step(run_id, sid, status="succeeded", ended_at=utcnow())
            self.log(f"{sid}: branch -> {take}")
            return "succeeded"
        try:
            inputs = self.resolve(step, ctx)
        except WorkflowError as exc:
            return self.fail(run_id, sid, str(exc))
        key = self.idem_key(step, ctx, inputs)
        self.state.set_step(run_id, sid, idem_key=key)
        cached = effect_of(step) != "read" or "idempotency_key" in step
        if cached:
            hit = self.state.q("SELECT * FROM effects WHERE idem_key=?", (key,))
            if hit and hit[0]["status"] == "started" and not self.forced(run_id, sid):
                msg = self.review_message(sid)
                self.state.set_step(run_id, sid, status="needs_review", error=msg)
                self.log(msg)
                return "needs_review"
            if hit and hit[0]["status"] == "started":
                hit = []  # forced: the operator has reviewed it
            if hit:
                self.state.set_output(run_id, sid, json.loads(hit[0]["output"]), cached=True)
                self.state.set_step(run_id, sid, status="succeeded", ended_at=utcnow(),
                                    error=f"idempotent: already done in run {hit[0]['run_id']}")
                self.log(f"{sid}: skipped, idempotency key {key[:12]} already succeeded (run {hit[0]['run_id']})")
                return "succeeded"
        retry = step.get("retry", {}) or {}
        max_retries, backoff = int(retry.get("max", 0)), float(retry.get("backoff", 0))
        attempts = self.state.steps(run_id)[sid]["attempts"] or 0
        last = None
        if cached:  # written before dispatch: a crash from here on leaves 'started' behind as the evidence
            self.state.x("INSERT OR REPLACE INTO effects(idem_key, step_id, run_id, output, at, status) "
                         "VALUES(?,?,?,?,?,'started')", (key, sid, run_id, None, utcnow()))
        for i in range(max_retries + 1):
            attempts += 1
            self.state.set_step(run_id, sid, status="running", attempts=attempts, started_at=utcnow())
            try:
                output = self.dispatch(step, inputs, key if cached else None)  # no key, no effect record
            except StepTimeout as exc:
                if cached:  # the attempt may still be running or have acted: keep 'started', no retry
                    msg = f"{self.review_message(sid)} ({exc})"
                    self.state.set_step(run_id, sid, status="needs_review", ended_at=utcnow(), error=msg)
                    self.log(msg)
                    return "needs_review"
                last = f"StepTimeout: {exc}"
                self.log(f"{sid}: attempt {attempts} failed: {last}")
                if i < max_retries and backoff:
                    self.sleep(backoff * (2 ** i))
                continue
            except Exception as exc:  # a failing step is data, not a crash
                if cached and effect_of(step) != "read" and step.get("dedupes") is not True \
                        and not isinstance(exc, NotApplied):
                    # the attempt may have acted and only the reply was lost: keep 'started', no retry
                    msg = f"{self.review_message(sid)} ({type(exc).__name__}: {exc})"
                    self.state.set_step(run_id, sid, status="needs_review", ended_at=utcnow(), error=msg)
                    self.log(msg)
                    return "needs_review"
                last = f"{type(exc).__name__}: {exc}"
                self.log(f"{sid}: attempt {attempts} failed: {last}")
                if i < max_retries and backoff:
                    self.sleep(backoff * (2 ** i))
                continue
            # recording is outside the try: if it fails the effect stays 'started' and the error propagates
            self.state.set_output(run_id, sid, output)
            if cached:
                self.state.x("UPDATE effects SET output=?, at=?, status='done' WHERE idem_key=?",
                             (canon(output), utcnow(), key))
            self.state.set_step(run_id, sid, status="succeeded", ended_at=utcnow(), error=None)
            self.log(f"{sid}: succeeded (attempt {attempts})")
            return "succeeded"
        if cached:  # dispatch reported failure on every attempt, so nothing is awaiting review
            self.state.x("DELETE FROM effects WHERE idem_key=? AND status='started'", (key,))
        return self.fail(run_id, sid, last)

    def fail(self, run_id, sid, error):
        self.state.set_step(run_id, sid, status="failed", ended_at=utcnow(), error=str(error)[:2000])
        return "failed"

    def resolve(self, step, ctx):
        t = step["type"]
        if t == "cmd":
            return {"argv": [str(a) for a in render(step["argv"], ctx)],
                    "env": render(step.get("env", {}), ctx), "cwd": step.get("cwd")}
        if t == "python":
            return {"target": step["target"], "args": render(step.get("args", {}), ctx)}
        if t == "llm":
            return {"model": step.get("model", "claude-sonnet-5-5"), "prompt": render(step["prompt"], ctx),
                    "system": render(step.get("system"), ctx), "max_tokens": int(step.get("max_tokens", 1024))}
        return {}

    def idem_key(self, step, ctx, inputs):
        if "idempotency_key" in step:
            basis = render(step["idempotency_key"], ctx)
        else:
            basis = {"run": ctx["run"]["id"], "inputs": inputs}  # no key: once per run, not once ever
        return sha256(step["id"] + "\n" + canon(basis))

    def dispatch(self, step, inp, key=None):
        t, timeout = step["type"], step.get("timeout")
        if t == "cmd":
            env = dict(os.environ, **{k: str(v) for k, v in inp["env"].items()})
            if key:
                env["WORKFLOW_IDEMPOTENCY_KEY"] = key
            cwd = inp["cwd"] or str(Path(self.wf["_path"]).parent)
            try:
                p = subprocess.run(inp["argv"], capture_output=True, timeout=timeout, env=env, cwd=cwd)
            except subprocess.TimeoutExpired:
                raise StepTimeout(f"timed out after {timeout}s (process killed)")
            if p.returncode != 0:  # classified by the return code alone; stdout is not looked at
                err = decode_output(p.stderr, "replace").strip()[-300:]
                if p.returncode < 0:  # POSIX: killed by signal -returncode, it reported nothing
                    raise CmdSignalled(f"killed by signal {-p.returncode}: {err}")
                raise CmdExit(f"exit {p.returncode}: {err}")
            out = {"returncode": 0}
            for stream, data in (("stdout", p.stdout), ("stderr", p.stderr)):
                try:  # the output is passed on to later steps, so it is never altered to make it decode
                    out[stream] = decode_output(data)
                except UnicodeDecodeError as exc:
                    raise StepFailed(f"exit 0 but {stream} is not valid {exc.encoding} "
                                     f"(byte {exc.start}): output not passed on") from None
            stdout = out["stdout"]
            out["stdout"], out["stderr"] = stdout[-20000:], out["stderr"][-4000:]
            try:
                out["json"] = json.loads(stdout)
            except Exception:  # ValueError, or RecursionError on deep nesting: there is no JSON output
                pass
            return out
        if t == "python":
            fn = self.load_target(inp["target"])
            kwargs = dict(inp["args"])
            declares = declares_keyword(fn, "idempotency_key")
            if step.get("dedupes") is True and not declares:  # checked on the callable about to be called
                raise NotApplied(f"\"dedupes\": true but {inp['target']} as loaded for this attempt does not "
                                 "declare an idempotency_key parameter; it was not called")
            if key and declares:
                kwargs["idempotency_key"] = key
            return self.with_timeout(lambda: fn(**kwargs), timeout)
        if t == "llm":
            if self.client is None:
                raise NotApplied("llm step needs a client (--client-config, or Runner(client=...))")
            req = make_request(inp["model"], [{"role": "user", "content": inp["prompt"]}],
                               inp["system"], inp["max_tokens"])
            resp = self.with_timeout(lambda: self.client.call(req), timeout)
            get = (lambda k, d=None: resp.get(k, d)) if isinstance(resp, dict) else \
                (lambda k, d=None: getattr(resp, k, d))
            usage = get("usage")
            return {"text": get("text", ""), "stop_reason": get("stop_reason"),
                    "usage": usage if isinstance(usage, (dict, type(None))) else getattr(usage, "__dict__", str(usage)),
                    "cost_usd": get("cost_usd")}
        raise NotApplied(f"unknown type {t}")

    @staticmethod
    def with_timeout(fn, timeout):
        if not timeout:
            return fn()
        box = {}

        def target():
            try:
                box["v"] = fn()
            except BaseException as exc:
                box["e"] = exc
        th = threading.Thread(target=target, daemon=True)
        th.start()
        th.join(timeout)
        if th.is_alive():
            raise StepTimeout(f"timed out after {timeout}s (thread abandoned)")
        if "e" in box:
            raise box["e"]
        return box["v"]

    def approval_step(self, run_id, step, ctx):
        sid = step["id"]
        appr = self.state.approval(run_id, sid)
        now = self.clock()
        if appr is None:
            timeout = float(step.get("timeout", 86400))
            self.state.x("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (run_id, sid, "pending", utcnow(), now + timeout, None, None, None,
                          json.dumps(step.get("approvers", [])), int(step.get("forbid_self_approval", True))))
            try:
                shown = render(step.get("show", {}), ctx)
                message = render(step.get("message", f"Approve step {sid}?"), ctx)
            except WorkflowError as exc:
                shown, message = {"error": str(exc)}, f"Approve step {sid}?"
            req = {"run_id": run_id, "step_id": sid, "workflow": self.wf["name"], "message": message,
                   "show": shown, "approvers": step.get("approvers", []),
                   "requested_at": utcnow(),
                   "deadline": dt.datetime.fromtimestamp(now + timeout, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "on_timeout": "REJECTED",
                   "gates": [s["id"] for s in self.wf["steps"] if sid in ancestors(self.wf, s["id"])],
                   "approve": f"python workflow_runner.py approve --run {run_id} --step {sid} --by <role> --note <text>",
                   "reject": f"python workflow_runner.py reject --run {run_id} --step {sid} --by <role> --note <text>"}
            d = self.state.dir / "approvals" / run_id
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{sid}.request.json").write_text(json.dumps(req, indent=2), encoding="utf-8")
            self.state.set_step(run_id, sid, status="waiting_approval", started_at=utcnow())
            self.log(f"{sid}: waiting for approval -> {d / (sid + '.request.json')}")
            return "waiting_approval"
        if appr["status"] == "pending" and now > appr["deadline"]:
            resolve_approval(self.state, run_id, sid, "rejected", "timeout",
                             "deadline passed without a decision", clock=self.clock, _expired=True)
            appr = self.state.approval(run_id, sid)
        if appr["status"] == "approved":
            self.state.set_output(run_id, sid, {"approved_by": appr["decided_by"], "note": appr["note"],
                                                "decided_at": appr["decided_at"]})
            self.state.set_step(run_id, sid, status="succeeded", ended_at=utcnow(), error=None)
            return "succeeded"
        if appr["status"] == "rejected":
            self.state.set_step(run_id, sid, status="rejected", ended_at=utcnow(),
                                error=f"rejected by {appr['decided_by']}: {appr['note']}")
            return "rejected"
        self.state.set_step(run_id, sid, status="waiting_approval")
        return "waiting_approval"


def resolve_approval(state, run_id, sid, decision, by, note, clock=time.time, _expired=False):
    """Record an approve/reject decision with attribution. Raises WorkflowError on misuse."""
    if not by or not str(by).strip():
        raise WorkflowError("--by is required: every decision is attributed")
    appr = state.approval(run_id, sid)
    if appr is None:
        raise WorkflowError(f"no approval request for run {run_id} step {sid}")
    if appr["status"] != "pending":
        raise WorkflowError(f"already {appr['status']} by {appr['decided_by']}")
    if not _expired and clock() > appr["deadline"]:
        decision, by, note = "rejected", "timeout", f"deadline passed; late decision by {by} ignored"
    if decision == "approved":
        allowed = json.loads(appr["approvers"] or "[]")
        if allowed and by not in allowed:
            raise WorkflowError(f"'{by}' is not an allowed approver for {sid}: {allowed}")
        run = state.run(run_id)
        if appr["forbid_self"] and run and run["started_by"] == by:
            raise WorkflowError(f"'{by}' started this run and cannot approve it (separation of duties)")
    state.x("UPDATE approvals SET status=?, decided_by=?, note=?, decided_at=? WHERE run_id=? AND step_id=?",
            (decision, by, note, utcnow(), run_id, sid))
    d = state.dir / "approvals" / run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{sid}.decision.json").write_text(json.dumps(
        {"run_id": run_id, "step_id": sid, "decision": decision, "by": by, "note": note,
         "decided_at": utcnow()}, indent=2), encoding="utf-8")
    return decision


# ---------------------------------------------------------------- plan, graph, export
def plan_lines(wf, params):
    ctx = {"params": dict(wf.get("params", {}), **params), "run": {"id": "<run-id>", "started_by": "<by>"},
           "steps": {}}
    lines = [f"{'#':>3}  {'step':<22} {'type':<9} {'effect':<13} needs / key"]
    for i, sid in enumerate(topo_order(wf), 1):
        s = step_map(wf)[sid]
        try:
            r = Runner.__new__(Runner)
            inputs = Runner.resolve(r, s, ctx)
            key = Runner.idem_key(r, s, ctx, inputs)[:12] if s["type"] in ("cmd", "python", "llm") else "-"
        except WorkflowError:
            key = "(resolved at run time)"
        gate = ""
        if effect_of(s) == "irreversible":
            gates = [a for a in ancestors(wf, sid) if step_map(wf)[a]["type"] == "approval"]
            gate = f"  gated by {','.join(sorted(gates))}"
        lines.append(f"{i:>3}  {sid:<22} {s['type']:<9} {effect_of(s):<13} "
                     f"[{', '.join(s.get('needs', []))}] key={key}{gate}")
    return lines


def mermaid(wf) -> str:
    out = ["flowchart TD"]
    safe = lambda s: re.sub(r"[^A-Za-z0-9_]", "_", s)
    for s in wf["steps"]:
        sid, label = safe(s["id"]), f"{s['id']}<br/>{s['type']}"
        shape = {"approval": f"{sid}{{{{\"{label}\"}}}}", "branch": f"{sid}{{\"{label}\"}}"}.get(
            s["type"], f"{sid}[\"{label}\"]")
        out.append(f"  {shape}")
        if effect_of(s) == "irreversible":
            out.append(f"  class {sid} irreversible")
    for s in wf["steps"]:
        for n in s.get("needs", []):
            lab = ""
            src = step_map(wf).get(n, {})
            if src.get("type") == "branch":
                lab = "|then|" if s["id"] in src.get("then", []) else "|else|" if s["id"] in src.get("else", []) else ""
            out.append(f"  {safe(n)} -->{lab} {safe(s['id'])}")
        if goto_target(s):
            out.append(f"  {safe(s['id'])} -. on_fail .-> {safe(goto_target(s))}")
    out.append("  classDef irreversible fill:#fdd,stroke:#c00")
    return "\n".join(out) + "\n"


EXPORTERS = {"step-functions": "step-functions", "airflow": "airflow",
             "azure-data-factory": "azure-data-factory", "github-actions": "github-actions"}


def export(wf, target) -> str:
    folder = HERE / EXPORTERS[target] / "exporter.py"
    spec = importlib.util.spec_from_file_location(f"wfr_export_{target.replace('-', '_')}", folder)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.export(wf, sys.modules[__name__])


# ---------------------------------------------------------------- CLI
def parse_params(items):
    out = {}
    for it in items or []:
        if "=" not in it:
            raise WorkflowError(f"--param must be k=v, got '{it}'")
        k, v = it.split("=", 1)
        out[k] = v
    return out


def print_status(state, run_id=None):
    if not run_id:
        rows = state.q("SELECT * FROM runs ORDER BY started_at")
        for r in rows:
            print(f"{r['run_id']:<28} {r['workflow']:<20} {r['status']:<10} by {r['started_by']} {r['started_at']}")
        if not rows:
            print("no runs")
        return 0
    run = state.run(run_id)
    if not run:
        raise WorkflowError(f"no run '{run_id}'")
    print(f"run {run_id}  workflow {run['workflow']}  status {run['status']}  started by {run['started_by']}")
    for sid, r in state.steps(run_id).items():
        extra = r["error"] or ""
        appr = state.approval(run_id, sid)
        if appr and appr["decided_by"]:
            extra = f"{appr['status']} by {appr['decided_by']}: {appr['note'] or ''}"
        print(f"  {sid:<22} {r['status']:<17} attempts={r['attempts'] or 0} {extra}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="JSON-defined resumable workflow runner")
    ap.add_argument("command", choices=["validate", "plan", "run", "resume", "status", "approve", "reject",
                                        "graph", "export"])
    ap.add_argument("--workflow")
    ap.add_argument("--state-dir", default=".wfstate")
    ap.add_argument("--param", action="append")
    ap.add_argument("--run")
    ap.add_argument("--run-id")
    ap.add_argument("--step")
    ap.add_argument("--by", default=None)
    ap.add_argument("--note", default="")
    ap.add_argument("--client-config")
    ap.add_argument("--allow-changed", action="store_true")
    ap.add_argument("--force", action="append", default=[], metavar="STEP",
                    help="resume only: re-run a step in needs_review (repeatable)")
    ap.add_argument("--target", choices=sorted(EXPORTERS))
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    try:
        if a.force and a.command != "resume":
            raise WorkflowError(f"--force is for resume only (re-run a needs_review step of an existing run); "
                                f"it does nothing with {a.command}")
        if a.command in ("validate", "plan", "run", "resume", "graph", "export") and not a.workflow:
            raise WorkflowError("--workflow is required")
        wf = load_workflow(a.workflow) if a.workflow else None
        if a.command == "validate":
            errs = validate(wf)
            for e in errs:
                print(f"INVALID  {e}")
            for w in warnings(wf):
                print(f"WARN     {w}")
            print("ok" if not errs else f"{len(errs)} problem(s)")
            return 1 if errs else 0
        if wf is not None and a.command != "status":
            errs = validate(wf)
            if errs:
                raise WorkflowError("invalid workflow (run validate):\n  " + "\n  ".join(errs))
        if a.command == "plan":
            print("\n".join(plan_lines(wf, parse_params(a.param))))
            return 0
        if a.command == "graph":
            sys.stdout.write(mermaid(wf))
            return 0
        if a.command == "export":
            if not a.target:
                raise WorkflowError("--target is required")
            text = export(wf, a.target)
            if a.out:
                Path(a.out).write_text(text, encoding="utf-8")
                print(f"wrote {a.out} (NOT executed - review before use)")
            else:
                sys.stdout.write(text)
            return 0
        state = State(a.state_dir)
        try:
            return _stateful(a, wf, state)
        finally:
            state.db.close()
    except WorkflowError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _stateful(a, wf, state) -> int:
    if a.command == "status":
        return print_status(state, a.run)
    if a.command in ("approve", "reject"):
        if not (a.run and a.step and a.by):
            raise WorkflowError("--run, --step and --by are required")
        want = "approved" if a.command == "approve" else "rejected"
        got = resolve_approval(state, a.run, a.step, want, a.by, a.note)
        who = a.by if got == want else "timeout (deadline passed)"
        print(f"{a.step}: {got} by {who} - next: python workflow_runner.py resume --workflow <wf.json> --run {a.run}")
        return 0 if got == want else 1
    client = load_client(a.client_config)
    runner = Runner(wf, state, client=client)
    if a.command == "run":
        final = runner.start(parse_params(a.param), a.run_id, a.by or "operator")
    else:
        if not a.run:
            raise WorkflowError("--run is required")
        final = runner.resume(a.run, a.allow_changed, a.force)
    run_id = a.run or state.q("SELECT run_id FROM runs ORDER BY rowid DESC LIMIT 1")[0]["run_id"]
    print_status(state, run_id)
    if final == "paused":
        print(f"PAUSED - waiting for approval; see {Path(a.state_dir) / 'approvals' / run_id}")
    return 0 if final in ("succeeded", "paused") else 1


if __name__ == "__main__":
    sys.exit(main())
