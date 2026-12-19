#!/usr/bin/env python3
"""llm_audit.py - append-only, hash-chained JSONL log of every model call.

Answers "who asked which model what, for which purpose, at what cost, and has anyone edited,
removed or reordered a line since?". Each record carries the sha256 of the previous record, so
a deleted, edited or reordered line breaks the chain and `verify` exits 1.

    sha256 = sha256(canonical JSON of the record without its sha256 field)
    prev_sha256 = the previous record's sha256 (64 zeros for the first record ever)

Content storage (what the log holds about the prompt and response text):
    hash      (default) only prompt_sha256 / response_sha256. The log itself holds no content.
    redacted  the content after a redaction hook (built-in basic patterns, or your own function)
    full      content goes to a SEPARATE restricted file <log>.content.jsonl; the record holds
              content_ref = sha256 of that line. Restrict that file far more tightly than the log.

Daily rotation (rotate="daily") writes <stem>-YYYY-MM-DD.jsonl. The chain carries across files:
the first record of a new day links to the last hash of the previous file, and seq keeps counting.

Usage:
    python llm_audit.py append --log audit/llm.jsonl --event '{"actor": "...", ...}' [--content hash]
    python llm_audit.py verify --log audit/llm.jsonl [--allow-truncated-head]
    python llm_audit.py report --log audit/llm.jsonl [--out AUDIT.md]
    python llm_audit.py export --log audit/llm.jsonl --csv out.csv

Inputs:
    --log      the log path. With daily rotation, pass the base path; rotated siblings are found.
    --event    one JSON event (llm_client builds these). Unknown keys are kept under "extra".

Outputs:
    verify     one line per problem; "chain ok: N records" when clean
    report     Markdown summary by actor, purpose and model (calls, tokens, cost)
    export     CSV, one row per record

Exit codes: 0 ok, 1 verify found a problem, 2 bad input.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import socket
import sys
import time
import uuid
from pathlib import Path
from typing import Callable, Dict, List, Optional

GENESIS = "0" * 64
FIELDS = ["seq", "ts", "actor", "purpose", "provider", "model", "params", "prompt_sha256",
          "response_sha256", "redaction_profile", "tokens", "cost", "tool_calls", "approval_ref",
          "prev_sha256", "sha256"]
CONTENT_MODES = ("hash", "redacted", "full")
ROTATED = re.compile(r"^(?P<stem>.+)-(?P<day>\d{4}-\d{2}-\d{2})$")

BUILTIN_REDACTIONS = [
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[EMAIL]"),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{12,}\b"), "[KEY]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}"), "Bearer [TOKEN]"),
    (re.compile(r"\b\d[\d -]{7,}\d\b"), "[NUMBER]"),
]


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def record_hash(rec: dict) -> str:
    return sha256_text(canonical({k: v for k, v in rec.items() if k != "sha256"}))


def builtin_redact(text: str) -> str:
    for pat, repl in BUILTIN_REDACTIONS:
        text = pat.sub(repl, text)
    return text


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# --------------------------------------------------------------------------------------- files
def log_files(path) -> List[Path]:
    """All files of one log, in chain order: rotated <stem>-YYYY-MM-DD.jsonl by date, then the base."""
    p = Path(path)
    if p.is_dir():
        files = sorted(f for f in p.glob("*.jsonl") if not f.name.endswith(".content.jsonl"))
        return files
    rotated = []
    if p.parent.is_dir():
        for f in p.parent.glob(f"{p.stem}-*{p.suffix or '.jsonl'}"):
            m = ROTATED.match(f.stem)
            if m and m.group("stem") == p.stem and not f.name.endswith(".content.jsonl"):
                rotated.append((m.group("day"), f))
    out = [f for _, f in sorted(rotated)]
    if p.is_file():
        out.append(p)
    return out


def _last_line(path: Path) -> Optional[str]:
    with path.open("rb") as fh:
        fh.seek(0, os.SEEK_END)
        end = fh.tell()
        if end == 0:
            return None
        size, data = 1024, b""
        while True:
            start = max(0, end - size)
            fh.seek(start)
            data = fh.read(end - start)
            lines = [ln for ln in data.splitlines() if ln.strip()]
            if len(lines) >= 2 or start == 0:
                return lines[-1].decode("utf-8") if lines else None
            size *= 4


def read_records(path) -> List[tuple]:
    """[(file, line_no, record_or_None, raw)] across all files of the log."""
    out = []
    for f in log_files(path):
        for i, raw in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if not raw.strip():
                continue
            try:
                out.append((f, i, json.loads(raw), raw))
            except ValueError:
                out.append((f, i, None, raw))
    return out


class _Lock:
    """Cross-process lock file holding {"pid", "host", "token"}. Self-contained (os, json, time,
    socket, uuid only) so it can be copied verbatim into sibling modules.

    A held lock is broken only when it names this host and a pid that is no longer alive; age alone
    never breaks it. A lock file that is empty or unparseable (a writer crashed between create and
    write, or is mid-create) is left alone until its mtime is older than GRACE seconds. Release
    removes the file only if it still carries this holder's token.

    Breaking is serialised through <lock>.break, which carries its own token and is released only
    by its owner. Assumption: a breaker never stalls inside the guard for longer than GUARD_GRACE
    (it does one read and one unlink); a guard older than that is presumed abandoned.
    Liveness: os.kill(pid, 0) on POSIX; OpenProcess/GetExitCodeProcess via ctypes on Windows,
    where os.kill would terminate the process."""

    GRACE = 5.0
    GUARD_GRACE = 60.0

    def __init__(self, path: Path, timeout: float = 10.0):
        self.path, self.timeout = Path(path), timeout
        self.token = uuid.uuid4().hex

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except FileNotFoundError:
            raise
        except (OSError, ValueError):
            return None

    def _observe(self):
        """Raw text of the lock file if it is breakable now, else None."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None                       # already gone; the next create attempt will win
        except OSError:
            return None
        try:
            holder = json.loads(raw)
        except ValueError:
            holder = None
        if not isinstance(holder, dict) or not isinstance(holder.get("pid"), int):
            try:
                return raw if time.time() - self.path.stat().st_mtime > self.GRACE else None
            except OSError:
                return None
        if holder.get("host") != socket.gethostname():
            return None
        return None if self._pid_alive(holder["pid"]) else raw

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        if pid <= 0:
            return True                       # never signal a process group; never break on it
        if os.name == "nt":
            return _Lock._pid_alive_windows(pid)
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            return True                       # PermissionError: alive, owned by another user
        return True

    @staticmethod
    def _pid_alive_windows(pid: int) -> bool:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() != 87  # 87 = ERROR_INVALID_PARAMETER: no such pid
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code)):
                return True
            return code.value == 259              # STILL_ACTIVE
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))

    def _break(self, observed: str) -> bool:
        """Remove the lock only if it is still exactly the stale file `observed`. Breaking is
        serialised through <lock>.break so a second breaker cannot delete a lock that a first
        breaker's successor has just created."""
        guard = self.path.with_name(self.path.name + ".break")
        gtoken = uuid.uuid4().hex
        try:
            fd = os.open(str(guard), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:                              # a live breaker holds it for microseconds
                if time.time() - guard.stat().st_mtime > self.GUARD_GRACE:
                    guard.unlink()
            except OSError:
                pass
            return False
        try:
            os.write(fd, gtoken.encode("ascii"))
        except OSError:
            pass
        finally:
            os.close(fd)
        try:
            if self._observe() != observed:
                return False                  # replaced or gone since we looked
            try:
                self.path.unlink()
            except OSError:
                return False
            return True
        finally:
            try:
                if guard.read_text(encoding="ascii") == gtoken:
                    guard.unlink()            # only our own guard
            except (OSError, ValueError):
                pass

    def _describe(self) -> str:
        try:
            raw = self.path.read_text(encoding="utf-8")
            age = time.time() - self.path.stat().st_mtime
            h = json.loads(raw)
            return f"held by pid {h.get('pid')} on {h.get('host')} for {age:.0f}s"
        except Exception:
            return "held by an unreadable lock file"

    def __enter__(self):
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                observed = self._observe()
                if observed is not None and self._break(observed):
                    continue
                if time.monotonic() > deadline:
                    raise TimeoutError(f"could not lock {self.path}: {self._describe()}")
                time.sleep(0.02)
                continue
            try:
                os.write(fd, json.dumps({"pid": os.getpid(), "host": socket.gethostname(),
                                         "token": self.token}).encode("utf-8"))
            except BaseException:
                os.close(fd)
                try:
                    self.path.unlink()
                except OSError:
                    pass
                raise
            os.close(fd)
            return self

    def __exit__(self, *exc):
        try:
            holder = self._read()
            if holder is not None and holder.get("token") == self.token:
                self.path.unlink()
        except OSError:
            pass


# --------------------------------------------------------------------------------------- writer
class AuditLog:
    def __init__(self, path, content: str = "hash", rotate: Optional[str] = None,
                 redact: Optional[Callable[[str], str]] = None, redaction_profile: Optional[str] = None,
                 clock: Callable[[], dt.datetime] = _utcnow):
        if content not in CONTENT_MODES:
            raise ValueError(f"content must be one of {CONTENT_MODES}")
        if rotate not in (None, "daily"):
            raise ValueError("rotate must be None or 'daily'")
        self.base = Path(path)
        self.content, self.rotate, self.clock = content, rotate, clock
        self.redact = redact or builtin_redact
        self.redaction_profile = redaction_profile or ("custom" if redact else "builtin-basic")

    def current_file(self, now: dt.datetime) -> Path:
        if self.rotate == "daily":
            return self.base.with_name(f"{self.base.stem}-{now:%Y-%m-%d}{self.base.suffix or '.jsonl'}")
        return self.base

    def content_file(self, log_file: Path) -> Path:
        return log_file.with_name(log_file.stem + ".content.jsonl")

    def _tail(self):
        for f in reversed(log_files(self.base)):
            line = _last_line(f)
            if line:
                rec = json.loads(line)
                return int(rec["seq"]), rec["sha256"]
        return 0, GENESIS

    def append(self, event: dict) -> dict:
        ev = dict(event)
        prompt, response = ev.pop("prompt", None), ev.pop("response", None)
        now = self.clock()
        self.base.parent.mkdir(parents=True, exist_ok=True)
        with _Lock(self.base.with_name(self.base.name + ".lock")):
            seq, prev = self._tail()
            rec = {k: ev.pop(k, None) for k in FIELDS if k not in ("seq", "ts", "prev_sha256", "sha256")}
            rec["seq"] = seq + 1
            rec["ts"] = now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            rec["actor"] = rec["actor"] or "unknown"
            rec["purpose"] = rec["purpose"] or "unspecified"
            rec["tool_calls"] = rec["tool_calls"] or []
            if rec["prompt_sha256"] is None and prompt is not None:
                rec["prompt_sha256"] = sha256_text(prompt if isinstance(prompt, str) else canonical(prompt))
            if rec["response_sha256"] is None and response is not None:
                rec["response_sha256"] = sha256_text(response if isinstance(response, str) else canonical(response))
            rec["content_mode"] = self.content
            target = self.current_file(now)
            if self.content == "redacted" and (prompt is not None or response is not None):
                rec["redaction_profile"] = rec["redaction_profile"] or self.redaction_profile
                rec["content"] = {"prompt": self.redact(_s(prompt)), "response": self.redact(_s(response))}
            elif self.content == "full" and (prompt is not None or response is not None):
                line = canonical({"seq": rec["seq"], "prompt": _s(prompt), "response": _s(response)})
                cf = self.content_file(target)
                new = not cf.exists()
                with cf.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                if new:
                    _restrict(cf)
                rec["content_ref"] = sha256_text(line)
            if ev:
                rec["extra"] = ev
            rec["prev_sha256"] = prev
            rec["sha256"] = record_hash(rec)
            with target.open("a", encoding="utf-8") as fh:
                fh.write(canonical(rec) + "\n")
        return rec


def _s(v) -> str:
    return "" if v is None else (v if isinstance(v, str) else canonical(v))


def _restrict(p: Path):
    """Owner read/write only where POSIX modes apply. On Windows set an ACL on the folder instead."""
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


# --------------------------------------------------------------------------------------- verify
def verify(path, allow_truncated_head: bool = False) -> List[str]:
    problems: List[str] = []
    rows = read_records(path)
    if not rows:
        return [f"no records found at {path}"]
    prev_seq, prev_sha = None, None
    for idx, (f, line, rec, _raw) in enumerate(rows):
        where = f"{f.name}:{line}"
        if rec is None:
            problems.append(f"{where}: not valid JSON")
            prev_seq, prev_sha = None, None
            continue
        if rec.get("sha256") != record_hash(rec):
            problems.append(f"{where}: seq {rec.get('seq')} edited (sha256 does not match its content)")
        seq = rec.get("seq")
        if idx == 0:
            if not allow_truncated_head and (seq != 1 or rec.get("prev_sha256") != GENESIS):
                problems.append(f"{where}: log does not start at seq 1 / genesis (head truncated?)")
        else:
            if prev_seq is not None and isinstance(seq, int):
                if seq < prev_seq + 1:
                    problems.append(f"{where}: seq {seq} after {prev_seq} (reordered or duplicated)")
                elif seq > prev_seq + 1:
                    problems.append(f"{where}: gap, seq {prev_seq + 1}..{seq - 1} missing")
            if prev_sha is not None and rec.get("prev_sha256") != prev_sha:
                problems.append(f"{where}: seq {seq} prev_sha256 does not link to the record before it")
        prev_seq = seq if isinstance(seq, int) else None
        prev_sha = rec.get("sha256")
    return problems


def verify_content(path) -> List[str]:
    """For content=full: every content_ref must match a line in the restricted content file."""
    problems = []
    for f in log_files(path):
        cf = f.with_name(f.stem + ".content.jsonl")
        hashes = set()
        if cf.is_file():
            hashes = {sha256_text(ln) for ln in cf.read_text(encoding="utf-8").splitlines() if ln.strip()}
        for i, raw in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if raw.strip():
                ref = json.loads(raw).get("content_ref")
                if ref and ref not in hashes:
                    problems.append(f"{f.name}:{i}: content_ref has no matching content line")
    return problems


# --------------------------------------------------------------------------------------- report/export
def records(path) -> List[dict]:
    return [r for _, _, r, _ in read_records(path) if r is not None]


def _agg(recs, key):
    out: Dict[str, dict] = {}
    for r in recs:
        k = str(r.get(key) or "-")
        a = out.setdefault(k, {"calls": 0, "in": 0, "out": 0, "cost": 0.0, "unpriced": 0})
        t = r.get("tokens") or {}
        a["calls"] += 1
        a["in"] += int(t.get("input_tokens") or 0)
        a["out"] += int(t.get("output_tokens") or 0)
        if isinstance(r.get("cost"), (int, float)):
            a["cost"] += r["cost"]
        else:
            a["unpriced"] += 1
    return out


def report(path) -> str:
    recs = records(path)
    probs = verify(path) if recs else []
    lines = ["# LLM audit report", "",
             f"- Log: `{Path(path).name}`  records: {len(recs)}",
             f"- Chain: {'OK' if not probs else f'**{len(probs)} problem(s)** - run verify'}"]
    if recs:
        lines.append(f"- Period: {recs[0].get('ts')} .. {recs[-1].get('ts')}")
        total = sum(r["cost"] for r in recs if isinstance(r.get("cost"), (int, float)))
        lines.append(f"- Total cost: ${total:.4f} (priced calls only)")
    for key, title in (("actor", "By actor"), ("purpose", "By purpose"), ("model", "By model")):
        lines += ["", f"## {title}", "", f"| {key} | calls | input tokens | output tokens | cost USD | unpriced |",
                  "|---|---:|---:|---:|---:|---:|"]
        for k, a in sorted(_agg(recs, key).items(), key=lambda kv: -kv[1]["cost"]):
            lines.append(f"| {k} | {a['calls']} | {a['in']} | {a['out']} | {a['cost']:.4f} | {a['unpriced']} |")
    tools: Dict[str, int] = {}
    for r in recs:
        for t in r.get("tool_calls") or []:
            tools[str(t)] = tools.get(str(t), 0) + 1
    if tools:
        lines += ["", "## Tool calls", "", "| tool | count |", "|---|---:|"]
        lines += [f"| {k} | {v} |" for k, v in sorted(tools.items(), key=lambda kv: -kv[1])]
    approvals = [r for r in recs if r.get("approval_ref")]
    lines += ["", f"Records with an approval_ref: {len(approvals)}", ""]
    return "\n".join(lines)


CSV_COLS = ["seq", "ts", "actor", "purpose", "provider", "model", "input_tokens", "output_tokens",
            "cache_read", "cache_write", "cost", "tool_calls", "approval_ref", "redaction_profile",
            "content_mode", "prompt_sha256", "response_sha256", "prev_sha256", "sha256"]


def export_csv(path, out) -> int:
    recs = records(path)
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(CSV_COLS)
        for r in recs:
            t = r.get("tokens") or {}
            row = dict(r, **{k: t.get(k) for k in ("input_tokens", "output_tokens", "cache_read", "cache_write")})
            row["tool_calls"] = ";".join(str(x) for x in r.get("tool_calls") or [])
            w.writerow(["" if row.get(c) is None else row.get(c) for c in CSV_COLS])
    return len(recs)


# --------------------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Append-only hash-chained LLM audit log.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("append")
    a.add_argument("--log", required=True)
    a.add_argument("--event", required=True, help="JSON object, or @file.json")
    a.add_argument("--content", choices=CONTENT_MODES, default="hash")
    a.add_argument("--rotate", choices=["daily"])
    v = sub.add_parser("verify")
    v.add_argument("--log", required=True)
    v.add_argument("--allow-truncated-head", action="store_true")
    r = sub.add_parser("report")
    r.add_argument("--log", required=True)
    r.add_argument("--out")
    e = sub.add_parser("export")
    e.add_argument("--log", required=True)
    e.add_argument("--csv", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "append":
            raw = args.event
            if raw.startswith("@"):
                raw = Path(raw[1:]).read_text(encoding="utf-8")
            ev = json.loads(raw)
            if not isinstance(ev, dict):
                raise ValueError("event must be a JSON object")
            rec = AuditLog(args.log, content=args.content, rotate=args.rotate).append(ev)
            print(f"appended seq {rec['seq']} {rec['sha256'][:12]}")
            return 0
        if args.cmd == "verify":
            probs = verify(args.log, args.allow_truncated_head) + verify_content(args.log)
            for p in probs:
                print(p)
            if not probs:
                print(f"chain ok: {len(records(args.log))} records")
            return 1 if probs else 0
        if args.cmd == "report":
            md = report(args.log)
            if args.out:
                Path(args.out).write_text(md, encoding="utf-8")
                print(f"wrote {args.out}")
            else:
                print(md)
            return 0
        if args.cmd == "export":
            n = export_csv(args.log, args.csv)
            print(f"wrote {n} rows to {args.csv}")
            return 0
    except (OSError, ValueError) as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
