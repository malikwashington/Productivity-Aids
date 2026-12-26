#!/usr/bin/env python3
"""demo.py - the 60-second proof: nothing -> a generated repo whose own CI passes and whose service
answers its smoke probes, offline, timed.

Answers "how long from a blank folder to a green, probed, verifiable project?". For each recipe:
    full   (service recipes)  forge new --apply --run-post (git init, secrets scan, the recipe's verify)
                              -> python ci.py --stage test -> start the service on an ephemeral port
                              -> the generated smoke probes against it -> forge verify (must be clean)
    light  (other recipes)    forge new --apply -> python ci.py --stage lint --stage test -> forge verify
    post   (static-docs)      forge new --apply --run-post (its pages are built by post steps) -> forge verify
Everything runs in a temp folder that is deleted afterwards (--keep to look inside).

Usage:
    python demo.py                          api-python (full), data-pipeline, agent-tool-mcp (light)
    python demo.py --all                    every shipped recipe (api-node needs node on PATH)
    python demo.py --recipe rag-app [--full] [--keep] [--budget 60]

Outputs:
    one line per step with its time, then a table: recipe, mode, seconds, result

Exit codes: 0 every recipe passed within the budget, 1 a step failed or the budget was exceeded,
            2 bad input.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
FORGE = HERE / "forge.py"
DEFAULT = [("api-python", "full"), ("data-pipeline", "light"), ("agent-tool-mcp", "light")]
EVERY = DEFAULT + [("api-node", "full"), ("rag-app", "light"), ("static-docs", "post")]
SERVE = {"api-python": ["{python}", "src/service.py", "--config", "service.json", "--port", "{port}"],
         "api-node": ["node", "src/service.js", "--config", "service.json", "--port", "{port}"]}
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy")


def env() -> dict:
    e = {k: v for k, v in os.environ.items() if k not in PROXY_VARS}
    e.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
    return e


def step(label: str, argv, cwd: Path, log: list, timeout: int = 300) -> bool:
    t0 = time.monotonic()
    p = subprocess.run([str(a) for a in argv], cwd=str(cwd), env=env(), stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=timeout)
    secs = time.monotonic() - t0
    ok = p.returncode == 0
    print(f"    {'ok  ' if ok else 'FAIL'} {secs:6.1f}s  {label}")
    log.append({"step": label, "ok": ok, "seconds": round(secs, 2)})
    if not ok:
        for line in p.stdout.decode("utf-8", "replace").strip().splitlines()[-30:]:
            print(f"           | {line}")
    return ok


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve_and_probe(recipe: str, project: Path, log: list) -> bool:
    """Start the generated service on an ephemeral port and run the generated probes against it."""
    t0 = time.monotonic()
    port = free_port()
    argv = [a.replace("{python}", sys.executable).replace("{port}", str(port)) for a in SERVE[recipe]]
    proc = subprocess.Popen(argv, cwd=str(project), env=env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    live = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        deadline = time.monotonic() + 15
        while True:
            try:
                if opener.open(live + "/healthz", timeout=1).status == 200:
                    break
            except OSError:
                pass
            if proc.poll() is not None or time.monotonic() > deadline:
                print(f"    FAIL         service never became ready on {live}")
                log.append({"step": "serve", "ok": False, "seconds": round(time.monotonic() - t0, 2)})
                return False
            time.sleep(0.1)
        print(f"    ok   {time.monotonic() - t0:6.1f}s  service up on {live} ({' '.join(SERVE[recipe][:2])})")
        probes = (project / "ops/smoke/probes.json").read_text(encoding="utf-8").replace("http://127.0.0.1:8080", live)
        live_cfg = project / "ci-reports" / "probes.live.json"
        live_cfg.parent.mkdir(exist_ok=True)
        live_cfg.write_text(probes, encoding="utf-8")
        return step("smoke probes (healthz, readyz, version)",
                    [sys.executable, "ops/smoke/smoke_probe.py", "run", "--config", live_cfg], project, log)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def prove(recipe: str, mode: str, root: Path, registry: str = None) -> dict:
    name = {"api-python": "orders-api", "api-node": "orders-web", "data-pipeline": "sales-feed",
            "agent-tool-mcp": "item-tools", "rag-app": "policy-answers", "static-docs": "ops-handbook"}.get(recipe, "demo-project")
    project = root / name
    forge = [sys.executable, FORGE] + (["--registry", registry] if registry else [])
    log: list = []
    print(f"  {recipe} ({mode}) -> {project}")
    t0 = time.monotonic()
    ok = True
    if mode == "full":
        ok = step("forge new --apply --run-post (git init, secrets scan, ci.py --event pull_request)",
                  forge + ["new", "--recipe", recipe, "--name", name, "--out", project, "--apply", "--run-post"], root, log)
        ok = ok and step("python ci.py --stage test", [sys.executable, "ci.py", "--stage", "test"], project, log)
        ok = ok and serve_and_probe(recipe, project, log)
    elif mode == "post":
        ok = step("forge new --apply --run-post (adr index, handover build, secrets scan, ci.py)",
                  forge + ["new", "--recipe", recipe, "--name", name, "--out", project, "--apply", "--run-post"], root, log)
    else:
        ok = step("forge new --apply", forge + ["new", "--recipe", recipe, "--name", name, "--out", project, "--apply"], root, log)
        ok = ok and step("python ci.py --stage lint --stage test",
                         [sys.executable, "ci.py", "--stage", "lint", "--stage", "test"], project, log)
    ok = ok and step("forge verify (clean: no hand-edits, no drift)", forge + ["verify", "--project", project], root, log)
    secs = time.monotonic() - t0
    print(f"  {recipe}: {'PASSED' if ok else 'FAILED'} in {secs:.1f}s")
    return {"recipe": recipe, "mode": mode, "ok": ok, "seconds": round(secs, 1), "steps": log, "project": str(project)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--recipe", action="append", default=[])
    ap.add_argument("--full", action="store_true", help="with --recipe: run the full proof (service recipes)")
    ap.add_argument("--budget", type=float, default=60.0, help="seconds allowed per recipe")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--registry")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    if a.recipe:
        plan = [(r, "full" if (a.full and r in SERVE) else dict(EVERY).get(r, "light")) for r in a.recipe]
    else:
        plan = EVERY if a.all else DEFAULT
    plan = [(r, m) for r, m in plan if not (r == "api-node" and shutil.which("node") is None)]
    root = Path(tempfile.mkdtemp(prefix="forge-demo-"))
    print(f"demo: {len(plan)} recipe(s), budget {a.budget:.0f}s each, offline, in {root}")
    results = []
    try:
        for r, m in plan:
            results.append(prove(r, m, root, a.registry))
    finally:
        if not a.keep:
            shutil.rmtree(root, ignore_errors=True)
    print("\n  recipe            mode    seconds  result")
    for r in results:
        verdict = "PASS" if r["ok"] and r["seconds"] <= a.budget else ("OVER BUDGET" if r["ok"] else "FAIL")
        print(f"  {r['recipe']:<17} {r['mode']:<7} {r['seconds']:>7.1f}  {verdict}")
    if a.json:
        Path(a.json).write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0 if all(r["ok"] and r["seconds"] <= a.budget for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
