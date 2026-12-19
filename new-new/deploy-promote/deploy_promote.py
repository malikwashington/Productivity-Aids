#!/usr/bin/env python3
"""deploy_promote.py - build once, promote the same artifact digest through ordered environments.

Answers "is the thing going to prod byte-for-byte the thing that passed in test?": an artifact is
identified only by its sha256 digest, and it may enter an environment only after that same digest
was recorded healthy in the required predecessor environment. Every attempt (healthy, failed,
rolled back) is appended to ledger.jsonl, so "what is deployed where, since when, by whom" is a
file read, not an archaeology exercise.

Usage:
    python deploy_promote.py plan     --config promote.json --artifact <sha256> --to <env>
                                      [--version V] [--approved-by NAME ...] [--who NAME]
    python deploy_promote.py apply    --config promote.json --artifact <sha256> --to <env>
                                      [--version V] [--approved-by NAME ...] [--who NAME]
                                      [--commit SHA] [--committer NAME] [--change-ref ID]
                                      [--no-hooks] [--apply]
    python deploy_promote.py status   --config promote.json [--json]
    python deploy_promote.py rollback --config promote.json --env <env> [--to <sha256>]
                                      [--who NAME] [--apply]

Inputs:
    --config       promote.json (see promote.example.json): ordered `envs` (name, predecessor,
                   approvals_required, checks), the `deploy` and `smoke` argv lists with
                   {digest} / {env} / {version} placeholders, and optional ledger / lock paths.
    --artifact     the artifact digest, 64 hex characters, with or without a "sha256:" prefix.
    --approved-by  one per approver. Distinct names are counted; the deployer (--who) never
                   counts as their own approver.
    checks         preflight-style gates per env: {"path_exists": "<path>"} or
                   {"command": [argv...]} (must exit 0). Paths resolve beside the config.

Outputs:
    plan           the gate-by-gate decision; nothing is run except the read-only checks.
    apply          previews (same as plan) unless --apply. With --apply: take the lock file
                   (refuse if held), run deploy, run smoke, append to ledger.jsonl. A failed
                   smoke rolls back to the env's last healthy digest and records both entries.
    status         the current and last-healthy digest per env.
    rollback       redeploy the last healthy digest (or --to) in one env, then smoke it.
    Hooks (apply --apply, unless --no-hooks):
                   ../change-window/change_window.py check --env <env>   before the deploy
                   ../deploy-evidence/deploy_evidence.py record ...      after the deploy
                   used only if present; otherwise skipped with a note.

Exit codes: 0 allowed / deployed healthy, 1 refused or failed (or rolled back), 2 bad input.
Standard library only. Commands run with shell=False; the config is argv, never a shell string.
"""
from __future__ import annotations

import argparse
import datetime as dt
import getpass
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

LEDGER_VERSION = "0.1.0"
DIGEST_RE = re.compile(r"^(?:sha256:)?([0-9a-fA-F]{64})$")
HERE = Path(__file__).resolve().parent
DEFAULT_TIMEOUT = 900


class ConfigError(Exception):
    """Bad input or config: exit 2."""


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalise_digest(value: str) -> str:
    m = DIGEST_RE.match((value or "").strip())
    if not m:
        raise ConfigError("artifact must be a sha256 digest (64 hex chars, optional 'sha256:' prefix): %r" % value)
    return m.group(1).lower()


def default_who() -> str:
    try:
        return getpass.getuser()
    except Exception:  # pragma: no cover - platform dependent
        return "unknown"


# --------------------------------------------------------------------------- config

