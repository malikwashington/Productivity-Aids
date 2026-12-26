#!/usr/bin/env python3
"""webhook_intake.py - receive signed webhooks, queue them durably, and act on each one once.

Answers "did that event really come from the sender, did it arrive once, and did we act on it?".
A webhook endpoint that verifies nothing will run whatever anyone POSTs. One that does its work
inside the HTTP request loses the event when that work fails. This one does only the cheap,
safety-critical part in the request: it checks the size cap, the HMAC signature, the timestamp
window and the delivery id, then writes the event to SQLite and returns 202. A separate `work`
loop leases jobs, dispatches each one, and acks or nacks. A job that keeps failing goes to a
dead-letter table, where `replay` can requeue it.

Usage:
    python webhook_intake.py serve  --config intake.json
    python webhook_intake.py work   --config intake.json [--apply] [--max-jobs N] [--loop]
                                    [--poll 2] [--worker NAME]
    python webhook_intake.py replay --config intake.json (--job ID ... | --all) [--by ROLE]
    python webhook_intake.py stats  --config intake.json [--json] [--fail-on-dead]
    python webhook_intake.py sign   --config intake.json --body payload.json
                                    [--delivery-id ID] [--timestamp UNIX]

Inputs:
    --config   intake JSON (copy webhook-intake.example.json). It names the *environment variable*
               that holds the HMAC secret, never the secret. A list of names lets a rotated secret
               keep working until senders move to the new one.
    scheme     "generic": the signature header is "sha256=" + hex(HMAC(secret, "<ts>.<body>")),
               with X-Webhook-Timestamp and X-Webhook-Delivery.
               "github": the signature header X-Hub-Signature-256 is HMAC(secret, body), with the
               delivery id in X-GitHub-Delivery. GitHub sends no timestamp, so replay protection
               relies on delivery-id dedup. See github/.
    dispatch   {"type": "cmd", "argv": [...]}. The argv template takes {event_id},
               {idempotency_key}, {delivery_id}, {event_type}, {payload_file}, {job_id},
               {attempt} and {python}. An unknown placeholder is a config error.
               {"type": "workflow", "workflow": "<file>"} hands the event to the optional sibling
               ../workflow-runner, using the event id as the run id and idempotency key.

Outputs:
    serve      202 {"event_id"} when queued, 200 {"status": "duplicate"|"ignored"}, 401 when the
               signature or timestamp is bad, 400 when the delivery id is missing, 411 when there
               is no Content-Length, 413 when the body is too large, 404 for an unknown path.
               It logs to stderr and records every rejection in the queue DB.
    work       by default, a preview that prints the dispatch argv of the jobs it would run and
               leases nothing. With --apply it leases each job, dispatches it, then acks or nacks.
    stats      counts by status, dead letters, rejections by reason, and the oldest queued age.

Exit codes: 0 clean, 1 a job failed or was dead-lettered (work), or dead letters exist
(stats --fail-on-dead), 2 bad input or config (fail closed).
Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import http.server
import json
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
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve as resolve_module  # noqa: E402


def default_runner() -> Path:
    """workflow_runner.py of the workflow-runner module, found through registry.json."""
    try:
        return resolve_module("workflow-runner", start=HERE) / "workflow_runner.py"
    except LookupError as exc:
        raise ConfigError(f"workflow-runner module not found ({exc}). Register it, set dispatch.runner, "
                          "or switch dispatch.type to 'cmd'.")


SCHEMES = {
    "generic": {
        "signature_header": "X-Webhook-Signature",
        "signature_prefix": "sha256=",
        "signed_payload": "{timestamp}.{body}",
        "timestamp_header": "X-Webhook-Timestamp",
        "delivery_header": "X-Webhook-Delivery",
        "event_type_header": "X-Webhook-Event",
    },
    "github": {
        "signature_header": "X-Hub-Signature-256",
        "signature_prefix": "sha256=",
        "signed_payload": "{body}",
        "timestamp_header": None,
        "delivery_header": "X-GitHub-Delivery",
        "event_type_header": "X-GitHub-Event",
    },
}

DEFAULT_WORKFLOW_ARGV = ["{python}", "{runner}", "run", "--workflow", "{workflow}",
                         "--run-id", "{event_id}", "--by", "webhook-intake",
                         "--param", "event_id={event_id}", "--param", "event_type={event_type}",
                         "--param", "payload_file={payload_file}"]
PLACEHOLDER = re.compile(r"\{(\w+)\}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  event_id TEXT PRIMARY KEY, delivery_id TEXT UNIQUE NOT NULL, event_type TEXT,
  received_at REAL NOT NULL, remote TEXT, headers TEXT, body BLOB, body_sha256 TEXT);
CREATE TABLE IF NOT EXISTS jobs(
  job_id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL REFERENCES events,
  status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, available_at REAL NOT NULL,
  lease_token TEXT, lease_until REAL, leased_by TEXT, last_error TEXT,
  updated_at REAL, done_at REAL);
CREATE INDEX IF NOT EXISTS jobs_ready ON jobs(status, available_at);
CREATE TABLE IF NOT EXISTS dead_letters(
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL, event_id TEXT NOT NULL,
  attempts INTEGER, last_error TEXT, dead_at REAL NOT NULL, replayed_at REAL, replayed_by TEXT);
CREATE TABLE IF NOT EXISTS rejections(
  id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, remote TEXT, reason TEXT,
  delivery_id TEXT);
"""


