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
                                      [--committer NAME]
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
    --approved-by  one per approver, NAME or NAME@<ISO-8601 with timezone>. Distinct names are
                   counted by identity, not spelling; neither the deployer (--who) nor the
                   --committer counts as an approver. A name may be an email address. Text after the
                   last "@" that is an ISO-8601 time with a timezone (2026-12-28T12:00:00Z or
                   20261228T120000Z) is the approval time; a time without a timezone, an empty
                   suffix, a mistyped time, or two times is exit 2. Names are what the caller
                   asserts: the gate stops the same asserted identity, under any spelling the
                   normalization covers (Unicode NFKC, case, format characters, dashes, whitespace),
                   from counting twice or approving its own change; it does not verify who the
                   caller is. The evidence
                   record gets `approved_at` only for an approver given a time, and `checked_at`
                   (the gate time) for all.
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
                   the change-window check is required by default: a missing script or any exit
                   other than 0 or 1 refuses (hooks.change_window "optional" skips with a note
                   instead); a missing deploy-evidence script, a failing one, or one that writes no record
                   leaves the evidence incomplete: `evidence: incomplete`, exit 3.

Exit codes: 0 allowed / deployed healthy with evidence recorded (or --no-hooks), 1 refused or failed
(or rolled back), 2 bad input, 3 deployed healthy but the evidence record is incomplete (the deploy
stands; the sign-off record is missing, so fix and re-record before closing the change).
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
import unicodedata
from pathlib import Path

LEDGER_VERSION = "0.1.0"
DIGEST_RE = re.compile(r"^(?:sha256:)?([0-9a-fA-F]{64})$")
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve as resolve_module  # noqa: E402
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
    hooks = cfg.get("hooks", {})
    if not isinstance(hooks, dict):
        raise ConfigError("config `hooks` must be an object")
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


def _strip_format(text: str) -> str:
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def identity_key(name: str) -> str:
    """The one rule for comparing two identities: NFKC, casefold, drop format characters (Cf) and
    control characters (Cc, except whitespace), map dash-like characters (Pd) and U+2212 to "-",
    collapse whitespace. Names are kept as given; only this key is compared."""
    out = []
    for ch in unicodedata.normalize("NFKC", name).casefold():
        cat = unicodedata.category(ch)
        if cat == "Cf" or (cat == "Cc" and not ch.isspace()):
            continue
        out.append("-" if cat == "Pd" or ch == "\u2212" else ch)
    return " ".join("".join(out).split())


def evaluate(cfg: dict, digest: str, to: str, approvers: list, who: str, version: str, committer: str = "") -> list:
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
    who, committer = who.strip(), committer.strip()
    excluded = {identity_key(n) for n in (who, committer)} - {""}
    excluded_raw = {who, committer} - {""}    # a name whose key is empty (a lone BOM) still matches itself
    distinct = {}                      # key -> the name as first given
    for a in approvers:
        a = a.strip()
        if a and a not in excluded_raw and identity_key(a) not in excluded:
            distinct.setdefault(identity_key(a), a)
    given = {identity_key(a) for a in approvers}
    self_note = "".join(" (%s %s not counted)" % (role, name)
                        for role, name in (("deployer", who), ("committer", committer))
                        if name and identity_key(name) in given
                        and (role == "deployer" or identity_key(name) != identity_key(who)))
    names = sorted(distinct.values())
    gates.append(("approvals", len(distinct) >= need,
                  "%d of %d required%s: %s" % (len(distinct), need, self_note, ", ".join(names) or "none")))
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

def sibling(name: str, script: str, fallback: str = ""):
    """The script inside the named module (found through registry.json), or None, with one note, when absent."""
    folder = resolve_module(name, start=HERE, optional=True, fallback=fallback)
    return folder / script if folder is not None else None


CW_PATH_FLAGS = ("--config", "--overrides-log")   # change-window flags whose value is a file


def change_window_settings(cfg: dict) -> tuple:
    """(mode, argv) for the change-window hook, checked only when `apply --apply` will run hooks,
    so plan / status / rollback still work on an older config. Relative paths after
    --config / --overrides-log resolve beside the promote config, not the change-window folder."""
    hooks = cfg.get("hooks", {})
    mode = hooks.get("change_window", "required")
    if mode not in ("required", "optional"):
        raise ConfigError("hooks.change_window must be \"required\" or \"optional\", got %r" % (mode,))
    cw_args = hooks.get("change_window_args", [])
    if not isinstance(cw_args, list) or not all(isinstance(x, str) for x in cw_args):
        raise ConfigError("hooks.change_window_args must be a list of strings")
    if mode == "required" and not any(x == "--config" or x.startswith("--config=") for x in cw_args):
        raise ConfigError("hooks.change_window is \"required\", so hooks.change_window_args must contain "
                          "--config <change-window config>; or set hooks.change_window to \"optional\"")

    def resolve(value: str) -> str:
        return value if Path(value).is_absolute() else str(cfg["_base"] / value)

    out = []
    for i, x in enumerate(cw_args):
        flag, eq, value = x.partition("=")
        if eq and flag in CW_PATH_FLAGS:
            out.append("%s=%s" % (flag, resolve(value)))
        elif i > 0 and cw_args[i - 1] in CW_PATH_FLAGS:
            out.append(resolve(x))
        else:
            out.append(x)
    return mode, out


