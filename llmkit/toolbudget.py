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

`note(call_id, key, value)` attaches server-side facts to a call after the fact, such
as stage timings (`{"search": 0.12, "rank": 0.03}`); they stay out of the payload, so
equal calls still hash equal.

The agent loop around it, with the pure helpers below:

    try:
        call_id, allowance = budget.admit(key, tool, args, soft=True)
    except Refused as refusal:           # "stopped": send a stop, record nothing
        return soft_stop_result() if refusal.reason == "stopped" else error_for(refusal)
    left = budget.remaining(session)["calls"]
    if soft_stop_reason(allowance, budget.counts(session)):
        budget.record(call_id, "stopped", soft_stop_result())
        return soft_stop_result()
    try:
        result = fit_items(run_tool(args), allowance, notes=[countdown_note(left)])
    except ToolError as error:
        if error.code == "too_small":    # not even an empty result fits: stop as above
            ...
        budget.record(call_id, "error", error.payload(call_id))   # also held to allowance
        return error.payload(call_id)
    budget.record(call_id, "served", result)
    return result

The soft stop exists because an agent handed an error retries it. Past the budget, after
an earlier stop, or after repeated bad arguments, it gets an ordinary result whose note
says to answer now from what it has, which it acts on. `fit_items` drops trailing
items until the payload fits the allowance and says how many it left out.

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

__all__ = ["Refused", "Budget", "DISPOSITIONS", "REFUSALS", "bound_arguments",
           "ToolError", "echo", "fit_items", "COUNTDOWN_NOTES", "countdown_note",
           "STOP_NOTE", "soft_stop_result", "soft_stop_reason"]

DISPOSITIONS = ("served", "error", "refused", "cancelled", "stopped")
REFUSALS = ("unknown_key", "closed", "expired", "budget_spent", "stopped")

STOP_NOTE = "No more tool calls: answer now from what you have."
COUNTDOWN_NOTES = {
    2: "2 tool calls left for this task.",
    1: "1 tool call left for this task.",
    0: "That was the last tool call: answer now from what you have.",
}
LEFT_OUT_HOW = "Narrow the request."

_MAX_TOOL_NAME = 64
_MAX_ARG_NAMES = 20
_MAX_ARG_NAME = 64
_MAX_LIST_ITEMS = 20
_MAX_STRING = 200
_MAX_INT_DIGITS = 40
_MAX_ARGUMENTS_JSON = 6000
_ELLIPSIS = "…"
_MAX_ERROR_MESSAGE = 200
_MAX_ECHO = 60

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
    notes TEXT,
    UNIQUE (session_id, sequence)
);
"""

# Calls and characters a session has used. A stop (a call admitted with no allowance,
# or recorded "stopped") uses neither, and is counted on its own. An unrecorded call
# holds its whole allowance, a recorded one costs what it returned. SQLite's length()
# stops at an embedded NUL, so the payload is measured by a Python function registered
# as code_points.
_USAGE = """
SELECT COUNT(CASE WHEN c.allowance > 0 AND c.disposition IS NOT 'stopped' THEN 1 END),
       COALESCE(MAX(c.sequence), 0),
       COALESCE(SUM(CASE WHEN c.recorded IS NULL THEN c.allowance
                         WHEN c.disposition IN ('served', 'error') THEN code_points(p.payload)
                         ELSE 0 END), 0),
       COUNT(CASE WHEN c.allowance = 0 OR c.disposition = 'stopped' THEN 1 END)