class ConfigError(Exception):
    """Bad input or config: exit 2."""


def log(msg: str) -> None:
    print(f"[webhook-intake] {msg}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- config

def load_config(path: str) -> dict:
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config not found: {path}")
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"config is not valid JSON: {exc}") from exc
    if not isinstance(cfg, dict):
        raise ConfigError("config must be a JSON object")
    cfg["_base"] = str(p.resolve().parent)
    scheme_name = cfg.get("scheme", "generic")
    if scheme_name not in SCHEMES:
        raise ConfigError(f"unknown scheme {scheme_name!r}; choose one of {sorted(SCHEMES)}")
    scheme = dict(SCHEMES[scheme_name])
    scheme.update(cfg.get("scheme_overrides") or {})
    cfg["_scheme"] = scheme
    envs = cfg.get("secret_env")
    if isinstance(envs, str):
        envs = [envs]
    if not envs or not all(isinstance(e, str) and e for e in envs):
        raise ConfigError("secret_env must name one env var, or a list of names (never the value)")
    cfg["_secret_envs"] = envs
    q = cfg.setdefault("queue", {})
    q.setdefault("db", "intake.db")
    q.setdefault("spool_dir", "spool")
    for key, default in (("visibility_timeout_seconds", 300), ("max_attempts", 5),
                         ("backoff_seconds", 30), ("max_backoff_seconds", 3600)):
        q.setdefault(key, default)
        if not isinstance(q[key], (int, float)) or q[key] < 0:
            raise ConfigError(f"queue.{key} must be a non-negative number")
    if q["max_attempts"] < 1:
        raise ConfigError("queue.max_attempts must be >= 1")
    cfg.setdefault("max_skew_seconds", 300)
    cfg.setdefault("max_body_bytes", 1048576)
    cfg.setdefault("require_delivery_id", True)
    cfg.setdefault("listen", {})
    cfg["listen"].setdefault("host", "127.0.0.1")
    cfg["listen"].setdefault("port", 8787)
    cfg["listen"].setdefault("path", "/hooks")
    return cfg


def resolve(cfg: dict, value: str) -> str:
    p = Path(value)
    return str(p if p.is_absolute() else Path(cfg["_base"]) / p)


def secrets_from_env(cfg: dict) -> list:
    found = [os.environ[name].encode("utf-8") for name in cfg["_secret_envs"] if os.environ.get(name)]
    if not found:
        raise ConfigError(f"none of the secret env vars are set: {', '.join(cfg['_secret_envs'])}")
    return found


# --------------------------------------------------------------------------- signatures

def signed_bytes(scheme: dict, body: bytes, timestamp: str | None) -> bytes:
    template = scheme["signed_payload"]
    if "{timestamp}" in template and timestamp is None:
        raise ValueError("timestamp required by scheme")
    head, _, tail = template.partition("{body}")
    return head.replace("{timestamp}", timestamp or "").encode() + body + \
        tail.replace("{timestamp}", timestamp or "").encode()


def compute_signature(scheme: dict, secret: bytes, body: bytes, timestamp: str | None = None) -> str:
    digest = hmac.new(secret, signed_bytes(scheme, body, timestamp), hashlib.sha256).hexdigest()
    return scheme["signature_prefix"] + digest


