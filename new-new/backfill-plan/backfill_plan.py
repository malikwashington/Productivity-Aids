#!/usr/bin/env python3
"""backfill_plan.py - split a backfill into chunks, run them resumably, and plan partition retention.

Answers "how do I reload two years of history without babysitting it, and pick up exactly where it
stopped when chunk 143 fails at 3am?": a range becomes a ledger of chunks, each chunk runs one
command, and the ledger records what is done. Re-running `run` skips every chunk marked done.

Usage:
    python backfill_plan.py plan --start 2026-01-01 --end 2026-03-31 --grain day|week|month --ledger L.json
    python backfill_plan.py plan --key-start 1 --key-end 100000 --keys-per-chunk 5000 --ledger L.json
    python backfill_plan.py run  --ledger L.json --cmd '["python", "load.py", "--from", "{start}", "--to", "{end}"]'
                                 [--preset aws/athena_ctas.preset.json] [--workers 4] [--retries 2]
                                 [--backoff 5] [--timeout 3600] [--only-failed] [--dry-run]
    python backfill_plan.py status --ledger L.json
    python backfill_plan.py retention --partitions parts.txt --days 400 [--today 2026-12-18]
                                 [--drop-template "ALTER TABLE t DROP PARTITION (dt='{date}');"] [--apply]

Inputs:
    plan       a date range (inclusive start, inclusive end) cut by day/week/month, or an integer key
               range cut into N keys per chunk. Chunk `end` is EXCLUSIVE (half-open), so chunks never
               overlap: {start: 2026-01-01, end: 2026-01-02}.
    --cmd      a JSON argv list (or a plain string, split with shlex). Placeholders {start}, {end},
               {chunk_id} are replaced inside each argv element. No shell is involved, so a value can
               never inject a command.
    --preset   a JSON file {"cmd": [...], "notes": "..."}; vendor presets live in aws/ and databricks/.
    retention  a text file of partition names, one per line, each containing a YYYY-MM-DD or
               YYYYMMDD date (dt=2026-01-01, p20260101, 2026/01/01 ...). The drop template may use
               {partition} (the line as given) and {date} (the parsed date, YYYY-MM-DD).

Outputs:
    the ledger JSON (chunks with status pending|running|done|failed, attempts, last_rc,
    last_error tail, started_at/finished_at). It is rewritten atomically after every chunk.
    status prints counts and the failed chunks. retention prints the expired partitions; with
    --apply it prints the drop statements (to stdout, or --out FILE) - it never executes them.

Exit codes: 0 clean, 1 a chunk failed (run) / chunks not done (status --strict) / partitions
expired (retention), 2 bad input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LEDGER_VERSION = "0.1.0"
PLACEHOLDERS = ("{start}", "{end}", "{chunk_id}")
DATE_RES = [re.compile(r"(\d{4})-(\d{2})-(\d{2})"), re.compile(r"(\d{4})/(\d{2})/(\d{2})"),
            re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)")]


class BadInput(Exception):
    pass


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_date(s: str) -> dt.date:
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        raise BadInput(f"not a YYYY-MM-DD date: {s!r}")


def add_month(d: dt.date) -> dt.date:
    return dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)


# ---------------------------------------------------------------- plan
def date_chunks(start: dt.date, end: dt.date, grain: str) -> list:
    if end < start:
        raise BadInput("--end is before --start")
    stop = end + dt.timedelta(days=1)          # inclusive end -> exclusive bound
    out, cur = [], start
    while cur < stop:
        if grain == "day":
            nxt = cur + dt.timedelta(days=1)
        elif grain == "week":                 # ISO weeks: boundaries on Mondays
            nxt = cur + dt.timedelta(days=7 - cur.weekday())
        elif grain == "month":
            nxt = add_month(cur)
        else:
            raise BadInput(f"unknown grain {grain!r}")
        nxt = min(nxt, stop)
        out.append((cur.isoformat(), nxt.isoformat()))
        cur = nxt
    return out


def key_chunks(lo: int, hi: int, n: int) -> list:
    if n <= 0 or hi < lo:
        raise BadInput("need --keys-per-chunk > 0 and --key-end >= --key-start")
    return [(str(k), str(min(k + n, hi + 1))) for k in range(lo, hi + 1, n)]


def build_ledger(pairs: list, kind: str, meta: dict) -> dict:
    width = len(str(len(pairs)))
    chunks = [{"id": f"c{str(i + 1).zfill(width)}", "start": s, "end": e, "status": "pending",
               "attempts": 0} for i, (s, e) in enumerate(pairs)]
    return {"ledger_version": LEDGER_VERSION, "kind": kind, "created_at": now(),
            "end_is_exclusive": True, **meta, "chunks": chunks}


def save_ledger(path: Path, ledger: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".ledger-", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(ledger, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)                      # atomic: a crash never leaves half a ledger


def load_ledger(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BadInput(f"cannot read ledger {path}: {e}")
    if not isinstance(data.get("chunks"), list):
        raise BadInput(f"{path} has no chunks list")
    return data


def cmd_plan(a) -> int:
    ledger_path = Path(a.ledger)
    if a.start or a.end:
        if not (a.start and a.end):
            raise BadInput("--start and --end go together")
        pairs = date_chunks(parse_date(a.start), parse_date(a.end), a.grain)
        led = build_ledger(pairs, "date", {"grain": a.grain, "range": [a.start, a.end]})
    elif a.key_start is not None and a.key_end is not None:
        pairs = key_chunks(a.key_start, a.key_end, a.keys_per_chunk)
        led = build_ledger(pairs, "key", {"keys_per_chunk": a.keys_per_chunk,
                                          "range": [a.key_start, a.key_end]})
    else:
        raise BadInput("give --start/--end or --key-start/--key-end")
    if ledger_path.exists() and not a.force:
        raise BadInput(f"{ledger_path} exists; it may hold progress. Use --force to replace it.")
    save_ledger(ledger_path, led)
    print(f"planned {len(led['chunks'])} chunks -> {ledger_path}")
    return 0


# ---------------------------------------------------------------- run
def resolve_cmd(a) -> list:
    raw = a.cmd
    if a.preset:
        try:
            raw = json.loads(Path(a.preset).read_text(encoding="utf-8"))["cmd"]
        except (OSError, ValueError, KeyError) as e:
            raise BadInput(f"bad preset {a.preset}: {e}")
    if raw is None:
        raise BadInput("give --cmd or --preset")
    if isinstance(raw, str):
        s = raw.strip()
        raw = json.loads(s) if s.startswith("[") else shlex.split(s)
    if not raw or not all(isinstance(x, str) for x in raw):
        raise BadInput("command must be a non-empty list of strings")
    if not any(p in x for x in raw for p in ("{start}", "{end}")):
        raise BadInput("command uses neither {start} nor {end}: every chunk would do the same thing")
    return raw


def render(template: list, chunk: dict) -> list:
    out = []
    for arg in template:                       # str.replace, not str.format: JSON braces survive
        for p, v in (("{start}", chunk["start"]), ("{end}", chunk["end"]), ("{chunk_id}", chunk["id"])):
            arg = arg.replace(p, v)
        out.append(arg)
    return out


def run_chunk(chunk: dict, template: list, a, lock: threading.Lock, save) -> None:
    argv = render(template, chunk)
    for attempt in range(a.retries + 1):
        with lock:
            chunk.update(status="running", started_at=now())
            chunk["attempts"] = chunk.get("attempts", 0) + 1
            save()
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=a.timeout)
            rc, err = p.returncode, (p.stderr or p.stdout or "")[-500:]
        except subprocess.TimeoutExpired:
            rc, err = -1, f"timed out after {a.timeout}s"
        except OSError as e:
            rc, err = -2, f"could not start: {e}"
        with lock:
            chunk.update(last_rc=rc, finished_at=now())
            if rc == 0:
                chunk["status"] = "done"
                chunk.pop("last_error", None)
                save()
                print(f"done    {chunk['id']} {chunk['start']}..{chunk['end']}", flush=True)
                return
            chunk.update(status="failed", last_error=err.strip())
            save()
        print(f"FAILED  {chunk['id']} rc={rc} attempt {attempt + 1}/{a.retries + 1}", flush=True)
        if attempt < a.retries:
            time.sleep(a.backoff * (2 ** attempt))


def cmd_run(a) -> int:
    path = Path(a.ledger)
    led = load_ledger(path)
    template = resolve_cmd(a)
    if a.workers < 1:
        raise BadInput("--workers must be >= 1")
    want = ("failed",) if a.only_failed else ("pending", "failed", "running")
    todo = [c for c in led["chunks"] if c["status"] in want]   # "running" = interrupted last time
    skipped = sum(1 for c in led["chunks"] if c["status"] == "done")
    print(f"{len(todo)} to run, {skipped} already done (skipped)")
    if a.dry_run:
        for c in todo:
            print(" ".join(shlex.quote(x) for x in render(template, c)))
        return 0
    lock = threading.Lock()

    def save():
        save_ledger(path, led)

    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        list(pool.map(lambda c: run_chunk(c, template, a, lock, save), todo))
    failed = [c["id"] for c in led["chunks"] if c["status"] == "failed"]
    print(f"finished: {sum(c['status'] == 'done' for c in led['chunks'])} done, {len(failed)} failed")
    return 1 if failed else 0


# ---------------------------------------------------------------- status
def cmd_status(a) -> int:
    led = load_ledger(Path(a.ledger))
    counts = {}
    for c in led["chunks"]:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    total = len(led["chunks"])
    print(f"{total} chunks: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    for c in led["chunks"]:
        if c["status"] == "failed":
            print(f"  failed {c['id']} {c['start']}..{c['end']} rc={c.get('last_rc')} "
                  f"{(c.get('last_error') or '')[-120:]!r}")
    if counts.get("failed"):
        return 1
    return 1 if a.strict and counts.get("done", 0) != total else 0


# ---------------------------------------------------------------- retention
def partition_date(name: str):
    for rx in DATE_RES:
        m = rx.search(name)
        if m:
            try:
                return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                continue
    return None


def cmd_retention(a) -> int:
    try:
        names = [l.strip() for l in Path(a.partitions).read_text(encoding="utf-8").splitlines()]
    except OSError as e:
        raise BadInput(f"cannot read {a.partitions}: {e}")
    names = [n for n in names if n and not n.startswith("#")]
    today = parse_date(a.today) if a.today else dt.date.today()
    cutoff = today - dt.timedelta(days=a.days)
    expired, undated = [], []
    for n in names:
        d = partition_date(n)
        if d is None:
            undated.append(n)
        elif d < cutoff:
            expired.append((n, d))
    print(f"{len(names)} partitions, cutoff {cutoff} (older than {a.days} days): "
          f"{len(expired)} expired, {len(undated)} without a date (kept)", file=sys.stderr)
    if not a.apply:
        for n, d in expired:
            print(f"EXPIRED {n}  ({d})")
        if expired:
            print("preview only: add --apply to print the drop statements", file=sys.stderr)
        return 1 if expired else 0
    if "{partition}" not in a.drop_template and "{date}" not in a.drop_template:
        raise BadInput("--drop-template must contain {partition} or {date}")
    stmts = [a.drop_template.replace("{partition}", n).replace("{date}", d.isoformat()) for n, d in expired]
    text = "\n".join(stmts) + ("\n" if stmts else "")
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"wrote {len(stmts)} statements -> {a.out}", file=sys.stderr)
    else:
        sys.stdout.write(text)
    return 1 if expired else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd_name", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--start"); p.add_argument("--end")
    p.add_argument("--grain", default="day", choices=["day", "week", "month"])
    p.add_argument("--key-start", type=int); p.add_argument("--key-end", type=int)
    p.add_argument("--keys-per-chunk", type=int, default=10000)
    p.add_argument("--ledger", required=True); p.add_argument("--force", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("--ledger", required=True); r.add_argument("--cmd"); r.add_argument("--preset")
    r.add_argument("--workers", type=int, default=1); r.add_argument("--retries", type=int, default=2)
    r.add_argument("--backoff", type=float, default=5.0); r.add_argument("--timeout", type=float, default=3600)
    r.add_argument("--only-failed", action="store_true"); r.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("status")
    s.add_argument("--ledger", required=True); s.add_argument("--strict", action="store_true")
    t = sub.add_parser("retention")
    t.add_argument("--partitions", required=True); t.add_argument("--days", type=int, required=True)
    t.add_argument("--today"); t.add_argument("--apply", action="store_true"); t.add_argument("--out")
    t.add_argument("--drop-template", default="ALTER TABLE <schema>.<table> DROP IF EXISTS PARTITION (dt='{date}');")
    a = ap.parse_args(argv)
    try:
        return {"plan": cmd_plan, "run": cmd_run, "status": cmd_status, "retention": cmd_retention}[a.cmd_name](a)
    except BadInput as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