def hook_change_window(cfg: dict, env: str) -> bool:
    """True when the deploy may proceed. Only exit 0 from the check proceeds, unless the hook is
    optional, in which case a check that cannot decide is noted and skipped."""
    mode, cw_args = change_window_settings(cfg)
    optional = mode == "optional"

    def undecided(reason: str) -> bool:
        if optional:
            print("note: change-window check skipped (%s)" % reason)
            return True
        print("REFUSED: change-window check could not decide (%s)" % reason)
        return False

    script = sibling("change-window", "change_window.py", "the change-window check cannot decide")
    if script is None or not script.is_file():
        return undecided("change-window module not found")
    argv = [sys.executable, str(script), "check", "--env", env] + cw_args
    rc, out = run_argv(argv, 120, script.parent)
    if rc == 0:
        print("change-window: open for %s" % env)
        return True
    if rc == 1:
        print("REFUSED: change-window is closed for %s\n%s" % (env, out.strip()))
        return False
    return undecided("exit %d, not a decision" % rc)


def _ledger_bytes(path) -> bytes:
    try:
        return Path(path).read_bytes()
    except OSError:
        return b""


def _is_this_record(line: bytes, record: dict) -> bool:
    """True when `line` is JSON that carries this deploy's identifying fields back."""
    try:
        got = json.loads(line.decode("utf-8"))
    except ValueError:
        return False
    if not isinstance(got, dict):
        return False
    shas = lambda r: sorted(str(a.get("sha256", "")) for a in (r.get("artifacts") or []) if isinstance(a, dict))
    same = all(got.get(k, "") == record.get(k, "") for k in ("who", "env", "deployed_at", "result", "commit",
                                                              "change_ref"))
    return same and shas(got) == shas(record)


