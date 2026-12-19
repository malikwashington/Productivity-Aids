#!/usr/bin/env python3
"""access_review.py - periodic access review from one normalised entitlements CSV.

Answers "who can do what, where, and has anyone signed off on it?": diff the current entitlements
against the last attested baseline, propose removals for unused grants, build a review packet per
owner, record a hash-bound attestation, and prove every break-glass use had a matching record.

    reviewed_set_sha256 = sha256(sorted "principal|principal_type|role|scope|tenant|env|granted_at" lines)

`last_used` is deliberately left out of the hash: it moves every day and is not a grant. An
attestation therefore stays valid until a grant is added, removed or changed.

Usage:
    python access_review.py diff        --entitlements e.csv [--attestations attestations.json]
    python access_review.py unused      --entitlements e.csv [--days 90] [--as-of YYYY-MM-DD]
    python access_review.py packet      --entitlements e.csv --config cfg.json [--owner NAME] [--out DIR]
    python access_review.py attest      --entitlements e.csv --by ROLE --date YYYY-MM-DD [--attestations ...]
    python access_review.py break-glass --events events.json --records records.json [--max-hours 4]
    Any command accepts --config access-review.json; explicit flags win over config values.

Inputs:
    entitlements CSV   columns exactly: principal,principal_type,role,scope,tenant,env,granted_at,last_used
                       principal_type is human | service. Dates are ISO 8601 (date or datetime, UTC).
                       aws/ azure/ gcp/ hold normalisers that produce this file from vendor CLI JSON.
    attestations.json  written by `attest`; each attestation embeds the rows it covered, so the
                       last attestation is the diff baseline.
    config             see access-review.example.json (owners, unused_days, break_glass).
    events / records   break-glass usage events and the elevation records that must cover them
                       (JSON list or JSONL).

Outputs:
    diff         added / removed / changed lines against the last attested baseline
    unused       PROPOSE-REMOVE lines for grants unused for --days (never used counts as unused)
    packet       one Markdown review packet per owner (stdout, or <out>/<owner>.md)
    attest       appends {sha256, by, date, count, rows} to attestations.json
    break-glass  one line per event: covered | UNCOVERED, plus over-long or unticketed records

Exit codes: 0 clean, 1 finding (diff found changes, unused grants, uncovered break-glass), 2 bad input.
Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import re
import sys
from pathlib import Path

VERSION = "0.1.0"
COLUMNS = ["principal", "principal_type", "role", "scope", "tenant", "env", "granted_at", "last_used"]
KEY_FIELDS = ("principal", "role", "scope", "tenant", "env")
GRANT_FIELDS = ("principal_type", "granted_at")
PRINCIPAL_TYPES = ("human", "service")


class InputError(Exception):
    """Bad input or config: exit 2."""


# ---------------------------------------------------------------- helpers

def parse_ts(value: str, field: str = "timestamp") -> dt.datetime:
    """ISO date or datetime -> aware UTC datetime. A bare date means 00:00Z."""
    v = (value or "").strip()
    if not v:
        raise InputError(f"empty {field}")
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            d = dt.datetime.strptime(v, "%Y-%m-%d")
        else:
            d = dt.datetime.fromisoformat(v)
    except ValueError:
        raise InputError(f"bad {field}: {value!r}") from None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)


def iso(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_config(path):
    if not path:
        return {}
    try:
        cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise InputError(f"config {path}: {e}") from None
    if not isinstance(cfg, dict):
        raise InputError(f"config {path}: expected an object")
    base = Path(path).resolve().parent

    def rel(v):  # relative paths in a config are relative to the config file
        return str(base / v) if isinstance(v, str) and v and not Path(v).is_absolute() else v

    for k in ("entitlements", "attestations"):
        if k in cfg:
            cfg[k] = rel(cfg[k])
    bg = cfg.get("break_glass")
    if isinstance(bg, dict):
        for k in ("events", "records"):
            if k in bg:
                bg[k] = rel(bg[k])
    return cfg


def load_entitlements(path) -> list:
    if not path:
        raise InputError("--entitlements is required")
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as e:
        raise InputError(f"entitlements {path}: {e}") from None
    reader = csv.DictReader(io.StringIO(text))
    header = reader.fieldnames or []
    missing = [c for c in COLUMNS if c not in header]
    if missing:
        raise InputError(f"entitlements {path}: missing columns {missing}")
    rows, seen = [], set()
    for n, raw in enumerate(reader, start=2):
        row = {c: (raw.get(c) or "").strip() for c in COLUMNS}
        if not row["principal"] or not row["role"]:
            raise InputError(f"{path}:{n}: principal and role are required")
        if row["principal_type"] not in PRINCIPAL_TYPES:
            raise InputError(f"{path}:{n}: principal_type must be human|service, got {row['principal_type']!r}")
        for f in ("granted_at", "last_used"):
            if row[f]:
                parse_ts(row[f], f"{path}:{n} {f}")
        k = key(row)
        if k in seen:
            raise InputError(f"{path}:{n}: duplicate grant {'|'.join(k)}")
        seen.add(k)
        rows.append(row)
    return rows


def key(row) -> tuple:
    return tuple(row.get(f, "") for f in KEY_FIELDS)


def set_sha256(rows) -> str:
    lines = sorted("|".join(r.get(f, "") for f in COLUMNS[:-1]) for r in rows)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def load_json_list(path, what):
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        raise InputError(f"{what} {path}: {e}") from None
    text = text.strip()
    if not text:
        return []
    try:
        if text.startswith("["):
            data = json.loads(text)
        else:
            data = [json.loads(line) for line in text.splitlines() if line.strip()]
    except ValueError as e:
        raise InputError(f"{what} {path}: {e}") from None
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        raise InputError(f"{what} {path}: expected a list of objects")
    return data


def load_attestations(path) -> dict:
    p = Path(path)
    if not p.exists():
        return {"version": VERSION, "attestations": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise InputError(f"attestations {path}: {e}") from None
    if not isinstance(data.get("attestations"), list):
        raise InputError(f"attestations {path}: missing 'attestations' list")
    return data


def default_attestations(entitlements: str) -> str:
    return str(Path(entitlements).resolve().parent / "attestations.json")


# ---------------------------------------------------------------- diff

def diff_rows(baseline, current) -> dict:
    b = {key(r): r for r in baseline}
    c = {key(r): r for r in current}
    added = [c[k] for k in sorted(c.keys() - b.keys())]
    removed = [b[k] for k in sorted(b.keys() - c.keys())]
    changed = []
    for k in sorted(b.keys() & c.keys()):
        delta = {f: [b[k].get(f, ""), c[k].get(f, "")] for f in GRANT_FIELDS if b[k].get(f, "") != c[k].get(f, "")}
        if delta:
            changed.append({"row": c[k], "fields": delta})
    return {"added": added, "removed": removed, "changed": changed}


def fmt_grant(r) -> str:
    return f"{r['principal']} ({r['principal_type']}) {r['role']} @ {r['scope']} [{r['tenant']}/{r['env']}]"


def cmd_diff(a, cfg) -> int:
    ent = a.entitlements or cfg.get("entitlements")
    rows = load_entitlements(ent)
    att_path = a.attestations or cfg.get("attestations") or default_attestations(ent)
    atts = load_attestations(att_path)["attestations"]
    if not atts:
        print(f"NO BASELINE  no attestation in {att_path}; every grant is unreviewed ({len(rows)})")
        return 1
    last = atts[-1]
    d = diff_rows(last.get("rows", []), rows)
    print(f"baseline  {last['sha256'][:12]}  attested {last['date']} by {last['by']}  ({last['count']} grants)")
    print(f"current   {set_sha256(rows)[:12]}  ({len(rows)} grants)")
    for r in d["added"]:
        print(f"ADDED    {fmt_grant(r)}")
    for r in d["removed"]:
        print(f"REMOVED  {fmt_grant(r)}")
    for ch in d["changed"]:
        what = ", ".join(f"{f}: {o!r} -> {n!r}" for f, (o, n) in ch["fields"].items())
        print(f"CHANGED  {fmt_grant(ch['row'])}  {what}")
    n = len(d["added"]) + len(d["removed"]) + len(d["changed"])
    if a.json:
        Path(a.json).write_text(json.dumps(d, indent=2), encoding="utf-8")
    print(f"{n} difference(s) since last attestation" if n else "clean: matches last attestation")
    return 1 if n else 0


# ---------------------------------------------------------------- unused

def unused_rows(rows, days: int, as_of: dt.datetime) -> list:
    cutoff = as_of - dt.timedelta(days=days)
    out = []
    for r in rows:
        if r["last_used"]:
            lu = parse_ts(r["last_used"])
            if lu < cutoff:
                out.append((r, f"last used {lu.date()} ({(as_of - lu).days}d ago)"))
        else:
            # never used: only flag once the grant itself is older than the window
            if r["granted_at"] and parse_ts(r["granted_at"]) >= cutoff:
                continue
            out.append((r, "never used"))
    return out


def as_of_arg(value) -> dt.datetime:
    return parse_ts(value, "--as-of") if value else dt.datetime.now(dt.timezone.utc)


def cmd_unused(a, cfg) -> int:
    rows = load_entitlements(a.entitlements or cfg.get("entitlements"))
    days = a.days if a.days is not None else int(cfg.get("unused_days", 90))
    found = unused_rows(rows, days, as_of_arg(a.as_of))
    for r, why in found:
        print(f"PROPOSE-REMOVE  {fmt_grant(r)}  {why}")
    print(f"{len(found)} grant(s) unused for {days}+ days" if found else f"clean: every grant used within {days} days")
    return 1 if found else 0


# ---------------------------------------------------------------- packet

def owner_of(row, owners) -> str:
    """First owner whose `match` fields all match the row. Values ending in * are prefixes."""
    for o in owners:
        ok = True
        for f, want in (o.get("match") or {}).items():
            have = row.get(f, "")
            want = str(want)
            if want.endswith("*"):
                ok = have.startswith(want[:-1])
            else:
                ok = have == want
            if not ok:
                break
        if ok:
            return o["owner"]
    return "unassigned"


def md_cell(v) -> str:
    return str(v).replace("|", "\\|").replace("\n", " ")


def build_packet(owner, rows, baseline_rows, days, as_of) -> str:
    unused = {key(r): why for r, why in unused_rows(rows, days, as_of)}
    base = {key(r) for r in baseline_rows} if baseline_rows is not None else None
    lines = [
        f"# Access review packet: {owner}",
        "",
        f"- Generated: {iso(as_of)}",
        f"- Grants in scope: {len(rows)}",
        f"- Set sha256: `{set_sha256(rows)}`",
        f"- Unused window: {days} days",
        "",
        "For each grant mark **Keep** or **Remove**. Service principals need a named owning team; humans",
        "with prod write access need a reason, not a habit.",
        "",
        "| # | Principal | Type | Role | Scope | Tenant | Env | Granted | Last used | Flags | Decision |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(sorted(rows, key=key), start=1):
        flags = []
        if key(r) in unused:
            flags.append("UNUSED: " + unused[key(r)])
        if base is not None and key(r) not in base:
            flags.append("NEW since last attestation")
        if r["principal_type"] == "human" and r["env"] == "prod" and re.search(r"admin|owner|write|deploy|operator", r["role"], re.I):
            flags.append("human prod write")
        cells = [i, r["principal"], r["principal_type"], r["role"], r["scope"], r["tenant"], r["env"],
                 r["granted_at"] or "-", r["last_used"] or "never", "; ".join(flags) or "-", "Keep / Remove"]
        lines.append("| " + " | ".join(md_cell(c) for c in cells) + " |")
    lines += ["", "Reviewed by: ____________________   Date: ____________", ""]
    return "\n".join(lines)


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s) or "owner"


def cmd_packet(a, cfg) -> int:
    ent = a.entitlements or cfg.get("entitlements")
    rows = load_entitlements(ent)
    owners = cfg.get("owners") or []
    days = a.days if a.days is not None else int(cfg.get("unused_days", 90))
    att_path = a.attestations or cfg.get("attestations") or default_attestations(ent)
    atts = load_attestations(att_path)["attestations"]
    baseline_rows = atts[-1].get("rows", []) if atts else None
    groups = {}
    for r in rows:
        groups.setdefault(owner_of(r, owners), []).append(r)
    wanted = [a.owner] if a.owner else sorted(groups)
    if a.owner and a.owner not in groups:
        raise InputError(f"owner {a.owner!r} owns no grants; known: {sorted(groups)}")
    as_of = as_of_arg(a.as_of)
    for o in wanted:
        text = build_packet(o, groups[o], baseline_rows, days, as_of)
        if a.out:
            out = Path(a.out)
            out.mkdir(parents=True, exist_ok=True)
            p = out / f"{safe_name(o)}.md"
            p.write_text(text, encoding="utf-8")
            print(f"wrote {p}  ({len(groups[o])} grants)")
        else:
            print(text)
    return 0


# ---------------------------------------------------------------- attest

def cmd_attest(a, cfg) -> int:
    ent = a.entitlements or cfg.get("entitlements")
    rows = load_entitlements(ent)
    if not a.by or not a.date:
        raise InputError("attest needs --by and --date")
    parse_ts(a.date, "--date")
    att_path = Path(a.attestations or cfg.get("attestations") or default_attestations(ent))
    data = load_attestations(att_path)
    sha = set_sha256(rows)
    if data["attestations"] and data["attestations"][-1]["sha256"] == sha and data["attestations"][-1]["date"] == a.date \
            and data["attestations"][-1]["by"] == a.by:
        print(f"already attested  {sha[:12]}  {a.date} by {a.by}")
        return 0
    entry = {
        "sha256": sha,
        "by": a.by,
        "date": a.date,
        "recorded_at": iso(dt.datetime.now(dt.timezone.utc)),
        "count": len(rows),
        "source": Path(ent).name,
        "prev_sha256": data["attestations"][-1]["sha256"] if data["attestations"] else None,
        "rows": sorted(({c: r[c] for c in COLUMNS[:-1]} for r in rows), key=key),
    }
    data["version"] = VERSION
    data["attestations"].append(entry)
    att_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"attested  {sha[:12]}  {len(rows)} grants  {a.date} by {a.by}  -> {att_path}")
    return 0


# ---------------------------------------------------------------- break-glass

def check_break_glass(events, records, max_hours: float) -> dict:
    findings, covered = [], []
    recs = []
    for i, r in enumerate(records):
        for f in ("principal", "start", "end"):
            if not r.get(f):
                raise InputError(f"record {i}: missing {f}")
        s, e = parse_ts(r["start"], "record start"), parse_ts(r["end"], "record end")
        if e < s:
            raise InputError(f"record {i}: end before start")
        recs.append((r, s, e))
        hours = (e - s).total_seconds() / 3600
        if hours > max_hours:
            findings.append(f"OVERLONG   record {r.get('ticket') or i}: {r['principal']} window {hours:.1f}h > {max_hours}h")
        if not r.get("ticket"):
            findings.append(f"NO-TICKET  record {i}: {r['principal']} {r['start']}..{r['end']}")
        if not r.get("approver"):
            findings.append(f"NO-APPROVER record {r.get('ticket') or i}: {r['principal']}")
        elif r.get("approver") == r["principal"]:
            findings.append(f"SELF-APPROVED record {r.get('ticket') or i}: {r['principal']}")
    for i, ev in enumerate(events):
        if not ev.get("principal") or not ev.get("at"):
            raise InputError(f"event {i}: needs principal and at")
        t = parse_ts(ev["at"], "event at")
        match = next((r for r, s, e in recs if r["principal"] == ev["principal"] and s <= t <= e), None)
        label = f"{ev['principal']} at {iso(t)}" + (f" {ev['action']}" if ev.get("action") else "")
        if match:
            covered.append(f"covered    {label}  by {match.get('ticket') or '(no ticket)'}")
        else:
            findings.append(f"UNCOVERED  {label}  no break-glass record covers this use")
    return {"covered": covered, "findings": findings}


def cmd_break_glass(a, cfg) -> int:
    bg = cfg.get("break_glass") or {}
    events_p = a.events or bg.get("events")
    records_p = a.records or bg.get("records")
    if not events_p or not records_p:
        raise InputError("break-glass needs --events and --records")
    max_hours = a.max_hours if a.max_hours is not None else float(bg.get("max_window_hours", 4))
    res = check_break_glass(load_json_list(events_p, "events"), load_json_list(records_p, "records"), max_hours)
    for line in res["covered"] + res["findings"]:
        print(line)
    print(f"{len(res['findings'])} finding(s)" if res["findings"] else "clean: every break-glass use is covered")
    return 1 if res["findings"] else 0


# ---------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Access review over a normalised entitlements CSV.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, ent=True):
        sp.add_argument("--config")
        if ent:
            sp.add_argument("--entitlements")
            sp.add_argument("--attestations")
        return sp

    d = common(sub.add_parser("diff", help="compare with the last attested baseline"))
    d.add_argument("--json", help="also write the diff as JSON here")
    u = common(sub.add_parser("unused", help="propose removals for unused grants"))
    u.add_argument("--days", type=int)
    u.add_argument("--as-of")
    k = common(sub.add_parser("packet", help="Markdown review packet per owner"))
    k.add_argument("--owner")
    k.add_argument("--out")
    k.add_argument("--days", type=int)
    k.add_argument("--as-of")
    t = common(sub.add_parser("attest", help="record a hash-bound attestation"))
    t.add_argument("--by")
    t.add_argument("--date")
    b = common(sub.add_parser("break-glass", help="every break-glass use needs a record"), ent=False)
    b.add_argument("--events")
    b.add_argument("--records")
    b.add_argument("--max-hours", type=float)
    return p


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    try:
        cfg = load_config(a.config)
        return {"diff": cmd_diff, "unused": cmd_unused, "packet": cmd_packet,
                "attest": cmd_attest, "break-glass": cmd_break_glass}[a.cmd](a, cfg)
    except InputError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