def load_config(path: str) -> dict:
    p = Path(path)
    if not p.is_file():
        raise ConfigError("config not found: %s" % path)
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ConfigError("config is not valid JSON: %s" % exc)
    envs = cfg.get("envs")
    if not isinstance(envs, list) or not envs:
        raise ConfigError("config needs a non-empty `envs` list")
    names = []
    for e in envs:
        if not isinstance(e, dict) or not e.get("name"):
            raise ConfigError("every env needs a `name`")
        if e["name"] in names:
            raise ConfigError("duplicate env: %s" % e["name"])
        pred = e.get("predecessor")
        if pred is not None and pred not in names:
            raise ConfigError("env %s: predecessor %r must be declared earlier in `envs`" % (e["name"], pred))
        if not isinstance(e.get("approvals_required", 0), int) or e.get("approvals_required", 0) < 0:
            raise ConfigError("env %s: approvals_required must be a non-negative integer" % e["name"])
        for c in e.get("checks", []):
            if not isinstance(c, dict) or not (("path_exists" in c) ^ ("command" in c)):
                raise ConfigError("env %s: each check needs exactly one of path_exists / command" % e["name"])
            if "command" in c and not _is_argv(c["command"]):
                raise ConfigError("env %s: check command must be a non-empty list of strings" % e["name"])
        names.append(e["name"])
    for key in ("deploy", "smoke"):
        if not _is_argv(cfg.get(key)):
            raise ConfigError("config `%s` must be a non-empty argv list of strings" % key)
    base = p.resolve().parent
    cfg["_base"] = base
    cfg["_ledger"] = base / cfg.get("ledger", "ledger.jsonl")
    cfg["_lock"] = base / cfg.get("lock", ".promote.lock")
    cfg["_evidence"] = base / cfg.get("evidence_ledger", "evidence.jsonl")
    cfg["_timeout"] = int(cfg.get("timeout_seconds", DEFAULT_TIMEOUT))
    return cfg


def _is_argv(v) -> bool:
    return isinstance(v, list) and bool(v) and all(isinstance(x, str) for x in v)


def env_cfg(cfg: dict, name: str) -> dict:
    for e in cfg["envs"]:
        if e["name"] == name:
            return e
    raise ConfigError("unknown env %r (declared: %s)" % (name, ", ".join(e["name"] for e in cfg["envs"])))


def render(argv: list, **values) -> list:
    out = []
    for arg in argv:
        for k, v in values.items():
            arg = arg.replace("{%s}" % k, str(v))
        out.append(arg)
    return out


# --------------------------------------------------------------------------- ledger

def read_ledger(path: Path) -> list:
    if not path.is_file():
        return []
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            raise ConfigError("%s line %d is not valid JSON" % (path, n))
    return rows


def append_ledger(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def healthy_in(rows: list, env: str, digest: str) -> bool:
    return any(r.get("env") == env and r.get("digest") == digest and r.get("result") == "healthy" for r in rows)


def last_healthy(rows: list, env: str, exclude: str = "") -> dict:
    for r in reversed(rows):
        if r.get("env") == env and r.get("result") == "healthy" and r.get("digest") != exclude:
            return r
    return {}


def current(rows: list, env: str) -> dict:
    for r in reversed(rows):
        if r.get("env") == env:
            return r
    return {}


# --------------------------------------------------------------------------- gates

def run_argv(argv: list, timeout: int, cwd: Path) -> tuple:
    try:
        p = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, shell=False)
        return p.returncode, (p.stdout or "")[-2000:] + (p.stderr or "")[-2000:]
    except FileNotFoundError:
        return 127, "command not found: %s" % argv[0]
    except subprocess.TimeoutExpired:
        return 124, "timed out after %ss" % timeout