def verify_signature(scheme: dict, secrets: list, body: bytes, header_value: str | None,
                     timestamp: str | None = None) -> bool:
    if not header_value:
        return False
    # A header may carry several space- or comma-separated signatures during rotation.
    candidates = [c.strip() for c in re.split(r"[,\s]+", header_value) if c.strip()]
    for secret in secrets:
        expected = compute_signature(scheme, secret, body, timestamp)
        for cand in candidates:
            if hmac.compare_digest(expected.encode(), cand.encode()):
                return True
    return False


def check_timestamp(value: str | None, now: float, max_skew: float) -> str | None:
    """Return a rejection reason, or None when the timestamp is inside the window."""
    if value is None:
        return "missing timestamp"
    try:
        ts = float(value)
    except ValueError:
        return "unparseable timestamp"
    if abs(now - ts) > max_skew:
        return f"timestamp outside {max_skew:g}s window"
    return None


# --------------------------------------------------------------------------- queue

class Queue:
    """SQLite job queue: lease with a visibility timeout, ack, nack with backoff, dead letters."""

    def __init__(self, db_path: str, max_attempts: int = 5, visibility: float = 300,
                 backoff: float = 30, max_backoff: float = 3600, clock=time.time):
        self.db_path = db_path
        self.max_attempts = int(max_attempts)
        self.visibility = float(visibility)
        self.backoff = float(backoff)
        self.max_backoff = float(max_backoff)
        self.clock = clock
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        con = self._conn()
        try:
            con.executescript(SCHEMA)
        finally:
            con.close()

    @classmethod
    def from_config(cls, cfg: dict, clock=time.time) -> "Queue":
        q = cfg["queue"]
        return cls(resolve(cfg, q["db"]), q["max_attempts"], q["visibility_timeout_seconds"],
                   q["backoff_seconds"], q["max_backoff_seconds"], clock)

    def _conn(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        return con

    def enqueue(self, delivery_id: str, event_type: str | None, headers: dict, body: bytes,
                remote: str = "") -> tuple:
        """Return (event_id, is_new). A repeated delivery id is not enqueued twice."""
        event_id = "evt_" + hashlib.sha256(delivery_id.encode("utf-8")).hexdigest()[:24]
        now = self.clock()
        con = self._conn()
        try:
            con.execute("BEGIN IMMEDIATE")
            cur = con.execute(
                "INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?)",
                (event_id, delivery_id, event_type, now, remote, json.dumps(headers, sort_keys=True),
                 body, hashlib.sha256(body).hexdigest()))
            if cur.rowcount == 0:
                con.execute("COMMIT")
                return event_id, False
            con.execute("INSERT INTO jobs(event_id, status, attempts, available_at, updated_at) "
                        "VALUES (?, 'queued', 0, ?, ?)", (event_id, now, now))
            con.execute("COMMIT")
            return event_id, True
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def reject(self, reason: str, remote: str = "", delivery_id: str | None = None) -> None:
        con = self._conn()
        try:
            con.execute("INSERT INTO rejections(at, remote, reason, delivery_id) VALUES (?,?,?,?)",
                        (self.clock(), remote, reason, delivery_id))
        finally:
            con.close()

    def _dead(self, con, job_id: int, event_id: str, attempts: int, error: str, now: float) -> None:
        con.execute("UPDATE jobs SET status='dead', lease_token=NULL, lease_until=NULL, "
                    "last_error=?, updated_at=? WHERE job_id=?", (error, now, job_id))
        con.execute("INSERT INTO dead_letters(job_id, event_id, attempts, last_error, dead_at) "
                    "VALUES (?,?,?,?,?)", (job_id, event_id, attempts, error, now))

    def ready(self, limit: int = 10) -> list:
        """Jobs a lease would hand out now, without leasing them (for previews)."""
        now = self.clock()
        con = self._conn()
        try:
            rows = con.execute(
                "SELECT j.*, e.delivery_id, e.event_type FROM jobs j JOIN events e USING(event_id) "
                "WHERE (j.status='queued' AND j.available_at<=?) OR "
                "(j.status='leased' AND j.lease_until<? AND j.attempts<?) "
                "ORDER BY j.available_at, j.job_id LIMIT ?",
                (now, now, self.max_attempts, limit)).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    def lease(self, worker: str = "worker", visibility: float | None = None) -> dict | None:
        vis = self.visibility if visibility is None else float(visibility)
        now = self.clock()
        con = self._conn()
        try:
            con.execute("BEGIN IMMEDIATE")
            # A lease that expired on its last allowed attempt is a dead letter, not a retry.
            for r in con.execute("SELECT job_id, event_id, attempts FROM jobs WHERE status='leased' "
                                 "AND lease_until<? AND attempts>=?", (now, self.max_attempts)).fetchall():
                self._dead(con, r["job_id"], r["event_id"], r["attempts"],
                           f"lease expired (visibility timeout) on attempt {r['attempts']}", now)
            row = con.execute(
                "SELECT job_id FROM jobs WHERE (status='queued' AND available_at<=?) OR "
                "(status='leased' AND lease_until<?) ORDER BY available_at, job_id LIMIT 1",
                (now, now)).fetchone()
            if row is None:
                con.execute("COMMIT")
                return None
            token = uuid.uuid4().hex
            con.execute("UPDATE jobs SET status='leased', attempts=attempts+1, lease_token=?, "
                        "lease_until=?, leased_by=?, updated_at=? WHERE job_id=?",
                        (token, now + vis, worker, now, row["job_id"]))
            job = con.execute(
                "SELECT j.*, e.delivery_id, e.event_type, e.body FROM jobs j JOIN events e "
                "USING(event_id) WHERE j.job_id=?", (row["job_id"],)).fetchone()
            con.execute("COMMIT")
            return dict(job)
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def ack(self, job_id: int, token: str) -> bool:
        """Mark done. False when the lease was lost (expired and re-leased elsewhere)."""
        now = self.clock()
        con = self._conn()
        try:
            cur = con.execute("UPDATE jobs SET status='done', lease_token=NULL, lease_until=NULL, "
                              "done_at=?, updated_at=? WHERE job_id=? AND lease_token=? AND "
                              "status='leased'", (now, now, job_id, token))
            return cur.rowcount == 1
        finally:
            con.close()

    def nack(self, job_id: int, token: str, error: str) -> str:
        """Return 'retry', 'dead' or 'lost'."""
        now = self.clock()
        con = self._conn()
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT event_id, attempts FROM jobs WHERE job_id=? AND lease_token=? "
                              "AND status='leased'", (job_id, token)).fetchone()
            if row is None:
                con.execute("COMMIT")
                return "lost"
            if row["attempts"] >= self.max_attempts:
                self._dead(con, job_id, row["event_id"], row["attempts"], error, now)
                outcome = "dead"
            else:
                delay = min(self.max_backoff, self.backoff * (2 ** (row["attempts"] - 1)))
                con.execute("UPDATE jobs SET status='queued', lease_token=NULL, lease_until=NULL, "
                            "available_at=?, last_error=?, updated_at=? WHERE job_id=?",
                            (now + delay, error, now, job_id))
                outcome = "retry"
            con.execute("COMMIT")
            return outcome
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def replay(self, job_ids: list | None, by: str) -> list:
        """Requeue dead jobs (all when job_ids is None). The dead-letter row is kept, stamped."""
        now = self.clock()
        con = self._conn()
        try:
            con.execute("BEGIN IMMEDIATE")
            rows = con.execute("SELECT job_id FROM jobs WHERE status='dead'").fetchall()
            dead = {r["job_id"] for r in rows}
            targets = sorted(dead if job_ids is None else dead & set(job_ids))
            for jid in targets:
                con.execute("UPDATE jobs SET status='queued', attempts=0, available_at=?, "
                            "last_error=NULL, updated_at=? WHERE job_id=?", (now, now, jid))
                con.execute("UPDATE dead_letters SET replayed_at=?, replayed_by=? WHERE job_id=? "
                            "AND replayed_at IS NULL", (now, by, jid))
            con.execute("COMMIT")
            return targets
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def stats(self) -> dict:
        now = self.clock()
        con = self._conn()
        try:
            by_status = {r[0]: r[1] for r in con.execute(
                "SELECT status, COUNT(*) FROM jobs GROUP BY status")}
            oldest = con.execute("SELECT MIN(available_at) FROM jobs WHERE status='queued'").fetchone()[0]
            rejections = {r[0]: r[1] for r in con.execute(
                "SELECT reason, COUNT(*) FROM rejections GROUP BY reason")}
            dead = [dict(r) for r in con.execute(
                "SELECT job_id, event_id, attempts, last_error, dead_at FROM dead_letters "
                "WHERE replayed_at IS NULL ORDER BY id")]
            events = con.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            return {"events": events, "jobs": by_status, "dead_letters": dead,
                    "rejections": rejections,
                    "oldest_queued_age_seconds": round(now - oldest, 1) if oldest else None}
        finally:
            con.close()


