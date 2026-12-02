"""A budget for one agent task's tool calls, kept in a SQLite file.

An agent with tools will keep calling them: retrying a search, paging through results,
pulling the same document twice. Each session (one agent task) gets a key and caps on
the number of calls and on the characters returned. Before a tool runs, `admit` checks
the key and the caps and hands back a call id and an allowance: the most characters
this call may return. After it runs, `record` stores what was returned. Once refused
for budget, a session stays refused, so an agent cannot loop on retries hoping a
reservation frees up.

    budget = Budget("out/tools.sqlite")
    key = budget.open_session("task-17", max_calls=12, max_chars=40_000, ttl_seconds=600)
    call_id, allowance = budget.admit(key, "search", {"q": "..."})   # or Refused
    payload = run_tool(..., max_chars=allowance)                      # your tool
    budget.record(call_id, "served", payload)
    budget.close("task-17")

Payloads are stored once, keyed by the sha256 of their canonical JSON
(`grounded.canonical`), and `entries` lists every call with its disposition and
`payload_sha256`. That is the receipt `grounded.served` checks: evidence counts only if
the model saw a payload this file recorded as served. Send the model
`canonical(payload)`, or any JSON that decodes to the same object.

Arguments are logged bounded (a capped number of names, list items and characters),
because they come from the model and can be arbitrarily large.

Time comes from `now`, a callable returning epoch seconds, so tests can move it.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import time
import uuid

from . import fsio
from .grounded import canonical

__all__ = ["Refused", "Budget", "DISPOSITIONS", "REFUSALS", "bound_arguments"]

DISPOSITIONS = ("served", "error", "refused", "cancelled")
REFUSALS = ("unknown_key", "closed", "expired", "budget_spent")

_MAX_TOOL_NAME = 64
_MAX_ARG_NAMES = 20
_MAX_ARG_NAME = 64
_MAX_LIST_ITEMS = 20
_MAX_STRING = 200
_MAX_INT_DIGITS = 40
_MAX_ARGUMENTS_JSON = 6000
_ELLIPSIS = "…"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    max_calls INTEGER NOT NULL,
    max_chars INTEGER NOT NULL,
    per_call INTEGER NOT NULL,
    opened_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    closed_at REAL,
    spent_at REAL
);
CREATE TABLE IF NOT EXISTS payloads (
    payload_sha256 TEXT PRIMARY KEY NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS calls (
    call_id TEXT PRIMARY KEY NOT NULL,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    sequence INTEGER NOT NULL,
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL,
    allowance INTEGER NOT NULL,
    disposition TEXT,
    payload_sha256 TEXT REFERENCES payloads(payload_sha256),
    handles TEXT,
    admitted REAL NOT NULL,
    recorded REAL,
    UNIQUE (session_id, sequence)
);
"""

# Characters a session has used: an unrecorded call holds its whole allowance, a
# recorded one costs what it returned. SQLite's length() stops at an embedded NUL, so
# the payload is measured by a Python function registered as code_points.
_USAGE = """
SELECT COUNT(c.call_id),
       COALESCE(MAX(c.sequence), 0),
       COALESCE(SUM(CASE WHEN c.recorded IS NULL THEN c.allowance
                         WHEN c.disposition IN ('served', 'error') THEN code_points(p.payload)
                         ELSE 0 END), 0)
FROM calls AS c
LEFT JOIN payloads AS p ON p.payload_sha256 = c.payload_sha256
WHERE c.session_id = ?
"""


