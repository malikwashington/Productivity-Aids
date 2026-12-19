#!/usr/bin/env python3
"""logq.py - query JSON-lines logs (log-kit SCHEMA.md) across files, with no log platform.

Answers "what happened to this request, across every service, in order?" and "is there anything
at error level in this deploy window?". Works on what you can always get, even in a locked-down
environment: log files copied off a box, a container's stdout redirected to a file, or a CI
artifact.

Usage:
    python logq.py [filters] FILE_OR_DIR ...                  print matching records
    python logq.py --follow <correlation_id> FILE_OR_DIR ...  timeline of one request across files
    python logq.py count-by <field> [filters] FILE_OR_DIR ... (or --count-by)
    python logq.py slowest <N> [filters] FILE_OR_DIR ...      (or --slowest) by duration_ms
    python logq.py ... --fail-on error                        exit 1 if any match is >= that level

Filters (all ANDed):
    --level LEVEL          minimum level: debug | info | warn | error | fatal
    --where F=V            field equals (repeatable). Also F!=V, F~REGEX, F>N, F<N, and F? (field present)
    --since T / --until T  RFC3339 (2026-12-18T10:00:00Z) or relative to now: 30s, 15m, 2h, 7d
    --grep REGEX           regex over the raw line

Inputs:
    files, directories (every *.log, *.jsonl, *.json, *.ndjson inside, recursively) or - for stdin.
    Lines that are not JSON objects are skipped and counted on stderr. Field names may be flat
    ("err.type", the log-kit convention) or a dotted path into nested objects.

Output:
    default / --follow   text lines: ts  level  service  [event]  msg  (k=v ...)   or --json for raw
    count-by             value<TAB>count, most frequent first
    slowest              duration_ms, ts, service, event/msg, correlation_id

Exit codes: 0 ok (or no match for --fail-on), 1 --fail-on matched, 2 bad input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

LEVELS = {"trace": 5, "debug": 10, "info": 20, "warn": 30, "warning": 30, "error": 40, "fatal": 50, "critical": 50}
LOG_SUFFIXES = {".log", ".jsonl", ".json", ".ndjson"}
TS_RX = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:?\d{2})?$")
REL_RX = re.compile(r"^(\d+)([smhd])$")
WHERE_RX = re.compile(r"^([^=!~<>?]+)(!=|=|~|>|<|\?)(.*)$")
SHOWN = ("ts", "level", "msg", "service", "version", "env", "event", "logger")


def parse_ts(s: Any) -> Optional[dt.datetime]:
    if not isinstance(s, str):
        return None
    m = TS_RX.match(s.strip())
    if not m:
        return None
    y, mo, d, h, mi, se, frac, tz = m.groups()
    micro = int((frac or "0")[:6].ljust(6, "0"))
    tzinfo = dt.timezone.utc
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        digits = tz[1:].replace(":", "")
        tzinfo = dt.timezone(sign * dt.timedelta(hours=int(digits[:2]), minutes=int(digits[2:])))
    return dt.datetime(int(y), int(mo), int(d), int(h), int(mi), int(se), micro, tzinfo).astimezone(dt.timezone.utc)


def parse_when(s: str, now: Optional[dt.datetime] = None) -> dt.datetime:
    now = now or dt.datetime.now(dt.timezone.utc)
    m = REL_RX.match(s)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        return now - dt.timedelta(**{{"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}[unit]: n})
    t = parse_ts(s)
    if t is None:
        raise ValueError(f"not RFC3339 or relative (30s/15m/2h/7d): {s}")
    return t


def get_field(rec: Dict[str, Any], name: str) -> Any:
    if name in rec:
        return rec[name]
    cur: Any = rec
    for part in name.split("."):
        if isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        elif isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def level_of(rec: Dict[str, Any]) -> int:
    return LEVELS.get(str(rec.get("level", "")).lower(), 0)


class Filter:
    def __init__(self, level: Optional[str] = None, where: Optional[List[str]] = None, since: Optional[dt.datetime] = None,
                 until: Optional[dt.datetime] = None, grep: Optional[str] = None):
        self.min_level = LEVELS[level] if level else None
        self.since, self.until = since, until
        self.grep = re.compile(grep) if grep else None
        self.where: List[Tuple[str, str, Any]] = []
        for w in where or []:
            m = WHERE_RX.match(w)
            if not m:
                raise ValueError(f"--where must be F=V, F!=V, F~REGEX, F>N, F<N or F?: {w}")
            f, op, v = m.group(1).strip(), m.group(2), m.group(3)
            if op == "~":
                v = re.compile(v)
            elif op in "<>":
                v = float(v)
            elif op == "?" and v:
                raise ValueError(f"--where F? takes no value: {w}")
            self.where.append((f, op, v))

    def match(self, rec: Dict[str, Any], raw: str) -> bool:
        if self.min_level is not None and level_of(rec) < self.min_level:
            return False
        if self.since or self.until:
            t = parse_ts(rec.get("ts"))
            if t is None or (self.since and t < self.since) or (self.until and t > self.until):
                return False
        if self.grep and not self.grep.search(raw):
            return False
        for f, op, v in self.where:
            got = get_field(rec, f)
            s = "" if got is None else (json.dumps(got) if isinstance(got, (dict, list, bool)) else str(got))
            if op == "?" and got is None:
                return False
            if op == "=" and (got is None or s != v):
                return False
            if op == "!=" and s == v:
                return False
            if op == "~" and (got is None or not v.search(s)):
                return False
            if op in "<>":
                try:
                    n = float(got)
                except (TypeError, ValueError):
                    return False
                if (op == ">" and not n > v) or (op == "<" and not n < v):
                    return False
        return True


def expand(paths: List[str]) -> List[str]:
    out: List[str] = []
    for p in paths:
        if p == "-":
            out.append(p)
            continue
        path = Path(p)
        if path.is_dir():
            out.extend(str(f) for f in sorted(path.rglob("*")) if f.is_file() and f.suffix.lower() in LOG_SUFFIXES)
        elif path.is_file():
            out.append(str(path))
        else:
            raise FileNotFoundError(p)
    return out


def read_records(files: List[str], stats: Counter) -> Iterator[Tuple[str, int, Dict[str, Any], str]]:
    for f in files:
        fh = sys.stdin if f == "-" else open(f, encoding="utf-8", errors="replace")
        try:
            for n, line in enumerate(fh, 1):
                line = line.strip().lstrip("\ufeff")
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    stats["skipped"] += 1
                    continue
                if not isinstance(rec, dict):
                    stats["skipped"] += 1
                    continue
                stats["read"] += 1
                yield f, n, rec, line
        finally:
            if fh is not sys.stdin:
                fh.close()


def fmt_text(rec: Dict[str, Any], source: Optional[str] = None) -> str:
    parts = [str(rec.get("ts", "-")), f"{str(rec.get('level', '-')):5}", str(rec.get("service", "-"))]
    if rec.get("event"):
        parts.append(f"[{rec['event']}]")
    parts.append(str(rec.get("msg", "")))
    extras = [f"{k}={json.dumps(v) if isinstance(v, (dict, list)) else v}" for k, v in rec.items()
              if k not in SHOWN and k not in ("err.stack",)]
    line = "  ".join(parts)
    if extras:
        line += "  (" + " ".join(extras) + ")"
    if source:
        line = f"{source}  {line}"
    return line


def sort_key(item: Tuple[str, int, Dict[str, Any], str]):
    t = parse_ts(item[2].get("ts"))
    return (t is None, t or dt.datetime.min.replace(tzinfo=dt.timezone.utc), item[0], item[1])


def run(args, out=None, err=None) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    try:
        flt = Filter(args.level, args.where, parse_when(args.since) if args.since else None,
                     parse_when(args.until) if args.until else None, args.grep)
        files = expand(args.paths)
    except (ValueError, re.error) as exc:
        print(f"logq: {exc}", file=err)
        return 2
    except FileNotFoundError as exc:
        print(f"logq: no such file or directory: {exc}", file=err)
        return 2
    if args.fail_on and args.fail_on not in LEVELS:
        print(f"logq: --fail-on must be one of {sorted(LEVELS)}", file=err)
        return 2
    stats: Counter = Counter()
    matched: List[Tuple[str, int, Dict[str, Any], str]] = []
    for item in read_records(files, stats):
        f, n, rec, raw = item
        if args.follow and str(rec.get("correlation_id", "")) != args.follow \
                and str(get_field(rec, "trace_id") or "") != args.follow:
            continue
        if flt.match(rec, raw):
            matched.append(item)

    if args.count_by:
        counts = Counter(json.dumps(v) if isinstance(v, (dict, list)) else ("<none>" if v is None else str(v))
                         for v in (get_field(r, args.count_by) for _, _, r, _ in matched))
        for value, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            print(f"{value}\t{c}", file=out)
    elif args.slowest is not None:
        timed = []
        for f, n, r, raw in matched:
            try:
                timed.append((float(r.get("duration_ms")), f, n, r, raw))
            except (TypeError, ValueError):
                pass
        timed.sort(key=lambda t: -t[0])
        for d, f, n, r, raw in timed[:args.slowest]:
            if args.json:
                print(raw, file=out)
            else:
                print(f"{d:>10.2f}ms  {r.get('ts', '-')}  {r.get('service', '-')}  "
                      f"{r.get('event') or r.get('msg', '')}  {r.get('correlation_id', '-')}", file=out)
    else:
        items = sorted(matched, key=sort_key) if (args.follow or args.sort) else matched
        multi = len(files) > 1
        for f, n, r, raw in items:
            if args.json:
                print(raw, file=out)
            else:
                print(fmt_text(r, f"{Path(f).name}:{n}" if (multi and args.follow) else None), file=out)
        if args.follow and not args.json:
            services = sorted({str(r.get("service", "-")) for _, _, r, _ in items})
            t = [parse_ts(r.get("ts")) for _, _, r, _ in items]
            t = [x for x in t if x]
            span = f", {(max(t) - min(t)).total_seconds() * 1000:.0f} ms end to end" if len(t) > 1 else ""
            print(f"-- {len(items)} records, services: {', '.join(services) or '-'}{span}", file=err)
    if stats["skipped"]:
        print(f"logq: skipped {stats['skipped']} non-JSON line(s)", file=err)
    if args.fail_on:
        bad = [r for _, _, r, _ in matched if level_of(r) >= LEVELS[args.fail_on]]
        if bad:
            print(f"logq: FAIL {len(bad)} record(s) at >= {args.fail_on}", file=err)
            return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="+")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--follow", metavar="CORRELATION_ID")
    mode.add_argument("--count-by", metavar="FIELD")
    mode.add_argument("--slowest", metavar="N", type=int)
    ap.add_argument("--level")
    ap.add_argument("--where", action="append", default=[])
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--grep")
    ap.add_argument("--fail-on", metavar="LEVEL")
    ap.add_argument("--json", action="store_true", help="print matching raw lines")
    ap.add_argument("--sort", action="store_true", help="sort by ts (always on for --follow)")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) >= 2 and argv[0] in ("count-by", "slowest", "follow"):   # subcommand spelling
        argv = [f"--{argv[0]}", argv[1]] + argv[2:]
    args = build_parser().parse_intermixed_args(argv)
    if args.level and args.level not in LEVELS:
        print(f"logq: --level must be one of {sorted(LEVELS)}", file=sys.stderr)
        return 2
    if args.slowest is not None and args.slowest < 1:
        print("logq: slowest N needs N >= 1", file=sys.stderr)
        return 2
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