def evaluate(cfg: dict, digest: str, to: str, approvers: list, who: str, version: str) -> list:
    """Return a list of (gate, ok, detail). Read-only: runs only the env's checks."""
    e = env_cfg(cfg, to)
    rows = read_ledger(cfg["_ledger"])
    gates = []
    pred = e.get("predecessor")
    if pred:
        ok = healthy_in(rows, pred, digest)
        gates.append(("predecessor", ok, "%s recorded healthy in %s" % (digest[:12], pred) if ok
                      else "%s has no healthy record in %s - promote there first" % (digest[:12], pred)))
    else:
        gates.append(("predecessor", True, "%s is the entry environment" % to))
    need = int(e.get("approvals_required", 0))
    distinct = sorted({a.strip() for a in approvers if a.strip()} - {who})
    self_note = " (deployer %s not counted)" % who if who in approvers else ""
    gates.append(("approvals", len(distinct) >= need,
                  "%d of %d required%s: %s" % (len(distinct), need, self_note, ", ".join(distinct) or "none")))
    for c in e.get("checks", []):
        name = c.get("name") or c.get("path_exists") or " ".join(c.get("command", []))
        if "path_exists" in c:
            target = cfg["_base"] / render([c["path_exists"]], digest=digest, env=to, version=version)[0]
            gates.append(("check:" + name, target.exists(), "path %s %s" % (target, "exists" if target.exists() else "missing")))
        else:
            rc, _ = run_argv(render(c["command"], digest=digest, env=to, version=version), cfg["_timeout"], cfg["_base"])
            gates.append(("check:" + name, rc == 0, "exit %d" % rc))
    return gates


def print_gates(gates: list) -> bool:
    allowed = all(ok for _, ok, _ in gates)
    for gate, ok, detail in gates:
        print("  %-5s %-22s %s" % ("ok" if ok else "FAIL", gate, detail))
    return allowed


# --------------------------------------------------------------------------- lock

def acquire_lock(path: Path, who: str, env: str) -> None:
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        held = path.read_text(encoding="utf-8", errors="replace").strip()
        raise RuntimeError("lock held: %s (%s). Delete it only after confirming no deploy is running." % (path, held))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"who": who, "env": env, "pid": os.getpid(), "since": now()}))


