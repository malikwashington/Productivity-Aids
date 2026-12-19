#!/usr/bin/env python3
"""rotation_check.py - flag credentials and certificates that are overdue, or about to be, for rotation.

Answers "which credentials are past their rotation date, which are next, and which have nobody
who would notice?". It reads a metadata-only inventory (no secret values, ever), computes the next
due date for each credential, and flags the ones that are overdue, due within N days, have no owner,
or have no runbook. It can also read certificate expiry straight from a live TLS endpoint or from a
PEM file, so certificates sit in the same report as keys and passwords.

Usage:
    python rotation_check.py --inventory inventory.json [--due-within 14] [--json]
    python rotation_check.py --tls host.example.com:443 [--tls ...] [--cert-warn-days 30]
    python rotation_check.py --cert-file server.pem [--cert-file ...]
    python rotation_check.py --inventory inventory.json --tls host.example.com:443 --today 2026-12-18

Inputs:
    --inventory       JSON (see credential-rotation.example.json): {"due_within_days": 14,
                      "credentials": [{id, kind, owner, created, rotate_every_days, last_rotated,
                      runbook}]}. Dates are YYYY-MM-DD. Metadata only: an entry carrying a field
                      such as "value", "secret" or "password" is refused (exit 2).
    --due-within      days ahead that count as "due soon" (default: inventory value, else 14)
    --tls             host:port to read the served leaf certificate from. Repeatable. Expiry only:
                      the chain is NOT trust-evaluated here (that is env-doctor's job), so a
                      self-signed or internal-CA endpoint still reports its expiry.
    --cert-file       PEM certificate file (first certificate in the file). Repeatable.
    --cert-warn-days  days before certificate expiry that count as "due soon" (default 30)
    --tls-timeout     seconds per TLS connection (default 10)
    --today           YYYY-MM-DD, override today's date (reproducible reports and tests)
    --json            machine-readable output

Outputs:
    one line per credential / certificate:  OVERDUE | DUE SOON | ok, plus no-owner / no-runbook
    flags; --json prints {"today", "items": [...], "summary": {...}}.

Exit codes: 0 nothing overdue, 1 at least one credential overdue or certificate expired,
            2 bad input (unreadable inventory, bad date, secret-looking field, unreachable endpoint).
Standard library only. Network only when --tls is given.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import socket
import ssl
import sys
from pathlib import Path

DEFAULT_DUE_WITHIN = 14
DEFAULT_CERT_WARN = 30
# Field names that would mean the inventory holds secret material instead of metadata about it.
FORBIDDEN_FIELDS = {"value", "secret", "secret_value", "password", "passwd", "token", "key",
                    "private_key", "key_material", "access_key_secret", "client_secret", "pem"}
REQUIRED_FIELDS = ("id", "kind")


class InputError(Exception):
    """Bad input: the run fails closed with exit 2."""


# ----------------------------------------------------------------------------- dates

def parse_date(value, field: str, cred_id: str):
    if value in (None, ""):
        return None
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        raise InputError(f"{cred_id}: {field} '{value}' is not a YYYY-MM-DD date")


# ----------------------------------------------------------------------------- inventory

def load_inventory(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InputError(f"cannot read inventory {path}: {exc}")
    if isinstance(data, list):
        data = {"credentials": data}
    if not isinstance(data, dict) or not isinstance(data.get("credentials"), list):
        raise InputError(f"{path}: expected an object with a 'credentials' list")
    return data


def check_credential(cred: dict, today: dt.date, due_within: int) -> dict:
    if not isinstance(cred, dict):
        raise InputError(f"credential entry is not an object: {type(cred).__name__}")
    cid = str(cred.get("id") or "<no id>")
    for f in REQUIRED_FIELDS:
        if not cred.get(f):
            raise InputError(f"{cid}: missing required field '{f}'")
    leaked = sorted(k for k in cred if k.lower() in FORBIDDEN_FIELDS)
    if leaked:
        # Name the field, never echo what is in it.
        raise InputError(f"{cid}: field(s) {', '.join(leaked)} look like secret material; "
                         "the inventory must hold metadata only")

    created = parse_date(cred.get("created"), "created", cid)
    last = parse_date(cred.get("last_rotated"), "last_rotated", cid) or created
    every = cred.get("rotate_every_days")
    flags = []
    if not str(cred.get("owner") or "").strip():
        flags.append("no-owner")
    if not str(cred.get("runbook") or "").strip():
        flags.append("no-runbook")

    item = {"type": "credential", "id": cid, "kind": cred.get("kind"), "owner": cred.get("owner"),
            "runbook": cred.get("runbook"), "last_rotated": last.isoformat() if last else None,
            "next_due": None, "days_left": None, "status": "ok", "flags": flags}

    if every in (None, ""):
        item["status"] = "no-policy"
        flags.append("no-rotate-every-days")
        return item
    try:
        every = int(every)
        if every <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise InputError(f"{cid}: rotate_every_days must be a positive integer, got {every!r}")
    if last is None:
        # Never rotated and no creation date: treat as overdue - nobody can prove its age.
        item["status"] = "overdue"
        flags.append("no-dates")
        return item

    due = last + dt.timedelta(days=every)
    days_left = (due - today).days
    item.update(next_due=due.isoformat(), days_left=days_left)
    if days_left < 0:
        item["status"] = "overdue"
    elif days_left <= due_within:
        item["status"] = "due-soon"
    return item


# ----------------------------------------------------------------------------- certificates
# A tiny DER reader: just enough ASN.1 to reach tbsCertificate.validity. Public stdlib only
# (ssl.PEM_cert_to_DER_cert), so there is no reliance on private ssl helpers or a crypto package.

def _tlv(buf: bytes, pos: int):
    """Return (tag, content_start, content_end) for the DER element at pos."""
    if pos + 2 > len(buf):
        raise ValueError("truncated DER")
    tag = buf[pos]
    length = buf[pos + 1]
    pos += 2
    if length & 0x80:
        n = length & 0x7F
        if n == 0 or n > 4 or pos + n > len(buf):
            raise ValueError("unsupported DER length")
        length = int.from_bytes(buf[pos:pos + n], "big")
        pos += n
    end = pos + length
    if end > len(buf):
        raise ValueError("truncated DER")
    return tag, pos, end


def _parse_time(tag: int, raw: bytes) -> dt.datetime:
    text = raw.decode("ascii")
    if tag == 0x17:     # UTCTime YYMMDDHHMMSSZ
        stamp = dt.datetime.strptime(text, "%y%m%d%H%M%SZ")
    elif tag == 0x18:   # GeneralizedTime YYYYMMDDHHMMSSZ
        stamp = dt.datetime.strptime(text, "%Y%m%d%H%M%SZ")
    else:
        raise ValueError(f"unexpected time tag 0x{tag:02x}")
    return stamp.replace(tzinfo=dt.timezone.utc)


def cert_validity(der: bytes):
    """Return (not_before, not_after) as aware UTC datetimes from a DER X.509 certificate."""
    _, cs, _ = _tlv(der, 0)              # Certificate SEQUENCE
    tag, ts, te = _tlv(der, cs)          # tbsCertificate SEQUENCE
    if tag != 0x30:
        raise ValueError("not an X.509 certificate")
    pos = ts
    tag, _, end = _tlv(der, pos)
    if tag == 0xA0:                      # [0] explicit version
        pos = end
    for _ in range(3):                   # serialNumber, signature AlgorithmIdentifier, issuer
        _, _, pos = _tlv(der, pos)
    tag, vs, _ = _tlv(der, pos)          # validity SEQUENCE
    if tag != 0x30:
        raise ValueError("validity not found")
    t1, s1, e1 = _tlv(der, vs)
    t2, s2, e2 = _tlv(der, e1)
    return _parse_time(t1, der[s1:e1]), _parse_time(t2, der[s2:e2])


def read_pem_der(path: Path) -> bytes:
    try:
        text = path.read_text(encoding="ascii", errors="strict")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"cannot read certificate {path}: {exc}")
    begin, end = "-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"
    start = text.find(begin)
    stop = text.find(end, start)
    if start < 0 or stop < 0:
        raise InputError(f"{path}: no PEM certificate block found")
    return ssl.PEM_cert_to_DER_cert(text[start:stop + len(end)] + "\n")


def fetch_peer_der(host: str, port: int, timeout: float) -> bytes:
    """Return the served leaf certificate (DER). Expiry only, so verification is off on purpose."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as tls:
            der = tls.getpeercert(binary_form=True)
    if not der:
        raise OSError("server presented no certificate")
    return der