# --------------------------------------------------------------------------- HTTP intake

def make_handler(cfg: dict, queue: Queue, secrets: list, clock=time.time):
    scheme = cfg["_scheme"]
    path = cfg["listen"]["path"]
    cap = int(cfg["max_body_bytes"])
    skew = float(cfg["max_skew_seconds"])
    allow_types = cfg.get("accept_event_types")

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "webhook-intake/" + VERSION
        sys_version = ""

        def log_message(self, fmt, *args):  # stderr only, never the body
            log("%s %s" % (self.address_string(), fmt % args))

        def _reply(self, code: int, payload: dict) -> None:
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _reject(self, code: int, reason: str, delivery: str | None = None) -> None:
            log(f"rejected {code}: {reason}")
            queue.reject(reason, self.client_address[0], delivery)
            # The sender gets a generic message; the reason stays in the log and the DB.
            self._reply(code, {"status": "rejected"})

        def do_GET(self):
            if self.path == "/healthz":
                self._reply(200, {"status": "ok"})
            else:
                self._reply(404, {"status": "not found"})

        def do_POST(self):
            if self.path.split("?", 1)[0] != path:
                self._reply(404, {"status": "not found"})
                return
            length = self.headers.get("Content-Length")
            if length is None or not length.isdigit():
                self._reject(411, "missing content-length")
                return
            if int(length) > cap:
                self.close_connection = True
                self._reject(413, f"body over {cap} bytes")
                return
            body = self.rfile.read(int(length))
            delivery = self.headers.get(scheme["delivery_header"]) if scheme.get("delivery_header") else None
            ts = self.headers.get(scheme["timestamp_header"]) if scheme.get("timestamp_header") else None
            if scheme.get("timestamp_header") and ts is None:
                self._reject(401, "missing timestamp", delivery)
                return
            if not verify_signature(scheme, secrets, body, self.headers.get(scheme["signature_header"]), ts):
                self._reject(401, "bad signature", delivery)
                return
            if scheme.get("timestamp_header"):
                why = check_timestamp(ts, clock(), skew)
                if why:
                    self._reject(401, why, delivery)
                    return
            if not delivery:
                if cfg["require_delivery_id"]:
                    self._reject(400, "missing delivery id")
                    return
                delivery = "sha256:" + hashlib.sha256(body).hexdigest()
            etype = self.headers.get(scheme["event_type_header"]) if scheme.get("event_type_header") else None
            if allow_types and "*" not in allow_types and etype not in allow_types:
                queue.reject(f"ignored event type {etype}", self.client_address[0], delivery)
                self._reply(200, {"status": "ignored"})
                return
            keep = {k: v for k, v in self.headers.items()
                    if k.lower() != scheme["signature_header"].lower() and k.lower() != "authorization"}
            try:
                event_id, new = queue.enqueue(delivery, etype, keep, body, self.client_address[0])
            except Exception as exc:  # the sender should retry
                log(f"enqueue failed: {exc}")
                self._reply(500, {"status": "error"})
                return
            if not new:
                queue.reject("duplicate delivery", self.client_address[0], delivery)
                self._reply(200, {"status": "duplicate", "event_id": event_id})
                return
            log(f"queued {event_id} type={etype}")
            self._reply(202, {"status": "queued", "event_id": event_id})

    return Handler