def release_lock(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


# --------------------------------------------------------------------------- hooks

def sibling(name: str, script: str) -> Path:
    return HERE.parent / name / script


def hook_change_window(cfg: dict, env: str) -> bool:
    """True when the deploy may proceed."""
    script = sibling("change-window", "change_window.py")
    if not script.is_file():
        print("note: ../change-window not present; change-window check skipped")
        return True
    argv = [sys.executable, str(script), "check", "--env", env] + list(cfg.get("hooks", {}).get("change_window_args", []))
    rc, out = run_argv(argv, 120, script.parent)
    if rc == 0:
        print("change-window: open for %s" % env)
        return True
    if rc == 1:
        print("REFUSED: change-window is closed for %s\n%s" % (env, out.strip()))
        return False
    print("note: change-window check exited %d (not a decision); skipped" % rc)
    return True


def hook_evidence(cfg: dict, record: dict) -> None:
    script = sibling("deploy-evidence", "deploy_evidence.py")
    if not script.is_file():
        print("note: ../deploy-evidence not present; evidence record skipped")
        return
    fd, tmp = tempfile.mkstemp(suffix=".json", prefix="promote-evidence-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(record, fh)
        rc, out = run_argv([sys.executable, str(script), "record", "--from-json", tmp,
                            "--ledger", str(cfg["_evidence"])], 120, script.parent)
        if rc == 0:
            print("evidence: recorded in %s" % cfg["_evidence"])
        else:
            print("WARNING: deploy-evidence record exited %d; the deploy ledger entry stands\n%s" % (rc, out.strip()))
    finally:
        os.unlink(tmp)


def evidence_record(cfg, args, digest, approvers, result, deployed_at, gated_at=None) -> dict:
    # Approvals were asserted (--approved-by) and checked at gate time, before the deploy ran, so
    # the gate time is the latest moment each approval is known to have existed.
    gated_at = gated_at or deployed_at
    return {
        "who": args.who, "trigger": os.environ.get("PROMOTE_TRIGGER", "manual"),
        "committer": args.committer or "",
        "approvers": [{"name": a, "approved_at": gated_at} for a in approvers],
        "commit": args.commit or "",
        "artifacts": [{"name": cfg.get("artifact_name", ""), "sha256": digest}],
        "plan_sha256": "", "policy_sha256": "", "tests_sha256": "",
        "env": args.to, "tenant": cfg.get("tenant", ""), "deployed_at": deployed_at,
        "change_ref": args.change_ref or "", "result": result,
    }


# --------------------------------------------------------------------------- deploy

def deploy_and_smoke(cfg: dict, env: str, digest: str, version: str) -> tuple:
    """Return (result, detail): healthy | deploy_failed | smoke_failed."""
    values = dict(digest=digest, env=env, version=version)
    rc, out = run_argv(render(cfg["deploy"], **values), cfg["_timeout"], cfg["_base"])
    if rc != 0:
        return "deploy_failed", "deploy exit %d: %s" % (rc, out.strip()[-300:])
    rc, out = run_argv(render(cfg["smoke"], **values), cfg["_timeout"], cfg["_base"])
    if rc != 0:
        return "smoke_failed", "smoke exit %d: %s" % (rc, out.strip()[-300:])
    return "healthy", "deploy and smoke exit 0"


def entry(env, digest, version, who, action, result, detail) -> dict:
    return {"ledger_version": LEDGER_VERSION, "env": env, "digest": digest, "version": version,
            "who": who, "when": now(), "action": action, "result": result, "detail": detail}


def do_rollback(cfg: dict, env: str, target: dict, who: str, reason: str) -> bool:
    if not target:
        print("ROLLBACK IMPOSSIBLE: %s has no earlier healthy digest; manual recovery needed" % env)
        append_ledger(cfg["_ledger"], entry(env, "", "", who, "rollback", "rollback_failed",
                                            "no healthy digest to return to (%s)" % reason))
        return False
    digest, version = target["digest"], target.get("version", "")
    print("rolling back %s to %s (%s)" % (env, digest[:12], version or "no version"))
    result, detail = deploy_and_smoke(cfg, env, digest, version)
    final = "healthy" if result == "healthy" else "rollback_failed"
    append_ledger(cfg["_ledger"], entry(env, digest, version, who, "rollback", final, "%s; %s" % (reason, detail)))
    print("rollback %s: %s" % ("healthy" if final == "healthy" else "FAILED", detail))
    return final == "healthy"


# --------------------------------------------------------------------------- commands

def cmd_plan(cfg, args) -> int:
    digest = normalise_digest(args.artifact)
    print("plan: %s -> %s (version %s, by %s)" % (digest[:12], args.to, args.version or "-", args.who))
    allowed = print_gates(evaluate(cfg, digest, args.to, args.approved_by, args.who, args.version))
    print("ALLOWED" if allowed else "REFUSED")
    return 0 if allowed else 1


def cmd_apply(cfg, args) -> int:
    digest = normalise_digest(args.artifact)
    print("%s: %s -> %s (version %s, by %s)" % ("apply" if args.apply else "apply preview",
                                                 digest[:12], args.to, args.version or "-", args.who))
    gated_at = now()
    if not print_gates(evaluate(cfg, digest, args.to, args.approved_by, args.who, args.version)):
        print("REFUSED")
        return 1
    if not args.apply:
        print("would run: %s" % render(cfg["deploy"], digest=digest, env=args.to, version=args.version))
        print("would run: %s" % render(cfg["smoke"], digest=digest, env=args.to, version=args.version))
        print("preview only; re-run with --apply to deploy")
        return 0
    if not args.no_hooks and not hook_change_window(cfg, args.to):
        return 1
    try:
        acquire_lock(cfg["_lock"], args.who, args.to)
    except RuntimeError as exc:
        print("REFUSED: %s" % exc)
        return 1
    try:
        rows = read_ledger(cfg["_ledger"])
        result, detail = deploy_and_smoke(cfg, args.to, digest, args.version)
        deployed_at = now()
        append_ledger(cfg["_ledger"], entry(args.to, digest, args.version, args.who, "deploy", result, detail))
        print("deploy %s: %s" % (result, detail))
        ok = result == "healthy"
        if result == "smoke_failed":
            do_rollback(cfg, args.to, last_healthy(rows, args.to, exclude=digest), args.who,
                        "smoke failed for %s" % digest[:12])
        elif result == "deploy_failed":
            print("deploy command failed; no rollback attempted (nothing confirmed changed). Check the target.")
    finally:
        release_lock(cfg["_lock"])
    if not args.no_hooks:
        hook_evidence(cfg, evidence_record(cfg, args, digest, args.approved_by, result, deployed_at, gated_at))
    return 0 if ok else 1


def cmd_status(cfg, args) -> int:
    rows = read_ledger(cfg["_ledger"])
    out = []
    for e in cfg["envs"]:
        cur, good = current(rows, e["name"]), last_healthy(rows, e["name"])
        out.append({"env": e["name"], "current_digest": cur.get("digest", ""), "current_result": cur.get("result", ""),
                    "current_when": cur.get("when", ""), "version": cur.get("version", ""),
                    "last_healthy_digest": good.get("digest", ""), "last_healthy_when": good.get("when", "")})
    if args.json:
        print(json.dumps(out, indent=2))
        return 0
    print("| env | current | result | version | when | last healthy |")
    print("|---|---|---|---|---|---|")
    for r in out:
        print("| %s | %s | %s | %s | %s | %s |" % (r["env"], r["current_digest"][:12] or "-", r["current_result"] or "-",
                                                  r["version"] or "-", r["current_when"] or "-",
                                                  r["last_healthy_digest"][:12] or "-"))
    return 0


def cmd_rollback(cfg, args) -> int:
    env_cfg(cfg, args.env)
    rows = read_ledger(cfg["_ledger"])
    cur = current(rows, args.env)
    if args.to:
        digest = normalise_digest(args.to)
        target = last_healthy([r for r in rows if r.get("digest") == digest], args.env)
        if not target:
            print("REFUSED: %s was never healthy in %s" % (digest[:12], args.env))
            return 1
    else:
        target = last_healthy(rows, args.env, exclude=cur.get("digest", ""))
    if not target:
        print("REFUSED: %s has no earlier healthy digest to roll back to" % args.env)
        return 1
    print("rollback %s: %s -> %s" % (args.env, (cur.get("digest") or "-")[:12], target["digest"][:12]))
    if not args.apply:
        print("preview only; re-run with --apply to roll back")
        return 0
    try:
        acquire_lock(cfg["_lock"], args.who, args.env)
    except RuntimeError as exc:
        print("REFUSED: %s" % exc)
        return 1
    try:
        ok = do_rollback(cfg, args.env, target, args.who, "manual rollback")
    finally:
        release_lock(cfg["_lock"])
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Build once, promote by digest.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--config", required=True)
        p.add_argument("--who", default=os.environ.get("PROMOTE_WHO") or default_who())

    for name in ("plan", "apply"):
        p = sub.add_parser(name)
        common(p)
        p.add_argument("--artifact", required=True)
        p.add_argument("--to", required=True)
        p.add_argument("--version", default="")
        p.add_argument("--approved-by", action="append", default=[])
        if name == "apply":
            p.add_argument("--commit", default="")
            p.add_argument("--committer", default="")
            p.add_argument("--change-ref", default="")
            p.add_argument("--no-hooks", action="store_true")
            p.add_argument("--apply", action="store_true")
    p = sub.add_parser("status")
    common(p)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("rollback")
    common(p)
    p.add_argument("--env", required=True)
    p.add_argument("--to", default="")
    p.add_argument("--apply", action="store_true")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
        return {"plan": cmd_plan, "apply": cmd_apply, "status": cmd_status, "rollback": cmd_rollback}[args.cmd](cfg, args)
    except ConfigError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