def parse_hostport(value: str):
    host, sep, port = value.rpartition(":")
    if not sep or not host or not port.isdigit():
        raise InputError(f"--tls expects host:port, got '{value}'")
    return host.strip("[]"), int(port)


def check_cert(source: str, der: bytes, now: dt.datetime, warn_days: int) -> dict:
    try:
        not_before, not_after = cert_validity(der)
    except ValueError as exc:
        raise InputError(f"{source}: cannot parse certificate: {exc}")
    days_left = (not_after - now).days   # floors, so an expired cert is always negative
    status = "ok"
    if not_after < now:
        status = "overdue"
    elif days_left <= warn_days:
        status = "due-soon"
    flags = ["not-yet-valid"] if not_before > now else []
    return {"type": "certificate", "id": source, "kind": "tls-certificate",
            "not_before": not_before.isoformat(), "next_due": not_after.isoformat(),
            "days_left": days_left, "status": status, "flags": flags}


# ----------------------------------------------------------------------------- report

LABEL = {"overdue": "OVERDUE", "due-soon": "DUE SOON", "no-policy": "NO POLICY", "ok": "ok"}


def summarize(items):
    summary = {k: 0 for k in ("overdue", "due-soon", "no-policy", "ok")}
    for it in items:
        summary[it["status"]] = summary.get(it["status"], 0) + 1
    summary["no-owner"] = sum("no-owner" in it["flags"] for it in items)
    summary["no-runbook"] = sum("no-runbook" in it["flags"] for it in items)
    return summary


