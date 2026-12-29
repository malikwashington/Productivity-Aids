#!/usr/bin/env python3
"""ci.py - one config-driven stage runner that IS the pipeline, locally and in CI.

Answers "does it pass CI?" without pushing to find out: every CI system (GitHub Actions, Azure
DevOps, GitLab, Jenkins) only calls `python ci.py --event <event>`, and a developer runs the same
command on a laptop. Stages are argv lists (no shell), the environment is stripped to an allowlist,
so a local run and a CI run see the same inputs. Vendor YAML stays a thin wrapper; the pipeline logic
lives in ci.json, which is reviewed and versioned like code.

Stages use fixed verbs: setup, lint, test, build, scan, package, deploy, smoke, clean, doctor.
A stage is named "<verb>" or "<verb>:<suffix>" (e.g. "test:unit", "test:integration").

Usage:
    python ci.py [--config ci.json] --stage lint --stage test     run stages (plus their needs)
    python ci.py --event pull_request                             run the stages mapped to an event
    python ci.py --list                                           stages, needs, events
    python ci.py --event push --dry-run                           print the plan; run nothing
    python ci.py --stage doctor                                   built-in tool/config check
    python ci.py --preset python --list                           use a preset with no ci.json

Inputs:
    ci.json (see ci.example.json):
      preset           optional base preset name (presets/<name>.json); ci.json overrides it per stage
      env_allowlist    env var names/globs passed through from the caller (PATH, CI, RUNNER_* ...).
                       A glob never passes a credential-looking name (*TOKEN*, *SECRET*, *_KEY ...);
                       a stage that needs one lists it by exact name.
      env              fixed env values added for every stage (non-secret)
      default_timeout  seconds per step (default 900)
      reports_dir      where JUnit + summary go (default ci-reports)
      stages.<name>    {steps: [[argv...], ...], needs: [...], cwd, timeout, env, env_allowlist,
                        allow_failure, os: {windows|linux|darwin: {...overrides...}}}
      events.<event>   [stage names]   e.g. pull_request, push, release, schedule, local
    Tokens in argv/cwd/env: {python} (this interpreter), {root} (config folder), {os}, {reports}.
    --keep-going   run remaining stages after a failure (dependents of the failure still skip)
    --no-deps      run only the named stages, not their needs

Outputs:
    <reports_dir>/ci-junit.xml   one testcase per step
    <reports_dir>/ci-summary.md  a stage table; appended to $GITHUB_STEP_SUMMARY when that is set
    Step output is streamed to the console as it runs.

Exit codes: 0 all stages passed, 1 a stage failed, 2 bad config / unknown stage or event.
"""
from __future__ import annotations

import argparse
import copy
import fnmatch
import json
import math
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

VERBS = ("setup", "lint", "test", "build", "scan", "package", "deploy", "smoke", "clean", "doctor")
STAGE_KEYS = {"steps", "needs", "cwd", "timeout", "env", "env_allowlist", "allow_failure", "os", "description"}
# A process cannot start on Windows without these; they carry no project data.
PLATFORM_ENV = ("SYSTEMROOT", "COMSPEC", "PATHEXT", "WINDIR", "TEMP", "TMP") if os.name == "nt" else ("TMPDIR",)
DEFAULT_ALLOWLIST = ["PATH", "HOME", "USERPROFILE", "LANG", "LC_ALL", "CI"]
HERE = Path(__file__).resolve().parent
SENSITIVE = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|PRIVATE|_KEY$|^KEY_|APIKEY|_PAT$")


class ConfigError(Exception):
    pass


def os_key() -> str:
    s = platform.system().lower()
    return "windows" if s.startswith("win") else ("darwin" if s == "darwin" else "linux")


# ----------------------------------------------------------------------------- config

def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise ConfigError(f"cannot read {path}: {e}")
    except ValueError as e:
        raise ConfigError(f"{path}: invalid JSON ({e})")
    except RecursionError:
        raise ConfigError(f"{path}: invalid JSON (nested too deeply)")
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be an object")
    return data


def load_preset(name) -> dict:
    if not _is_name(name):
        raise ConfigError(f"preset must be a non-empty preset name, not {name!r}")
    avail = sorted(x.stem for x in (HERE / "presets").glob("*.json"))
    folded = [a for a in avail if a.lower() == name.lower()]
    if name not in avail and len(folded) == 1:  # exactly one preset matches ignoring case: use it
        name = folded[0]
    if name not in avail:  # a name, never a path
        raise ConfigError(f"unknown preset {name!r}; available: {', '.join(avail)}")
    data = read_json(HERE / "presets" / f"{name}.json")
    check_layer(data)
    return data


def merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if k == "stages":
            stages = out.setdefault("stages", {})
            for sname, sdef in v.items():
                if sdef is None:
                    stages.pop(sname, None)  # "test:e2e": null removes a preset stage
                else:
                    stages[sname] = copy.deepcopy(sdef)
        elif k == "events":
            out.setdefault("events", {}).update(copy.deepcopy(v))
        elif k == "env_allowlist":
            out["env_allowlist"] = sorted(set(out.get("env_allowlist", [])) | set(v))
        elif k == "env":
            out.setdefault("env", {}).update(v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def apply_os(stage: dict, osname: str) -> dict:
    s = {k: v for k, v in stage.items() if k != "os"}
    over = (stage.get("os") or {}).get(osname)
    if over:
        s.update(over)
    return s


def _argv_lists(steps) -> bool:
    # no NUL: a process argument cannot carry one, and Popen would raise instead of failing the step
    return isinstance(steps, list) and all(
        isinstance(st, list) and st and all(isinstance(a, str) and "\0" not in a for a in st) for st in steps)


def _is_name(x) -> bool:
    # every name and path in a config may reach the filesystem, a process or its environment: no NUL
    return isinstance(x, str) and x.strip() != "" and "\0" not in x


def _is_names(x) -> bool:
    return isinstance(x, list) and all(_is_name(n) for n in x)


def _seconds(x):
    """A positive, finite number of seconds, or None. A numeric string ("10") is read as before 15a6e0f's
    float() read it; a boolean is not a number of seconds."""
    if isinstance(x, bool) or not isinstance(x, (int, float, str)):
        return None
    try:
        v = float(x)
    except (ValueError, OverflowError):  # not a number, or an integer too large for a float
        return None
    return v if math.isfinite(v) and v > 0 else None


def _normalize(d: dict, empty: dict, seconds: tuple) -> None:
    """Read old shapes once, in place: null containers as empty (the old `or {}` reads), numeric-string
    timeouts as numbers, allow_failure 0/1 (or null) as a boolean."""
    for key, value in empty.items():
        if key in d and d[key] is None:
            d[key] = value
    for key in seconds:
        if key in d and _seconds(d[key]) is not None:
            d[key] = _seconds(d[key])
    if "allow_failure" in d and not isinstance(d["allow_failure"], bool) and d["allow_failure"] in (0, 1, None):
        d["allow_failure"] = bool(d["allow_failure"])


def _is_env(x) -> bool:
    return isinstance(x, dict) and all(
        _is_name(k) and "=" not in k
        and (isinstance(v, (int, float, bool)) or (isinstance(v, str) and "\0" not in v))
        for k, v in x.items())


ENV_RULE = "an object of NAME: value (string, number or boolean; no '=' in names)"


def _env_problem(x) -> str:
    """What is wrong with an env value, never printing a key or a value (a key can be `NAME=secret`)."""
    if not isinstance(x, dict):
        return f"a {type(x).__name__}"
    for k, v in x.items():
        if not (_is_name(k) and "=" not in k):
            return "a mapping with an invalid name" if isinstance(k, str) else f"a mapping with a {type(k).__name__} name"
        if not (isinstance(v, (int, float, bool)) or (isinstance(v, str) and "\0" not in v)):
            return f"a mapping whose {k!r} value is {'a string holding NUL' if isinstance(v, str) else 'a ' + type(v).__name__}"
    return "a mapping"


def check_layer(cfg: dict) -> None:
    """Top-level value types of one config layer (ci.json or a preset), checked before it is merged."""
    _normalize(cfg, {"env": {}, "env_allowlist": [], "events": {}}, ("default_timeout",))
    if cfg.get("preset", "") is None:
        del cfg["preset"]  # null preset: no preset, as before
    if "preset" in cfg and not _is_name(cfg["preset"]):
        raise ConfigError(f"preset must be a non-empty preset name, not {cfg['preset']!r}")
    if "stages" in cfg and not isinstance(cfg["stages"], dict):
        raise ConfigError("stages must be an object mapping stage names to stages")
    if "events" in cfg:
        events = cfg["events"]
        if not isinstance(events, dict):
            raise ConfigError("events must be an object mapping event names to lists of stage names")
        for ev, names in events.items():
            if not _is_name(ev):
                raise ConfigError(f"event {ev!r}: event names must not be empty")
            if not _is_names(names):
                raise ConfigError(f"event {ev!r} must map to a list of stage names, not {names!r}")
    if "env" in cfg and not _is_env(cfg["env"]):
        raise ConfigError(f"env must be {ENV_RULE}")
    if "env_allowlist" in cfg and not _is_names(cfg["env_allowlist"]):
        raise ConfigError("env_allowlist must be a list of variable names or globs")
    if "default_timeout" in cfg and _seconds(cfg["default_timeout"]) is None:
        raise ConfigError(f"default_timeout must be a positive number of seconds, not {cfg['default_timeout']!r}")
    if "reports_dir" in cfg and not _is_name(cfg["reports_dir"]):
        raise ConfigError(f"reports_dir must be a non-empty path, not {cfg['reports_dir']!r}")


def check_stage_values(name: str, where: str, d: dict) -> None:
    """Value types of one stage layer: the base stage, or one os override (where = "os.linux: ")."""
    _normalize(d, {"env": {}, "env_allowlist": []}, ("timeout",))
    if "steps" in d and not _argv_lists(d["steps"]):
        raise ConfigError(f"stage {name!r}: {where}steps must be a list of argv lists (no shell strings)")
    if "needs" in d and not (isinstance(d["needs"], list) and all(isinstance(n, str) for n in d["needs"])):
        raise ConfigError(f"stage {name!r}: {where}needs must be a list of stage names")
    rules = {
        "cwd": (lambda v: isinstance(v, str) and "\0" not in v and (v == "" or v.strip() != ""), "a path"),  # "" is the config folder
        "timeout": (lambda v: _seconds(v) is not None, "a positive number of seconds"),
        "env": (_is_env, ENV_RULE),
        "env_allowlist": (_is_names, "a list of variable names or globs"),
        "allow_failure": (lambda v: isinstance(v, bool), "true or false"),
        "description": (lambda v: not isinstance(v, (list, dict)), "text"),  # never read; any scalar ran
    }
    for key, (ok, rule) in rules.items():
        if key in d and not ok(d[key]):
            # env and env_allowlist can hold secrets (as values, or as keys and entries shaped NAME=secret): never print them
            shown = _env_problem(d[key]) if key == "env" else (
                f"a {type(d[key]).__name__}" if key == "env_allowlist" else repr(d[key]))
            raise ConfigError(f"stage {name!r}: {where}{key} must be {rule}, not {shown}")


def validate(cfg: dict) -> None:
    check_layer(cfg)
    stages = cfg.get("stages")
    if not isinstance(stages, dict) or not stages:
        raise ConfigError("config has no stages")
    for name, s in stages.items():
        if not _is_name(name):
            raise ConfigError(f"stage {name!r}: stage names must not be empty")
        verb = name.split(":", 1)[0]
        if verb not in VERBS:
            raise ConfigError(f"stage {name!r}: verb must be one of {', '.join(VERBS)} (optionally verb:suffix)")
        if not isinstance(s, dict):
            raise ConfigError(f"stage {name!r} must be an object")
        steps = s.get("steps")
        if steps is None or steps == []:
            raise ConfigError(f"stage {name!r} has no steps")
        unknown = set(s) - STAGE_KEYS
        if unknown:
            raise ConfigError(f"stage {name!r}: unknown key(s) {sorted(unknown)}")
        if s.get("os", {}) is None:
            s["os"] = {}  # read as no overrides, as `or {}` did
        oses = s.get("os", {})
        if not isinstance(oses, dict):
            raise ConfigError(f"stage {name!r}: os must be an object")
        for osname, over in oses.items():
            if osname not in ("windows", "linux", "darwin"):
                raise ConfigError(f"stage {name!r}: os override {osname!r} must be windows|linux|darwin")
            if not isinstance(over, dict):
                raise ConfigError(f"stage {name!r}: os.{osname} must be an object")
            if set(over) - (STAGE_KEYS - {"os"}):
                raise ConfigError(f"stage {name!r}: os.{osname} has unknown keys")
        for where, d in [("", s)] + [(f"os.{o}: ", v) for o, v in oses.items()]:
            check_stage_values(name, where, d)
            for dep in d.get("needs", []):
                if dep not in stages and dep != "doctor":
                    raise ConfigError(f"stage {name!r} needs unknown stage {dep!r}")
    for ev, names in cfg.get("events", {}).items():  # types checked by check_layer
        for n in names:
            if n not in stages and n != "doctor":
                raise ConfigError(f"event {ev!r} maps to unknown stage {n!r}")
    for view in (None, "windows", "linux", "darwin"):  # base, then every OS the config can name
        try:
            resolve_order(cfg, list(stages), with_deps=True, osname=view)
        except ConfigError as e:
            if not str(e).startswith("dependency cycle"):
                raise
            raise ConfigError(str(e).replace("dependency cycle", "dependency cycle (" + (f"os {view}" if view else "base") + ")", 1))


def require_steps(cfg: dict, order: list) -> None:
    """A selected stage with nothing to run on this OS must not pass: refuse before anything runs."""
    for name in order:
        if name == "doctor" and name not in cfg["stages"]:
            continue  # built in
        if not apply_os(cfg["stages"][name], os_key()).get("steps"):
            raise ConfigError(f"stage {name!r} has no steps on {os_key()}; "
                              f"remove it from that OS's event instead of emptying it")


def load_config(path, preset):
    if path is not None and Path(path).is_file():
        own = read_json(Path(path))
        root = Path(path).resolve().parent
    elif path is not None and preset is None:
        raise ConfigError(f"config not found: {path} (or pass --preset)")
    else:
        own, root = {}, Path.cwd()
    check_layer(own)  # merge() indexes these values, so their types are checked first
    name = preset if preset is not None else own.get("preset")
    cfg = merge(load_preset(name), own) if name is not None else own
    cfg.pop("preset", None)
    validate(cfg)
    return cfg, root


# ----------------------------------------------------------------------------- planning

def resolve_order(cfg: dict, wanted: list, with_deps: bool, osname="host") -> list:
    """osname: "host" (default) is this machine; None is the base config; else a named OS."""
    stages = cfg["stages"]
    osname = os_key() if osname == "host" else osname
    order, state = [], {}

    def deps(n):
        # the built-in doctor has no stage entry and no needs
        return apply_os(stages[n], osname).get("needs", []) if with_deps and n in stages else []

    def visit(root):
        # iterative so a long dependency chain cannot hit the interpreter's recursion limit
        if state.get(root) == "done":
            return
        state[root] = "active"
        stack = [(root, iter(deps(root)))]
        while stack:
            n, it = stack[-1]
            for d in it:
                if state.get(d) == "done":
                    continue
                if state.get(d) == "active":
                    chain = [x for x, _ in stack]
                    raise ConfigError("dependency cycle: " + " -> ".join(chain[chain.index(d):] + [d]))
                state[d] = "active"
                stack.append((d, iter(deps(d))))
                break
            else:
                stack.pop()
                state[n] = "done"
                order.append(n)

    for n in wanted:
        if n not in stages and n != "doctor":
            raise ConfigError(f"unknown stage {n!r}; known: {', '.join(stages)}")
        visit(n)
    return order


def subst(text: str, root: Path, reports: Path) -> str:
    return (text.replace("{python}", sys.executable).replace("{root}", str(root))
            .replace("{os}", os_key()).replace("{reports}", str(reports)))


def build_env(cfg: dict, stage: dict, root: Path, reports: Path, source=None) -> dict:
    source = os.environ if source is None else source
    patterns = list(DEFAULT_ALLOWLIST) + list(cfg.get("env_allowlist", [])) + list(stage.get("env_allowlist", []))
    exact = {p.upper() for p in patterns if not any(c in p for c in "*?[")}
    globs = [p.upper() for p in patterns if any(c in p for c in "*?[")]
    env = {}
    for k, v in source.items():
        ku = k.upper()
        if ku in PLATFORM_ENV or ku in exact:
            env[k] = v
        elif any(fnmatch.fnmatchcase(ku, g) for g in globs) and not SENSITIVE.search(ku):
            env[k] = v  # a glob never pulls in a credential-looking name; list those by exact name
    for k, v in list((cfg.get("env") or {}).items()) + list((stage.get("env") or {}).items()):
        env[str(k)] = subst(str(v), root, reports)
    env["CI_ENTRYPOINT"] = "1"
    return env


# ----------------------------------------------------------------------------- execution

def _group_kwargs() -> dict:
    """Start each step as its own process group so a timeout can reach its grandchildren."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _kill_tree(proc, grace: float = 5.0) -> None:
    """Stop the step and everything it started: SIGTERM the group, SIGKILL after `grace` seconds."""
    if os.name == "nt":  # untested here: no Windows host available
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    deadline = time.time() + grace
    while time.time() < deadline:
        proc.poll()  # reap the leader so a zombie does not keep the group alive
        try:
            os.killpg(proc.pid, 0)  # group still has members
        except (ProcessLookupError, PermissionError):
            return
        time.sleep(0.05)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _term_signals() -> list:
    if os.name == "nt":
        return []
    return [s for s in (signal.SIGTERM, getattr(signal, "SIGHUP", None)) if s is not None]


def run_step(argv: list, cwd: Path, env: dict, timeout: float, quiet: bool) -> dict:
    exe = shutil.which(argv[0], path=env.get("PATH")) or argv[0]
    started = time.time()
    tail = []

    # The step runs in its own session, so a SIGTERM/SIGHUP sent to ci.py (a CI job cancel) no longer
    # reaches it. Until the step's pid is registered the handler only records the signal; after that it
    # raises SystemExit(128+n) and the cleanup below kills the group.
    term = _term_signals()
    guarded = term + ([signal.SIGINT] if term else [])
    saved = {}
    state = {"proc": None, "pending": 0}

    def on_signal(signum, _frame):
        state["pending"] = signum
        if state["proc"] is not None:
            raise SystemExit(128 + signum)

    def stop():
        # Mask every interrupt first so a second one cannot cut the SIGTERM/SIGKILL sequence short.
        for sig in guarded:
            try:
                saved.setdefault(sig, signal.signal(sig, signal.SIG_IGN))
                signal.signal(sig, signal.SIG_IGN)
            except ValueError:
                break
        _kill_tree(state["proc"])
        state["proc"].wait()

    for sig in term:
        try:
            saved[sig] = signal.signal(sig, on_signal)
        except ValueError:  # not the main thread: cannot install handlers
            break
    try:
        if state["pending"]:
            raise SystemExit(128 + state["pending"])
        try:
            proc = subprocess.Popen([exe] + argv[1:], cwd=str(cwd), env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **_group_kwargs())
        except (OSError, ValueError) as e:  # ValueError: an argument or env entry the OS cannot take
            return {"code": 127, "seconds": 0.0, "output": f"cannot start {argv[0]!r}: {e}", "timed_out": False}
        state["proc"] = proc
        try:
            if state["pending"]:
                raise SystemExit(128 + state["pending"])

            def pump():
                for raw in proc.stdout:
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    tail.append(line)
                    if len(tail) > 200:
                        del tail[0]
                    if not quiet:
                        print(f"    | {line}", flush=True)

            t = threading.Thread(target=pump, daemon=True)
            t.start()
            timed_out = False
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                stop()
            t.join(5)
            if not t.is_alive():
                proc.stdout.close()
        except BaseException:
            # Ctrl-C, SIGTERM or any error: the step is in its own group, so stop it here.
            stop()
            raise
    finally:
        for sig, old in saved.items():
            signal.signal(sig, old)
    code = proc.returncode if not timed_out else 124
    return {"code": code, "seconds": round(time.time() - started, 3), "output": "\n".join(tail), "timed_out": timed_out}


def doctor(cfg: dict, root: Path, reports: Path) -> list:
    """Built-in doctor: config is valid (already), every step's tool resolves, cwds exist."""
    results = []
    print(f"doctor: python {platform.python_version()} on {os_key()}; config ok; {len(cfg['stages'])} stage(s)")
    seen = set()
    for name, raw in cfg["stages"].items():
        s = apply_os(raw, os_key())
        env = build_env(cfg, s, root, reports)
        cwd = Path(subst(s.get("cwd", "."), root, reports))
        cwd = cwd if cwd.is_absolute() else root / cwd
        if not cwd.is_dir():
            results.append({"stage": "doctor", "name": f"{name}: cwd", "code": 1, "seconds": 0,
                            "output": f"cwd missing: {cwd}"})
            print(f"  MISSING  {name}: cwd {cwd}")
        for argv in s.get("steps", []):
            tool = subst(argv[0], root, reports)
            if tool in seen:
                continue
            seen.add(tool)
            found = shutil.which(tool, path=env.get("PATH"))
            print(f"  {'ok     ' if found else 'MISSING'}  {tool}" + (f"  -> {found}" if found else f"  (needed by {name})"))
            results.append({"stage": "doctor", "name": f"tool {tool}", "code": 0 if found else 1, "seconds": 0,
                            "output": "" if found else f"{tool} not on the allowlisted PATH"})
    return results


def execute(cfg: dict, root: Path, order: list, reports: Path, dry_run: bool, keep_going: bool,
            quiet: bool) -> list:
    results, failed = [], set()
    for name in order:
        if name == "doctor" and name not in cfg["stages"]:
            if dry_run:
                print("[doctor] built-in tool and config check")
                continue
            results.extend(doctor(cfg, root, reports))
            if any(r["code"] for r in results if r["stage"] == "doctor"):
                failed.add(name)
            continue
        s = apply_os(cfg["stages"][name], os_key())
        blocked = [d for d in s.get("needs", []) if d in failed]
        if blocked or (failed and not keep_going):
            why = f"needs failed stage {blocked[0]}" if blocked else "an earlier stage failed"
            print(f"[{name}] SKIPPED ({why})")
            results.append({"stage": name, "name": "(stage)", "code": None, "seconds": 0, "output": why})
            if blocked:
                failed.add(name)
            continue
        cwd = Path(subst(s.get("cwd", "."), root, reports))
        cwd = cwd if cwd.is_absolute() else (root / cwd)
        env = build_env(cfg, s, root, reports)
        timeout = float(s.get("timeout", cfg.get("default_timeout", 900)))
        steps = [[subst(a, root, reports) for a in argv] for argv in s.get("steps", [])]
        if dry_run:
            print(f"[{name}] cwd={cwd} timeout={int(timeout)}s env={','.join(sorted(env))}")
            for argv in steps:
                print("    $ " + " ".join(argv))
            continue
        if not cwd.is_dir():
            raise ConfigError(f"stage {name!r}: cwd does not exist: {cwd}")
        print(f"[{name}] {len(steps)} step(s) in {cwd}", flush=True)
        stage_failed = False
        for i, argv in enumerate(steps, 1):
            print(f"  $ {' '.join(argv)}", flush=True)
            r = run_step(argv, cwd, env, timeout, quiet)
            r.update({"stage": name, "name": f"{i}: {' '.join(argv)}"[:200], "allow_failure": bool(s.get("allow_failure"))})
            results.append(r)
            if r["code"] != 0:
                note = "timed out" if r.get("timed_out") else f"exit {r['code']}"
                if s.get("allow_failure"):
                    print(f"  ! step failed ({note}); allow_failure is set, continuing")
                    continue
                print(f"  X step failed ({note})")
                stage_failed = True
                break
        if stage_failed:
            failed.add(name)
            print(f"[{name}] FAILED")
        else:
            print(f"[{name}] passed")
    return results


# ----------------------------------------------------------------------------- reports

def write_junit(path: Path, suite: str, results: list) -> None:
    cases = results
    fails = sum(1 for r in cases if r["code"] not in (0, None) and not r.get("allow_failure"))
    skipped = sum(1 for r in cases if r["code"] is None)
    total = sum(float(r.get("seconds") or 0) for r in cases)
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<testsuite name={quoteattr(suite)} tests="{len(cases)}" failures="{fails}" skipped="{skipped}" '
             f'time="{total:.3f}">']
    for r in cases:
        lines.append(f'  <testcase classname={quoteattr(r["stage"])} name={quoteattr(r["name"])} '
                     f'time="{float(r.get("seconds") or 0):.3f}">')
        if r["code"] is None:
            lines.append(f'    <skipped message={quoteattr(r.get("output") or "")}/>')
        elif r["code"] != 0 and not r.get("allow_failure"):
            lines.append(f'    <failure message="exit {r["code"]}">{escape(r.get("output") or "")}</failure>')
        lines.append("  </testcase>")
    lines.append("</testsuite>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def summary_md(results: list, title: str) -> str:
    by_stage = {}
    for r in results:
        by_stage.setdefault(r["stage"], []).append(r)
    rows = []
    for stage, rs in by_stage.items():
        if any(r["code"] is None for r in rs):
            status = "skipped"
        elif any(r["code"] != 0 and not r.get("allow_failure") for r in rs):
            status = "**failed**"
        elif any(r["code"] != 0 for r in rs):
            status = "passed (allowed failure)"
        else:
            status = "passed"
        secs = sum(float(r.get("seconds") or 0) for r in rs)
        rows.append(f"| `{stage}` | {status} | {len([r for r in rs if r['name'] != '(stage)'])} | {secs:.1f}s |")
    ok = not any(r["code"] not in (0, None) and not r.get("allow_failure") for r in results)
    head = f"## {title}: {'passed' if ok else 'FAILED'}\n\n| Stage | Result | Steps | Time |\n|---|---|---|---|\n"
    return head + "\n".join(rows) + "\n"


# ----------------------------------------------------------------------------- main

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Config-driven CI stage runner (the same locally and in CI).")
    ap.add_argument("--config", default=None, help="ci.json (default: ./ci.json if present)")
    ap.add_argument("--preset", help="use presets/<name>.json as the base")
    ap.add_argument("--stage", action="append", default=[])
    ap.add_argument("--event")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-deps", action="store_true")
    ap.add_argument("--keep-going", action="store_true")
    ap.add_argument("--quiet", action="store_true", help="do not stream step output (still in JUnit)")
    ap.add_argument("--reports-dir")
    args = ap.parse_args(argv)
    try:
        # a value the user typed is never treated as "not given", even an empty one
        for flag, value in (("--config", args.config), ("--preset", args.preset), ("--event", args.event),
                            ("--reports-dir", args.reports_dir)):
            if value is not None and not value.strip() and not (flag == "--reports-dir" and value == ""):
                raise ConfigError(f"{flag} must not be empty")
            if value is not None and "\0" in value:
                raise ConfigError(f"{flag} must not contain a NUL character")
        cfg_path = args.config if args.config is not None else ("ci.json" if Path("ci.json").is_file() else None)
        if cfg_path is None and args.preset is None:
            raise ConfigError("no ci.json here; pass --config or --preset")
        cfg, root = load_config(cfg_path, args.preset)
        if args.list:
            print("stages:")
            for n, s in cfg["stages"].items():
                here = apply_os(s, os_key())
                needs = f"  needs: {', '.join(here['needs'])}" if here.get("needs") else ""
                if here.get("needs", []) != s.get("needs", []):  # this OS overrides the base value
                    needs = f"  (base: {', '.join(s.get('needs', [])) or 'none'})" + needs
                print(f"  {n:<22} {len(here.get('steps', []))} step(s){needs}")
            print("events:")
            for ev, names in (cfg.get("events") or {}).items():
                print(f"  {ev:<22} {', '.join(names)}")
            return 0
        wanted = list(args.stage)
        if args.event is not None:
            events = cfg.get("events") or {}
            if args.event not in events:
                raise ConfigError(f"unknown event {args.event!r}; known: {', '.join(events) or '(none)'}")
            wanted += events[args.event]
        if not wanted:
            raise ConfigError("nothing to run: pass --stage, --event or --list")
        order = resolve_order(cfg, wanted, with_deps=not args.no_deps)
        require_steps(cfg, order)
        reports = Path(args.reports_dir or cfg.get("reports_dir", "ci-reports"))
        reports = reports if reports.is_absolute() else root / reports
        print(f"ci: {os_key()} plan: {' -> '.join(order)}" + ("  (dry run)" if args.dry_run else ""))
        if not args.dry_run:
            try:
                reports.mkdir(parents=True, exist_ok=True)
            except (OSError, ValueError) as e:  # ValueError: a path the OS cannot take (NUL)
                raise ConfigError(f"reports_dir {str(reports)!r} cannot be created: {e}")
        results = execute(cfg, root, order, reports, args.dry_run, args.keep_going, args.quiet)
    except ConfigError as e:
        print(f"ci: config error: {e}", file=sys.stderr)
        return 2
    if args.dry_run:
        return 0
    write_junit(reports / "ci-junit.xml", "ci", results)
    md = summary_md(results, f"ci ({args.event if args.event is not None else ', '.join(args.stage)})")
    (reports / "ci-summary.md").write_text(md, encoding="utf-8")
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as fh:
            fh.write(md + "\n")
    bad = [r for r in results if r["code"] not in (0, None) and not r.get("allow_failure")]
    skipped = [r for r in results if r["code"] is None]
    print(f"ci: {'FAILED' if bad or skipped else 'passed'}; reports in {reports}")
    return 1 if bad or skipped else 0


if __name__ == "__main__":
    sys.exit(main())