FROM calls AS c
LEFT JOIN payloads AS p ON p.payload_sha256 = c.payload_sha256
WHERE c.session_id = ?
"""


class Refused(Exception):
    """The call may not run. `reason` is one of REFUSALS."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class ToolError(Exception):
    """A tool's failure, worded for the model. The message has lone surrogates replaced
    and is cut to 200 characters, since it often echoes model input; `details` are
    extra fields for the error payload (`code` and `message` win on a clash)."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        message = _clean(str(message))
        if len(message) > _MAX_ERROR_MESSAGE:
            message = message[:_MAX_ERROR_MESSAGE - 1] + _ELLIPSIS
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def payload(self, call_id: str | None = None) -> dict:
        """`{"call_id"?, "error": {"code", "message", ...details}}`, ready to record
        with disposition "error"."""
        error = {**(self.details or {}), "code": self.code, "message": self.message}
        return {"error": error} if call_id is None else {"call_id": call_id, "error": error}


def echo(value, limit: int = _MAX_ECHO) -> str:
    """`value` as text fit to quote back in an error message: lone surrogates replaced,
    cut to `limit` characters plus "…". Model input can be any length."""
    text = _clean(str(value))
    return text if len(text) <= limit else text[:limit] + _ELLIPSIS


def _size(obj) -> int:
    return len(canonical(obj).decode("utf-8"))


def fit_items(items, allowance: int, *, wrap=None, notes=(), omitted: int = 0,
              how: str = LEFT_OUT_HOW) -> dict:
    """`{"items", "left_out"[, "note"]}` with as many leading items as fit.

    Size is the canonical JSON of `wrap(result)` (the result itself by default), the
    same measure `Budget.record` holds to the allowance. Items are dropped from the end,
    so rank them best first. `left_out` is None, or `{"items": n, "how": how}` counting
    the dropped items plus `omitted` (items the tool already cut, e.g. past a top-k).
    Falsy notes are skipped, so `countdown_note(...)` can be passed as is. Raises
    ToolError("too_small") when even the result with no items does not fit."""
    wrap = wrap or (lambda result: result)
    notes = [note for note in notes if note]
    kept = list(items)
    dropped = 0
    while True:
        count = dropped + omitted
        result = {"items": kept,
                  "left_out": {"items": count, "how": how} if count else None}
        if notes:
            result["note"] = notes
        if _size(wrap(result)) <= allowance:
            return result
        if not kept:
            raise ToolError("too_small", "The empty result exceeds the allowance.")
        kept.pop()
        dropped += 1


def countdown_note(calls_left: int, notes: dict = COUNTDOWN_NOTES) -> str | None:
    """The note to attach when `calls_left` (after this call) is 2, 1 or 0, else None.
    Warned ahead, an agent plans its last calls instead of being cut off mid-search."""
    return notes.get(calls_left)


def soft_stop_result(note: str = STOP_NOTE) -> dict:
    """A non-error result with no items whose note tells the agent to answer now."""
    return {"items": [], "left_out": None, "note": [note]}


def soft_stop_reason(allowance: int, counts: dict, *, max_bad_arguments: int = 2,
                     bad_code: str = "bad_arguments") -> str | None:
    """Why an admitted call should get `soft_stop_result` instead of running, or None.

    "budget_spent" for a soft admit with no allowance; "stopped" once any earlier call
    was stopped, so an agent told to stop is not let back in; "bad_arguments" after
    `max_bad_arguments` errors with that code, which means the agent is guessing at the
    schema. `counts` is `Budget.counts(session_id)`."""
    if allowance <= 0:
        return "budget_spent"
    if counts.get("stops", 0):
        return "stopped"
    if counts.get("errors", {}).get(bad_code, 0) >= max_bad_arguments:
        return bad_code
    return None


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
            columns = {row[1] for row in db.execute("PRAGMA table_info(calls)")}
            if "notes" not in columns:
                # A file made before notes existed.
                try:
                    db.execute("ALTER TABLE calls ADD COLUMN notes TEXT")
                except sqlite3.OperationalError:
                    pass    # another process added it first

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

    def admit(self, key: str, tool: str, arguments=None, *, soft: bool = False,
              max_stops: int = 4) -> tuple[str, int]:
        """`(call_id, allowance)` for a call that may run, or raise Refused.

        The allowance is the most characters this call's payload may have: the per-call
        limit, or what is left of the session's characters if that is less. It is
        reserved until `record` replaces it with the payload's real size.

        With `soft=True` a spent budget is not marked spent: the call is admitted with
        allowance 0 so you can answer it with `soft_stop_result` and record it
        "stopped". Once the session has `max_stops` stops, Refused("stopped"): an agent
        that ignores the note gets nothing more recorded. Use one mode per session; a
        session a hard admit marked spent stays budget_spent."""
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
            calls_used, last_sequence, chars_used, stops = db.execute(
                _USAGE, (session_id,)).fetchone()
            if soft and stops >= max_stops:
                raise Refused("stopped")
            allowance = min(per_call, max_chars - chars_used)
            spent = calls_used >= max_calls or allowance <= 0
            call_id = uuid.uuid4().hex
            if spent and soft:
                allowance, spent = 0, False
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
        `handles` optionally names the evidence the payload carried. A "stopped" call's
        payload is stored but not charged. A served or error payload longer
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
            calls_used, _, chars_used, _ = db.execute(_USAGE, (session_id,)).fetchone()
        return {"calls": max(0, row[0] - calls_used), "chars": max(0, row[1] - chars_used)}

    def counts(self, session_id: str) -> dict:
        """`{"stops": n, "errors": {code: n}}`: calls stopped (or admitted soft with no
        allowance), and "error" calls by their payload's `error.code` (see
        `ToolError.payload`), for `soft_stop_reason`."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT c.allowance, c.disposition, p.payload FROM calls AS c"
                " LEFT JOIN payloads AS p ON p.payload_sha256 = c.payload_sha256"
                " WHERE c.session_id = ?", (session_id,)).fetchall()
        stops, errors = 0, {}
        for allowance, disposition, payload in rows:
            if allowance == 0 or disposition == "stopped":
                stops += 1
            elif disposition == "error" and payload is not None:
                error = json.loads(payload)
                error = error.get("error") if isinstance(error, dict) else None
                code = error.get("code") if isinstance(error, dict) else None
                if isinstance(code, str):
                    errors[code] = errors.get(code, 0) + 1
        return {"stops": stops, "errors": errors}

    def note(self, call_id: str, key: str, value) -> None:
        """Set `key` to `value` (any JSON value) in the call's notes, replacing an
        earlier value for that key. Allowed at any time, even after `record` or `close`:
        notes are the server's bookkeeping, not part of what the model saw. Raises
        ValueError for an unknown call."""
        with self._transaction() as db:
            row = db.execute("SELECT notes FROM calls WHERE call_id = ?",
                             (call_id,)).fetchone()
            if row is None:
                raise ValueError("unknown call id")
            notes = json.loads(row[0]) if row[0] is not None else {}
            notes[str(key)] = value
            db.execute("UPDATE calls SET notes = ? WHERE call_id = ?",
                       (canonical(notes).decode("utf-8"), call_id))

    def notes(self, session_id: str, key: str | None = None) -> list:
        """Each call's notes in sequence order: the whole dict ({} for none), or with
        `key`, that value (None where unset)."""
        with self._connect() as db:
            rows = db.execute("SELECT notes FROM calls WHERE session_id = ?"
                              " ORDER BY sequence", (session_id,)).fetchall()
        out = [json.loads(text) if text is not None else {} for (text,) in rows]
        return out if key is None else [notes.get(key) for notes in out]

    def entries(self, session_id: str) -> list[dict]:
        """Every call in the session in order: call_id, sequence, tool, arguments (as
        logged), allowance, disposition (None while running), payload_sha256, payload
        (decoded), handles, admitted and recorded (epoch seconds), notes ({} for none)."""
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            rows = [dict(r) for r in db.execute(
                "SELECT c.session_id, c.call_id, c.sequence, c.tool, c.arguments, c.allowance,"
                " c.disposition, c.payload_sha256, p.payload, c.handles, c.admitted,"
                " c.recorded, c.notes FROM calls AS c"
                " LEFT JOIN payloads AS p ON p.payload_sha256 = c.payload_sha256"
                " WHERE c.session_id = ? ORDER BY c.sequence", (session_id,))]
        for row in rows:
            row["arguments"] = json.loads(row["arguments"])
            if row["payload"] is not None:
                row["payload"] = json.loads(row["payload"])
            if row["handles"] is not None:
                row["handles"] = json.loads(row["handles"])
            row["notes"] = json.loads(row["notes"]) if row["notes"] is not None else {}
        return rows