def hook_evidence(cfg: dict, record: dict) -> bool:
    """Run the evidence hook. True only when the record was written: the script exited 0 and a line
    appended to the evidence ledger is this deploy's record. Any failure here is "incomplete", never a crash."""
    try:
        script = sibling("deploy-evidence", "deploy_evidence.py", "the evidence record is skipped")
        if script is None or not script.is_file():
            print("note: deploy-evidence module not found; evidence record skipped")
            return False
        before = len(_ledger_bytes(cfg["_evidence"]))
        fd, tmp = tempfile.mkstemp(suffix=".json", prefix="promote-evidence-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(record, fh)
            rc, out = run_argv([sys.executable, str(script), "record", "--from-json", tmp,
                                "--ledger", str(cfg["_evidence"])], 120, script.parent)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        if rc != 0:
            print("WARNING: deploy-evidence record exited %d; the deploy ledger entry stands\n%s" % (rc, out.strip()))
            return False
        added = _ledger_bytes(cfg["_evidence"])[before:].splitlines()
        if not any(_is_this_record(line, record) for line in added):
            print("WARNING: deploy-evidence record exited 0 but %s gained no record for this deploy; "
                  "the deploy ledger entry stands" % cfg["_evidence"])
            return False
        print("evidence: recorded in %s" % cfg["_evidence"])
        return True
    except Exception as exc:   # noqa: BLE001 - the release is already healthy; this only marks evidence incomplete
        print("WARNING: evidence step failed (%s: %s); the deploy ledger entry stands" % (type(exc).__name__, exc))
        return False


_ISO_FORMATS = ("%Y%m%dT%H%M%S.%f%z", "%Y%m%dT%H%M%S%z", "%Y%m%dT%H%M%z",
                "%Y%m%dT%H%M%S.%f", "%Y%m%dT%H%M%S", "%Y%m%dT%H%M")


def parse_iso(text: str):
    """An ISO-8601 date-time, extended (2026-12-19T10:00:00Z) or compact (20261219T100000Z); None if neither.
    The result may be naive; the caller decides whether that is acceptable."""
    text = text.strip()
    try:
        return dt.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
    except ValueError:
        pass
    for fmt in _ISO_FORMATS:
        try:
            return dt.datetime.strptime(text.replace("z", "Z"), fmt)
        except ValueError:
            continue
    return None


ISO_DATE_RE = re.compile(r"^\s*\d{4}-\d{2}-\d{2}T")   # a suffix that starts like a date-time is a time, never a name
_TIME_CHARS = frozenset("0123456789TtZzW:+-. ")


def parse_approval(item: str) -> tuple:
    """`NAME` or `NAME@<ISO-8601>` -> (name, approved_at or None).

    Look at the text after the last "@":
      - an ISO-8601 time with a timezone is the approval time, the name is what precedes it;
      - a time without a timezone is refused;
      - an empty suffix, one that starts YYYY-MM-DDT, or one made only of characters a time can contain
        that does not parse, is a mistyped time and is refused, so it never becomes part of a name;
      - anything else leaves the "@" in the name, so an email address works.
    The name left after a time is removed may not itself end in "@" and a time: one time per approval.
    The time is stored in UTC as YYYY-MM-DDTHH:MM:SSZ, the form `deployed_at` uses, so readers that
    compare the two (segregation-check, deploy-evidence) see one clock."""
    name, sep, when = item.rpartition("@")
    if not sep:
        return item.strip(), None
    when = _strip_format(unicodedata.normalize("NFKC", when))   # look-alike digits and invisible characters
    ts = parse_iso(when)
    if ts is None:
        if not when.strip() or set(when) <= _TIME_CHARS or ISO_DATE_RE.match(when):
            raise ConfigError("--approved-by time is not ISO-8601: %r" % item)
        return item.strip(), None
    if ts.tzinfo is None:
        raise ConfigError("--approved-by time needs a timezone (e.g. a Z suffix): %r" % item)
    if not name.strip():
        raise ConfigError("--approved-by needs a name before the time: %r" % item)
    earlier = _strip_format(unicodedata.normalize("NFKC", name.rpartition("@")[2]))
    if "@" in name and parse_iso(earlier) is not None:
        raise ConfigError("--approved-by takes one time per approver: %r" % item)
    utc = ts.astimezone(dt.timezone.utc).replace(microsecond=0)
    return name.strip(), utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def evidence_record(cfg, args, digest, approvals, result, deployed_at, gated_at=None) -> dict:
    # `checked_at` is when the gate counted the approval, which is all promote observed.
    # `approved_at` is written only for an approver whose time the caller supplied.
    gated_at = gated_at or deployed_at
    approvers = []
    for name, approved_at in approvals:
        row = {"name": name, "checked_at": gated_at}
        if approved_at:
            row["approved_at"] = approved_at
        approvers.append(row)
    return {
        "who": args.who, "trigger": os.environ.get("PROMOTE_TRIGGER", "manual"),
        "committer": args.committer or "",
        "approvers": approvers,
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
    approvals = [parse_approval(a) for a in args.approved_by]
    print("plan: %s -> %s (version %s, by %s)" % (digest[:12], args.to, args.version or "-", args.who))
    allowed = print_gates(evaluate(cfg, digest, args.to, [n for n, _ in approvals], args.who, args.version,
                                  args.committer or ""))
    print("ALLOWED" if allowed else "REFUSED")
    return 0 if allowed else 1


def cmd_apply(cfg, args) -> int:
    digest = normalise_digest(args.artifact)
    approvals = [parse_approval(a) for a in args.approved_by]
    if args.apply and not args.no_hooks:
        change_window_settings(cfg)      # a bad hook config is exit 2 before any gate runs
    print("%s: %s -> %s (version %s, by %s)" % ("apply" if args.apply else "apply preview",
                                                 digest[:12], args.to, args.version or "-", args.who))
    gated_at = now()
    if not print_gates(evaluate(cfg, digest, args.to, [n for n, _ in approvals], args.who, args.version,
                            args.committer or "")):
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
    if args.no_hooks:
        evidence = "skipped (--no-hooks)"
    else:
        try:
            wrote = hook_evidence(cfg, evidence_record(cfg, args, digest, approvals, result, deployed_at, gated_at))
        except Exception as exc:   # noqa: BLE001 - a healthy release is never turned into a crash here
            print("WARNING: evidence step failed (%s: %s)" % (type(exc).__name__, exc))
            wrote = False
        evidence = "recorded" if wrote else "incomplete"
    try:
        append_ledger(cfg["_ledger"], {"ledger_version": LEDGER_VERSION, "action": "evidence", "evidence": evidence,
                                       "for_env": args.to, "digest": digest, "version": args.version,
                                       "who": args.who, "when": now()})
    except OSError as exc:
        print("WARNING: could not record the evidence outcome in the deploy ledger (%s)" % exc)
    print("release: %s; evidence: %s" % (result, evidence))
    if not ok:
        return 1
    return 3 if evidence == "incomplete" else 0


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
        p.add_argument("--committer", default="")
        if name == "apply":
            p.add_argument("--commit", default="")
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