def build_server(cfg: dict, queue: Queue | None = None, clock=time.time,
                 port: int | None = None) -> http.server.ThreadingHTTPServer:
    secrets = secrets_from_env(cfg)
    queue = queue or Queue.from_config(cfg, clock)
    host = cfg["listen"]["host"]
    srv = http.server.ThreadingHTTPServer(
        (host, cfg["listen"]["port"] if port is None else port), make_handler(cfg, queue, secrets, clock))
    srv.daemon_threads = True
    return srv


# --------------------------------------------------------------------------- dispatch

def render_argv(template: list, ctx: dict) -> list:
    out = []
    for part in template:
        if not isinstance(part, str):
            raise ConfigError(f"argv entries must be strings, got {part!r}")

        def sub(m):
            if m.group(1) not in ctx:
                raise ConfigError(f"unknown placeholder {{{m.group(1)}}} in argv; known: {sorted(ctx)}")
            return str(ctx[m.group(1)])
        out.append(PLACEHOLDER.sub(sub, part))
    return out


def dispatch_spec(cfg: dict, event_type: str | None) -> dict:
    spec = dict(cfg.get("dispatch") or {})
    routes = cfg.get("routes") or {}
    if event_type in routes:
        spec = dict(routes[event_type])
    if spec.get("type") not in ("cmd", "workflow"):
        raise ConfigError("dispatch.type must be 'cmd' or 'workflow'")
    return spec