class Refused(Exception):
    """The call may not run. `reason` is one of REFUSALS."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _key_hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _clean(text: str) -> str:
    # A lone surrogate (from a JSON "\ud800" escape) cannot be encoded for SQLite.
    return re.sub(r"[\ud800-\udfff]", "�", text)


def _bound_scalar(value):
    if isinstance(value, str):
        text = _clean(value[:_MAX_STRING])
        return text + _ELLIPSIS if len(value) > _MAX_STRING else text
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        try:
            text = str(value)
        except ValueError:      # past Python's int-to-str digit limit (3.11+)
            return _ELLIPSIS
        return text[:_MAX_INT_DIGITS] + _ELLIPSIS if len(text) > _MAX_INT_DIGITS else value
    if isinstance(value, float) and math.isfinite(value):
        return value
    return _ELLIPSIS


def bound_arguments(arguments) -> dict:
    """The tool arguments as they are logged: at most 20 names (sorted, each cut to 64
    characters), strings cut to 200 characters, lists to 20 scalar items, long integers
    to 40 digits; nested objects and non-finite numbers become "…". If that is still
    over 6000 characters of JSON, only `{"…": length}` is kept."""
    bounded = {}
    items = arguments.items() if isinstance(arguments, dict) else ()
    for name, value in sorted(((_clean(str(n)), v) for n, v in items), key=lambda kv: kv[0]):
        if len(name) > _MAX_ARG_NAME:
            name = name[:_MAX_ARG_NAME] + _ELLIPSIS
        if name in bounded:
            continue
        if isinstance(value, (list, tuple)):
            bounded[name] = [_bound_scalar(item) for item in value[:_MAX_LIST_ITEMS]]
        else:
            bounded[name] = _bound_scalar(value)
        if len(bounded) == _MAX_ARG_NAMES:
            break
    size = len(canonical(bounded).decode("utf-8"))
    return bounded if size <= _MAX_ARGUMENTS_JSON else {_ELLIPSIS: size}


class Budget:
    """Sessions, calls and payloads in one SQLite file. Safe to share between processes:
    every check-and-update runs in an immediate transaction."""

    def __init__(self, path: str, *, now=time.time):
        """`path` must pass `fsio.assert_write_allowed`; it is checked before the file
        or its directory is created."""
        self.path = fsio.assert_write_allowed(path)
        self.now = now
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with self._connect() as db:
            db.executescript(_SCHEMA)

    @contextlib.contextmanager
    def _connect(self):
        # isolation_level=None: transactions are opened explicitly with BEGIN IMMEDIATE,
        # so a read-then-write cannot interleave with another process's.
        db = sqlite3.connect(self.path, isolation_level=None, timeout=30)
        db.create_function("code_points", 1, len)
        try:
            yield db
        finally:
            db.close()

    @contextlib.contextmanager
    def _transaction(self):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

    def open_session(self, session_id: str, *, max_calls: int, max_chars: int,
                     ttl_seconds: float, per_call: int = 6000, key: str | None = None) -> str:
        """Start a session and return its key, the secret the agent's tool calls carry.
        A random key is made unless you pass one. Only its sha256 is stored. Raises
        ValueError if the session id or key is already in use."""
        key = key if key is not None else secrets.token_urlsafe(24)
        now = self.now()
        with self._transaction() as db:
            cursor = db.execute(
                "INSERT INTO sessions (session_id, key_hash, max_calls, max_chars, per_call,"
                " opened_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (session_id, _key_hash(key), int(max_calls), int(max_chars), int(per_call),
                 now, now + ttl_seconds))
            if cursor.rowcount == 0:
                raise ValueError("session id or key already exists")
        return key

    def session_of(self, key: str) -> str:
        """The session id the key belongs to, or Refused("unknown_key")."""
        with self._connect() as db:
            row = db.execute("SELECT session_id FROM sessions WHERE key_hash = ?",
                             (_key_hash(key),)).fetchone()
        if row is None:
            raise Refused("unknown_key")
        return row[0]

    def admit(self, key: str, tool: str, arguments=None) -> tuple[str, int]:
        """`(call_id, allowance)` for a call that may run, or raise Refused.

        The allowance is the most characters this call's payload may have: the per-call
        limit, or what is left of the session's characters if that is less. It is
        reserved until `record` replaces it with the payload's real size."""
        now = self.now()
        with self._transaction() as db:
            row = db.execute(
                "SELECT session_id, max_calls, max_chars, per_call, expires_at, closed_at,"
                " spent_at FROM sessions WHERE key_hash = ?", (_key_hash(key),)).fetchone()
            if row is None:
                raise Refused("unknown_key")
            session_id, max_calls, max_chars, per_call, expires_at, closed_at, spent_at = row
            if closed_at is not None:
                raise Refused("closed")
            if now >= expires_at:
                raise Refused("expired")
            if spent_at is not None:
                raise Refused("budget_spent")
            calls_used, last_sequence, chars_used = db.execute(_USAGE, (session_id,)).fetchone()
            allowance = min(per_call, max_chars - chars_used)
            spent = calls_used >= max_calls or allowance <= 0
            call_id = uuid.uuid4().hex
            if spent:
                # Raising here would roll the mark back; it is raised after the commit.
                db.execute("UPDATE sessions SET spent_at = ? WHERE session_id = ?",
                           (now, session_id))
            else:
                db.execute(
                    "INSERT INTO calls (call_id, session_id, sequence, tool, arguments,"
                    " allowance, admitted) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (call_id, session_id, last_sequence + 1,
                     _clean(str(tool)[:_MAX_TOOL_NAME]),
                     canonical(bound_arguments(arguments)).decode("utf-8"), allowance, now))
        if spent:
            raise Refused("budget_spent")
        return call_id, allowance

    def record(self, call_id: str, disposition: str, payload=None, handles=()) -> str | None:
        """Store what an admitted call returned; returns the payload's sha256, or None
        when there is no payload.

        `disposition` is one of DISPOSITIONS; "served" needs a payload (any JSON value).
        `handles` optionally names the evidence the payload carried. A payload longer
        than the call's allowance, in canonical JSON characters, raises ValueError and
        leaves the call unrecorded: the cap holds only if the tool keeps to it. Raises
        Refused("closed") once the session is closed, ValueError for an unknown or
        already recorded call."""
        if disposition not in DISPOSITIONS:
            raise ValueError(f"disposition must be one of {DISPOSITIONS}, got {disposition!r}")
        if disposition == "served" and payload is None:
            raise ValueError("a served call needs a payload")
        text = None if payload is None else canonical(payload).decode("utf-8")
        digest = None if text is None else hashlib.sha256(text.encode("utf-8")).hexdigest()
        now = self.now()
        with self._transaction() as db:
            row = db.execute(
                "SELECT c.recorded, c.allowance, s.closed_at FROM calls AS c"
                " JOIN sessions AS s ON s.session_id = c.session_id WHERE c.call_id = ?",
                (call_id,)).fetchone()
            if row is None:
                raise ValueError("unknown call id")
            recorded, allowance, closed_at = row
            if closed_at is not None:
                raise Refused("closed")
            if recorded is not None:
                raise ValueError("call already recorded")
            if text is not None and disposition in ("served", "error") \
                    and len(text) > allowance:
                raise ValueError(f"payload is {len(text)} characters; allowance is {allowance}")
            if text is not None:
                db.execute("INSERT INTO payloads (payload_sha256, payload) VALUES (?, ?)"
                           " ON CONFLICT (payload_sha256) DO NOTHING", (digest, text))
            db.execute(
                "UPDATE calls SET disposition = ?, payload_sha256 = ?, handles = ?,"
                " recorded = ? WHERE call_id = ?",
                (disposition, digest, json.dumps([str(h) for h in handles], ensure_ascii=False),
                 now, call_id))
        return digest

    def close(self, session_id: str) -> None:
        """End the session: later admits and records are refused, and calls still
        running are marked cancelled, which frees their reserved characters."""
        now = self.now()
        with self._transaction() as db:
            db.execute("UPDATE calls SET disposition = 'cancelled', handles = '[]',"
                       " recorded = ? WHERE session_id = ? AND recorded IS NULL",
                       (now, session_id))
            db.execute("UPDATE sessions SET closed_at = ? WHERE session_id = ?"
                       " AND closed_at IS NULL", (now, session_id))

    def remaining(self, session_id: str) -> dict:
        """`{"calls": n, "chars": n}` left in the session, never negative. Raises
        ValueError for an unknown session."""
        with self._connect() as db:
            row = db.execute("SELECT max_calls, max_chars FROM sessions WHERE session_id = ?",
                             (session_id,)).fetchone()
            if row is None:
                raise ValueError("unknown session id")
            calls_used, _, chars_used = db.execute(_USAGE, (session_id,)).fetchone()
        return {"calls": max(0, row[0] - calls_used), "chars": max(0, row[1] - chars_used)}

    def entries(self, session_id: str) -> list[dict]:
        """Every call in the session in order: call_id, sequence, tool, arguments (as
        logged), allowance, disposition (None while running), payload_sha256, payload
        (decoded), handles, admitted and recorded (epoch seconds)."""
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            rows = [dict(r) for r in db.execute(
                "SELECT c.session_id, c.call_id, c.sequence, c.tool, c.arguments, c.allowance,"
                " c.disposition, c.payload_sha256, p.payload, c.handles, c.admitted,"
                " c.recorded FROM calls AS c"
                " LEFT JOIN payloads AS p ON p.payload_sha256 = c.payload_sha256"
                " WHERE c.session_id = ? ORDER BY c.sequence", (session_id,))]
        for row in rows:
            row["arguments"] = json.loads(row["arguments"])
            if row["payload"] is not None:
                row["payload"] = json.loads(row["payload"])
            if row["handles"] is not None:
                row["handles"] = json.loads(row["handles"])
        return rows