def render_text(items, summary) -> str:
    lines = []
    order = {"overdue": 0, "due-soon": 1, "no-policy": 2, "ok": 3}
    for it in sorted(items, key=lambda i: (order.get(i["status"], 9), i["days_left"] if i["days_left"] is not None else 0)):
        due = it["next_due"] or "-"
        left = "" if it["days_left"] is None else f" ({it['days_left']:+d}d)"
        flags = f"  [{', '.join(it['flags'])}]" if it["flags"] else ""
        owner = f"  owner={it['owner']}" if it.get("owner") else ""
        lines.append(f"{LABEL.get(it['status'], it['status']):<9} {it['type']:<11} {it['id']}  due {due}{left}{owner}{flags}")
    lines.append(f"summary: {summary['overdue']} overdue, {summary['due-soon']} due soon, "
                 f"{summary['no-policy']} without policy, {summary['ok']} ok; "
                 f"{summary['no-owner']} without owner, {summary['no-runbook']} without runbook")
    return "\n".join(lines)


def run(args, fetch=fetch_peer_der) -> int:
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    now = dt.datetime(today.year, today.month, today.day, tzinfo=dt.timezone.utc) if args.today \
        else dt.datetime.now(dt.timezone.utc)
    items = []
    if args.inventory:
        inv = load_inventory(Path(args.inventory))
        due_within = args.due_within if args.due_within is not None else int(inv.get("due_within_days", DEFAULT_DUE_WITHIN))
        seen = set()
        for cred in inv["credentials"]:
            item = check_credential(cred, today, due_within)
            if item["id"] in seen:
                raise InputError(f"duplicate credential id '{item['id']}'")
            seen.add(item["id"])
            items.append(item)
    for path in args.cert_file or []:
        items.append(check_cert(path, read_pem_der(Path(path)), now, args.cert_warn_days))
    for target in args.tls or []:
        host, port = parse_hostport(target)
        try:
            der = fetch(host, port, args.tls_timeout)
        except (OSError, ssl.SSLError) as exc:
            raise InputError(f"{target}: TLS connection failed: {exc}")
        items.append(check_cert(target, der, now, args.cert_warn_days))
    if not items:
        raise InputError("nothing to check: give --inventory, --cert-file or --tls")

    summary = summarize(items)
    if args.json:
        print(json.dumps({"today": today.isoformat(), "items": items, "summary": summary}, indent=2))
    else:
        print(render_text(items, summary))
    return 1 if summary["overdue"] else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Flag credentials and certificates due for rotation.")
    p.add_argument("--inventory")
    p.add_argument("--due-within", type=int)
    p.add_argument("--tls", action="append")
    p.add_argument("--cert-file", action="append")
    p.add_argument("--cert-warn-days", type=int, default=DEFAULT_CERT_WARN)
    p.add_argument("--tls-timeout", type=float, default=10.0)
    p.add_argument("--today")
    p.add_argument("--json", action="store_true")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.today:
            dt.date.fromisoformat(args.today)
        return run(args)
    except InputError as exc:
        print(f"rotation_check: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"rotation_check: bad --today: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