def check_dispatch(cfg: dict) -> None:
    """Fail closed before leasing anything when a dispatch target is not usable."""
    specs = [cfg.get("dispatch") or {}] + list((cfg.get("routes") or {}).values())
    for spec in specs:
        if spec.get("type") == "cmd":
            if not isinstance(spec.get("argv"), list) or not spec["argv"]:
                raise ConfigError("dispatch type 'cmd' needs a non-empty argv list")
        elif spec.get("type") == "workflow":
            runner = Path(resolve(cfg, spec["runner"])) if spec.get("runner") else default_runner()
            if not runner.is_file():
                raise ConfigError(
                    f"workflow-runner sibling not found at {runner}. Set dispatch.runner to its workflow_runner.py, "
                    "or switch dispatch.type to 'cmd'.")
            if not spec.get("workflow"):
                raise ConfigError("dispatch type 'workflow' needs a 'workflow' file")
        else:
            raise ConfigError("dispatch.type must be 'cmd' or 'workflow'")


def build_command(cfg: dict, job: dict, payload_file: str) -> tuple:
    spec = dispatch_spec(cfg, job.get("event_type"))
    ctx = {"event_id": job["event_id"], "idempotency_key": job["event_id"],
           "delivery_id": job["delivery_id"], "event_type": job.get("event_type") or "",
           "payload_file": payload_file, "job_id": job["job_id"],
           "attempt": job.get("attempts", 0), "python": sys.executable}
    if spec["type"] == "workflow":
        ctx["runner"] = resolve(cfg, spec["runner"]) if spec.get("runner") else str(default_runner())
        ctx["workflow"] = resolve(cfg, spec["workflow"])
        template = spec.get("argv") or DEFAULT_WORKFLOW_ARGV
    else:
        template = spec["argv"]
    return render_argv(template, ctx), float(spec.get("timeout_seconds", 600))


def spool_payload(cfg: dict, job: dict) -> str:
    spool = Path(resolve(cfg, cfg["queue"]["spool_dir"]))
    spool.mkdir(parents=True, exist_ok=True)
    target = spool / f"{job['event_id']}.body"
    if not target.exists():
        target.write_bytes(job.get("body") or b"")
    return str(target)


def run_job(cfg: dict, job: dict) -> tuple:
    """Return (ok, error_text)."""
    payload = spool_payload(cfg, job)
    argv, timeout = build_command(cfg, job, payload)
    env = dict(os.environ)
    for name in cfg["_secret_envs"]:  # the handler never needs the intake secret
        env.pop(name, None)
    env.update({"WEBHOOK_EVENT_ID": job["event_id"], "IDEMPOTENCY_KEY": job["event_id"],
                "WEBHOOK_EVENT_TYPE": job.get("event_type") or "", "WEBHOOK_PAYLOAD_FILE": payload,
                "WEBHOOK_ATTEMPT": str(job.get("attempts", 0))})
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env,
                              cwd=cfg["_base"])
    except FileNotFoundError:
        return False, f"command not found: {argv[0]}"
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout:g}s"
    if proc.returncode == 0:
        return True, ""
    tail = (proc.stderr or proc.stdout or "").strip()[-500:]
    return False, f"exit {proc.returncode}: {tail}"


def work(cfg: dict, queue: Queue, apply: bool, max_jobs: int | None, loop: bool, poll: float,
         worker: str, out=sys.stdout) -> int:
    check_dispatch(cfg)
    if not apply:
        jobs = queue.ready(limit=max_jobs or 10)
        print(f"PREVIEW: {len(jobs)} job(s) ready; nothing leased. Re-run with --apply to dispatch.", file=out)
        for job in jobs:
            argv, _ = build_command(cfg, job, f"<spool>/{job['event_id']}.body")
            print(f"  job {job['job_id']} {job['event_id']} type={job.get('event_type')} -> {argv}", file=out)
        return 0
    done = failed = 0
    while max_jobs is None or done + failed < max_jobs:
        job = queue.lease(worker)
        if job is None:
            if loop:
                time.sleep(poll)
                continue
            break
        ok, err = run_job(cfg, job)
        if ok:
            if queue.ack(job["job_id"], job["lease_token"]):
                done += 1
                print(f"DONE   job {job['job_id']} {job['event_id']} attempt {job['attempts']}", file=out)
            else:
                failed += 1
                print(f"LOST   job {job['job_id']} lease expired before ack; it may run again "
                      f"(the handler must honour IDEMPOTENCY_KEY)", file=out)
        else:
            failed += 1
            outcome = queue.nack(job["job_id"], job["lease_token"], err)
            print(f"{outcome.upper():6} job {job['job_id']} {job['event_id']} attempt "
                  f"{job['attempts']}: {err}", file=out)
    print(f"worked {done + failed} job(s): {done} done, {failed} failed", file=out)
    return 1 if failed else 0


# --------------------------------------------------------------------------- CLI

def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description="Signed webhook intake with a durable SQLite queue.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("serve", "work", "replay", "stats", "sign"):
        sp = sub.add_parser(name)
        sp.add_argument("--config", required=True)
        if name == "serve":
            sp.add_argument("--port", type=int)
        if name == "work":
            sp.add_argument("--apply", action="store_true")
            sp.add_argument("--max-jobs", type=int)
            sp.add_argument("--loop", action="store_true")
            sp.add_argument("--poll", type=float, default=2.0)
            sp.add_argument("--worker", default=f"worker-{os.getpid()}")
        if name == "replay":
            sp.add_argument("--job", type=int, action="append")
            sp.add_argument("--all", action="store_true")
            sp.add_argument("--by", default="operator")
        if name == "stats":
            sp.add_argument("--json", action="store_true")
            sp.add_argument("--fail-on-dead", action="store_true")
        if name == "sign":
            sp.add_argument("--body", required=True)
            sp.add_argument("--delivery-id")
            sp.add_argument("--timestamp")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
        if args.cmd == "serve":
            srv = build_server(cfg, port=args.port)
            host, port = srv.server_address[:2]
            log(f"listening on http://{host}:{port}{cfg['listen']['path']} scheme={cfg.get('scheme', 'generic')}")
            try:
                srv.serve_forever()
            except KeyboardInterrupt:
                log("stopped")
            return 0
        if args.cmd == "sign":
            scheme = cfg["_scheme"]
            body = Path(args.body).read_bytes()
            ts = args.timestamp or (str(int(time.time())) if scheme.get("timestamp_header") else None)
            headers = {scheme["signature_header"]: compute_signature(scheme, secrets_from_env(cfg)[0], body, ts),
                       "Content-Type": "application/json"}
            if scheme.get("timestamp_header"):
                headers[scheme["timestamp_header"]] = ts
            if scheme.get("delivery_header"):
                headers[scheme["delivery_header"]] = args.delivery_id or uuid.uuid4().hex
            print(json.dumps(headers, indent=2))
            return 0
        queue = Queue.from_config(cfg)
        if args.cmd == "work":
            return work(cfg, queue, args.apply, args.max_jobs, args.loop, args.poll, args.worker)
        if args.cmd == "replay":
            if not args.all and not args.job:
                raise ConfigError("replay needs --job ID (repeatable) or --all")
            ids = queue.replay(None if args.all else args.job, args.by)
            print(f"requeued {len(ids)} dead job(s): {ids}")
            return 0
        if args.cmd == "stats":
            s = queue.stats()
            if args.json:
                print(json.dumps(s, indent=2, default=str))
            else:
                age = s["oldest_queued_age_seconds"]
                print(f"events {s['events']}  jobs {s['jobs']}  oldest queued "
                      f"{'-' if age is None else f'{age}s'}")
                print(f"rejections {s['rejections']}")
                for d in s["dead_letters"]:
                    print(f"DEAD  job {d['job_id']} {d['event_id']} attempts {d['attempts']}: {d['last_error']}")
            return 1 if args.fail_on_dead and s["dead_letters"] else 0
    except ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
