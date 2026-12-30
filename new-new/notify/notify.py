#!/usr/bin/env python3
"""notify.py - render a notification from a template and draft it; transmit only with --send.

Answers "can I tell the right people that something happened, without an agent or a script ever
sending something nobody reviewed?". Every message is rendered strictly from a template file (an
unknown placeholder is an error, not a blank), checked against a recipient / domain / webhook-host
allowlist, and DRAFTED by default: an .eml or .md in the outbox, or a printed payload. Only --send
transmits, and only within a rate limit kept in a JSON state file.

Channels (config "channels", one entry per named channel):
    smtp     smtplib with STARTTLS (or implicit TLS). Credentials come from env var NAMES.
             Draft mode writes an .eml (X-Unsent: 1) to the outbox instead of connecting.
    webhook  generic JSON POST, optional HMAC-SHA256 signature header over the body (secret from an
             env var name). The URL itself may come from an env var (chat webhook URLs are secrets).
    outbox   always a file: .eml drafts (email package) or .md notes. Never transmits.
    stdout   prints the rendered message.

Usage:
    python notify.py render --config notify.json --template run-complete.md --vars vars.json
    python notify.py send   --config notify.json --channel email --template run-complete.md \
                            --vars vars.json [--to someone@example.com] [--send]
    python notify.py send   --config notify.json --channel teams --payload-file card.json [--send]
    python notify.py check  --config notify.json

Inputs:
    --config         notify JSON (copy notify.example.json); relative paths resolve beside it
    --template       file in templates_dir. Optional header lines ("Subject: ...") then a blank
                     line, then the body. Placeholders are a name in double braces; every one must be supplied.
    --vars / --var   a JSON object file, and/or repeatable k=v pairs (k=v wins)
    --to             recipients (repeatable); default is the channel's "to"
    --payload-file   webhook only: send this JSON as-is instead of the rendered message
    --send           actually transmit (smtp / webhook). Without it nothing leaves the machine.

Outputs:
    draft paths / previews on stdout; rate-limit state in rate_limit.state_file; logs on stderr.

Exit codes: 0 drafted or sent, 1 blocked (allowlist, rate limit) or transmit failed,
            2 bad input or config (unknown variable, missing template, missing env var).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

VERSION = "0.1.0"
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*\}\}")
HEADER_LINE = re.compile(r"^([A-Za-z][A-Za-z-]*):\s?(.*)$")
EMAIL = re.compile(r"^[^@\s<>]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,}|localhost)$")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
CHANNEL_TYPES = {"smtp", "webhook", "outbox", "stdout"}

# Seams for tests: replace with fakes. Nothing else in the module opens a socket.
SMTP_FACTORY = smtplib.SMTP
SMTP_SSL_FACTORY = smtplib.SMTP_SSL
CLOCK = time.time


class ConfigError(Exception):
    """Bad input or config -> exit 2."""


class Blocked(Exception):
    """Allowlist / rate limit / transmit failure -> exit 1."""


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


# ---------------------------------------------------------------- config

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
    validate_config(cfg)
    return cfg


def resolve(cfg: dict, rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else Path(cfg.get("_base", ".")) / p


def validate_config(cfg: dict) -> None:
    chans = cfg.get("channels")
    if not isinstance(chans, dict) or not chans:
        raise ConfigError("config.channels must be a non-empty object")
    for name, ch in chans.items():
        if not isinstance(ch, dict):
            raise ConfigError(f"channel {name}: must be an object")
        t = ch.get("type")
        if t not in CHANNEL_TYPES:
            raise ConfigError(f"channel {name}: type must be one of {sorted(CHANNEL_TYPES)}")
        for key, val in ch.items():
            if key.lower() in ("password", "secret", "token", "api_key") and val:
                raise ConfigError(f"channel {name}: '{key}' holds a value; use '{key}_env' (an env var NAME)")
        if t == "smtp":
            if not ch.get("host"):
                raise ConfigError(f"channel {name}: smtp needs host")
            tls = ch.get("tls", "starttls")
            if tls not in ("starttls", "ssl", "none"):
                raise ConfigError(f"channel {name}: tls must be starttls|ssl|none")
            if tls == "none" and (ch.get("username_env") or not ch.get("allow_plaintext")):
                raise ConfigError(f"channel {name}: tls none needs allow_plaintext true and no login")
        if t == "webhook" and not (ch.get("url") or ch.get("url_env")):
            raise ConfigError(f"channel {name}: webhook needs url or url_env")
        if t == "outbox" and ch.get("format", "eml") not in ("eml", "md"):
            raise ConfigError(f"channel {name}: outbox format must be eml|md")
    rl = cfg.get("rate_limit", {})
    if rl and (int(rl.get("max_per_window", 0)) < 0 or int(rl.get("window_seconds", 0)) <= 0):
        raise ConfigError("rate_limit needs max_per_window >= 0 and window_seconds > 0")


# ---------------------------------------------------------------- rendering

def render_text(text: str, values: dict, where: str = "template") -> str:
    missing = sorted({m.group(1) for m in PLACEHOLDER.finditer(text) if m.group(1) not in values})
    if missing:
        raise ConfigError(f"{where}: unknown variable(s): {', '.join(missing)}")
    return PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), text)


def parse_template(text: str) -> tuple:
    """Split optional 'Header: value' lines (up to the first blank line) from the body."""
    lines = text.replace("\r\n", "\n").split("\n")
    headers = {}
    i = 0
    while i < len(lines) and HEADER_LINE.match(lines[i]):
        k, v = HEADER_LINE.match(lines[i]).groups()
        headers[k.lower()] = v
        i += 1
    if headers and i < len(lines) and lines[i].strip() == "":
        return headers, "\n".join(lines[i + 1:])
    if headers and i == len(lines):
        return headers, ""
    return {}, text  # no header block


def render_template(cfg: dict, template: str, values: dict) -> dict:
    tdir = resolve(cfg, cfg.get("templates_dir", "templates"))
    path = Path(template)
    if not path.is_absolute():
        path = tdir / template
    try:
        path.resolve().relative_to(tdir.resolve())
    except ValueError:
        if not Path(template).is_absolute():
            raise ConfigError(f"template escapes templates_dir: {template}")
    if not path.is_file():
        raise ConfigError(f"template not found: {path}")
    headers, body = parse_template(path.read_text(encoding="utf-8"))
    used = {m.group(1) for m in PLACEHOLDER.finditer(path.read_text(encoding="utf-8"))}
    unused = sorted(set(values) - used)
    if unused:
        log(f"note: variables not used by {path.name}: {', '.join(unused)}")
    out = {k: render_text(v, values, f"{path.name} header {k}") for k, v in headers.items()}
    out["body"] = render_text(body, values, path.name)
    out["subject"] = out.get("subject", "")
    out["template"] = path.name
    out["format"] = "md" if path.suffix.lower() == ".md" else "text"
    return out


def load_vars(vars_file, pairs) -> dict:
    values = {}
    if vars_file:
        p = Path(vars_file)
        if not p.is_file():
            raise ConfigError(f"vars file not found: {vars_file}")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"vars file is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError("vars file must be a JSON object")
        values.update(data)
    for pair in pairs or []:
        if "=" not in pair:
            raise ConfigError(f"--var expects k=v, got {pair!r}")
        k, v = pair.split("=", 1)
        values[k.strip()] = v
    return values


# ---------------------------------------------------------------- policy

def check_recipients(cfg: dict, recipients: list) -> None:
    if not recipients:
        raise ConfigError("no recipients: pass --to or set the channel's 'to'")
    allow = cfg.get("allowlist", {})
    exact = {r.lower() for r in allow.get("recipients", [])}
    domains = {d.lower().lstrip("@") for d in allow.get("domains", [])}
    bad = []
    for r in recipients:
        m = EMAIL.match(r)
        if not m:
            raise ConfigError(f"not an email address: {r!r}")
        if r.lower() not in exact and m.group(1).lower() not in domains:
            bad.append(r)
    if bad:
        raise Blocked(f"recipient(s) not on the allowlist: {', '.join(bad)}")


def check_webhook_url(cfg: dict, url: str, ch: dict) -> None:
    u = urllib.parse.urlparse(url)
    host = (u.hostname or "").lower()
    if u.scheme not in ("https", "http"):
        raise ConfigError(f"webhook url scheme must be https: {u.scheme or '<none>'}")
    if u.scheme == "http" and host not in LOOPBACK and not ch.get("allow_http"):
        raise ConfigError("webhook url must be https (http only for loopback or allow_http)")
    hosts = {h.lower() for h in cfg.get("allowlist", {}).get("webhook_hosts", [])}
    if host not in hosts:
        raise Blocked(f"webhook host not on the allowlist: {host}")


class RateLimiter:
    """Sliding window per channel, persisted in a JSON state file. Only real sends count."""

    def __init__(self, cfg: dict):
        rl = cfg.get("rate_limit") or {}
        self.max = int(rl.get("max_per_window", 20))
        self.window = int(rl.get("window_seconds", 3600))
        self.path = resolve(cfg, rl.get("state_file", "notify-state.json"))

    def _load(self) -> dict:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            raise ConfigError(f"rate-limit state file is corrupt: {self.path}")

    def check(self, channel: str) -> list:
        now = CLOCK()
        stamps = [t for t in self._load().get(channel, []) if now - t < self.window]
        if len(stamps) >= self.max:
            raise Blocked(f"rate limit: {len(stamps)}/{self.max} sends on '{channel}' in the last "
                          f"{self.window}s")
        return stamps

    def record(self, channel: str) -> None:
        data = self._load()
        now = CLOCK()
        data[channel] = [t for t in data.get(channel, []) if now - t < self.window] + [now]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)


# ---------------------------------------------------------------- builders

def build_email(cfg: dict, ch: dict, msg: dict, recipients: list, draft: bool) -> EmailMessage:
    sender = ch.get("from") or cfg.get("from")
    if not sender or not EMAIL.match(sender):
        raise ConfigError("smtp/eml needs a valid 'from' (channel or top level)")
    em = EmailMessage()
    em["From"] = sender
    em["To"] = ", ".join(recipients)
    em["Subject"] = msg["subject"] or "(no subject)"
    em["Date"] = formatdate(CLOCK(), localtime=False)
    em["Message-ID"] = make_msgid(domain=sender.split("@", 1)[1])
    if draft:
        em["X-Unsent"] = "1"
    em.set_content(msg["body"])
    return em


def webhook_payload(msg: dict, recipients: list) -> dict:
    return {"subject": msg["subject"], "text": msg["body"], "template": msg.get("template"),
            "to": recipients, "sent_at": dt.datetime.fromtimestamp(CLOCK(), dt.timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%SZ")}


def sign(secret: bytes, body: bytes, timestamp=None) -> str:
    signed = (str(timestamp).encode() + b"." + body) if timestamp is not None else body
    return "sha256=" + hmac.new(secret, signed, hashlib.sha256).hexdigest()


def outbox_path(cfg: dict, ch: dict, msg: dict, ext: str) -> Path:
    out = resolve(cfg, ch.get("dir") or cfg.get("outbox_dir", "outbox"))
    out.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.fromtimestamp(CLOCK(), dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    slug = re.sub(r"[^a-z0-9]+", "-", (msg["subject"] or msg.get("template") or "message").lower())
    digest = hashlib.sha256((msg["subject"] + msg["body"]).encode()).hexdigest()[:8]
    return out / f"{stamp}-{slug.strip('-')[:40] or 'message'}-{digest}.{ext}"


def write_eml(cfg: dict, ch: dict, msg: dict, recipients: list) -> Path:
    em = build_email(cfg, ch, msg, recipients, draft=True)
    path = outbox_path(cfg, ch, msg, "eml")
    path.write_bytes(bytes(em))
    return path


def write_md(cfg: dict, ch: dict, msg: dict, recipients: list) -> Path:
    path = outbox_path(cfg, ch, msg, "md")
    lines = [f"# {msg['subject'] or '(no subject)'}", ""]
    if recipients:
        lines += [f"- **To:** {', '.join(recipients)}"]
    lines += [f"- **Template:** {msg.get('template')}", "- **Status:** DRAFT (not sent)", "", msg["body"]]
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path


def env_value(name: str, what: str) -> str:
    if not name:
        raise ConfigError(f"{what}: no env var name configured")
    val = os.environ.get(name)
    if not val:
        raise ConfigError(f"{what}: env var {name} is not set")
    return val


# ---------------------------------------------------------------- channels

def deliver_smtp(cfg: dict, name: str, ch: dict, msg: dict, recipients: list, send: bool) -> str:
    check_recipients(cfg, recipients)
    if not send:
        path = write_eml(cfg, ch, msg, recipients)
        return f"DRAFT  {name}  {path}  (pass --send to transmit via {ch['host']})"
    limiter = RateLimiter(cfg)
    limiter.check(name)
    user = env_value(ch["username_env"], f"channel {name} username") if ch.get("username_env") else None
    pwd = env_value(ch.get("password_env"), f"channel {name} password") if user else None
    em = build_email(cfg, ch, msg, recipients, draft=False)
    tls = ch.get("tls", "starttls")
    port = int(ch.get("port", 465 if tls == "ssl" else 587))
    timeout = float(ch.get("timeout", 30))
    ctx = ssl.create_default_context()
    try:
        if tls == "ssl":
            server = SMTP_SSL_FACTORY(ch["host"], port, timeout=timeout, context=ctx)
        else:
            server = SMTP_FACTORY(ch["host"], port, timeout=timeout)
        try:
            server.ehlo()
            if tls == "starttls":
                server.starttls(context=ctx)
                server.ehlo()
            if user:
                server.login(user, pwd)
            refused = server.send_message(em, to_addrs=recipients) or {}
        finally:
            try:
                server.quit()
            except Exception:  # noqa: BLE001 - closing a broken session must not mask the result
                pass
    except (smtplib.SMTPException, OSError) as exc:
        raise Blocked(f"smtp send failed: {type(exc).__name__}: {exc}")
    limiter.record(name)
    if refused:
        raise Blocked(f"smtp refused recipient(s): {', '.join(refused)}")
    return f"SENT   {name}  {len(recipients)} recipient(s)  {em['Message-ID']}"


def deliver_webhook(cfg: dict, name: str, ch: dict, payload: dict, send: bool) -> str:
    url = ch.get("url") or ""
    shown = url
    if ch.get("url_env"):
        url = os.environ.get(ch["url_env"], "")
        shown = f"<url from env {ch['url_env']}>"
        if not url and send:
            raise ConfigError(f"channel {name}: env var {ch['url_env']} is not set")
    if url:
        check_webhook_url(cfg, url, ch)
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": f"notify/{VERSION}"}
    headers.update(ch.get("headers", {}))
    if not send:
        preview = {"channel": name, "url": shown, "headers": headers, "payload": payload}
        if ch.get("secret_env"):
            preview["signature"] = f"{ch.get('signature_header', 'X-Signature-256')}: computed at send"
        return "DRAFT  " + json.dumps(preview, indent=2) + "\n(pass --send to POST)"
    limiter = RateLimiter(cfg)
    limiter.check(name)
    if ch.get("secret_env"):
        secret = env_value(ch["secret_env"], f"channel {name} secret").encode("utf-8")
        ts = int(CLOCK()) if ch.get("timestamp_header") else None
        if ts is not None:
            headers[ch["timestamp_header"]] = str(ts)
        headers[ch.get("signature_header", "X-Signature-256")] = sign(secret, body, ts)
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    handlers = [urllib.request.ProxyHandler({})] if host in LOOPBACK else []
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=float(ch.get("timeout", 10))) as resp:
            status = resp.status
    except urllib.error.HTTPError as exc:
        exc.close()
        limiter.record(name)
        raise Blocked(f"webhook returned HTTP {exc.code}")
    except (urllib.error.URLError, OSError) as exc:
        raise Blocked(f"webhook send failed: {exc}")
    limiter.record(name)
    if not 200 <= status < 300:
        raise Blocked(f"webhook returned HTTP {status}")
    return f"SENT   {name}  HTTP {status}  {shown}"


def deliver(cfg: dict, name: str, msg, recipients: list, send: bool, payload=None) -> str:
    ch = cfg["channels"].get(name)
    if ch is None:
        raise ConfigError(f"unknown channel: {name} (have {', '.join(sorted(cfg['channels']))})")
    t = ch["type"]
    if payload is not None and t != "webhook":
        raise ConfigError("--payload-file is only for webhook channels")
    if t == "smtp":
        return deliver_smtp(cfg, name, ch, msg, recipients, send)
    if t == "webhook":
        return deliver_webhook(cfg, name, ch, payload if payload is not None
                               else webhook_payload(msg, recipients), send)
    if t == "outbox":
        if ch.get("format", "eml") == "eml":
            check_recipients(cfg, recipients)
            path = write_eml(cfg, ch, msg, recipients)
        else:
            if recipients:
                check_recipients(cfg, recipients)
            path = write_md(cfg, ch, msg, recipients)
        return f"DRAFT  {name}  {path}" + ("  (outbox never transmits)" if send else "")
    # stdout
    head = f"Subject: {msg['subject']}\n" if msg["subject"] else ""
    to = f"To: {', '.join(recipients)}\n" if recipients else ""
    return f"{to}{head}\n{msg['body']}".rstrip()


# ---------------------------------------------------------------- CLI

def cmd_render(args) -> int:
    cfg = load_config(args.config)
    msg = render_template(cfg, args.template, load_vars(args.vars, args.var))
    if msg["subject"]:
        print(f"Subject: {msg['subject']}\n")
    print(msg["body"].rstrip())
    return 0


def cmd_send(args) -> int:
    cfg = load_config(args.config)
    ch = cfg["channels"].get(args.channel)
    if ch is None:
        raise ConfigError(f"unknown channel: {args.channel}")
    payload = None
    msg = None
    if args.payload_file:
        p = Path(args.payload_file)
        if not p.is_file():
            raise ConfigError(f"payload file not found: {args.payload_file}")
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"payload file is not valid JSON: {exc}") from exc
    else:
        if not args.template:
            raise ConfigError("send needs --template (or --payload-file for a webhook)")
        msg = render_template(cfg, args.template, load_vars(args.vars, args.var))
    recipients = args.to or list(ch.get("to", []))
    print(deliver(cfg, args.channel, msg, recipients, args.send, payload))
    return 0


def cmd_check(args) -> int:
    cfg = load_config(args.config)
    tdir = resolve(cfg, cfg.get("templates_dir", "templates"))
    problems = []
    if not tdir.is_dir():
        problems.append(f"templates_dir missing: {tdir}")
    allow = cfg.get("allowlist", {})
    for name, ch in sorted(cfg["channels"].items()):
        if ch["type"] in ("smtp", "outbox") and ch.get("to"):
            try:
                check_recipients(cfg, ch["to"])
            except Blocked as exc:
                problems.append(f"channel {name}: {exc}")
        if ch["type"] == "webhook" and ch.get("url"):
            try:
                check_webhook_url(cfg, ch["url"], ch)
            except Blocked as exc:
                problems.append(f"channel {name}: {exc}")
        envs = [ch.get(k) for k in ("username_env", "password_env", "secret_env", "url_env") if ch.get(k)]
        unset = [e for e in envs if not os.environ.get(e)]
        state = "set" if not unset else f"unset: {', '.join(unset)}"
        print(f"channel {name:16} {ch['type']:8} env {state if envs else '-'}")
    if not (allow.get("recipients") or allow.get("domains")):
        print("note: recipient allowlist is empty - every email recipient is blocked (fail closed)")
    for p in problems:
        print(f"PROBLEM  {p}")
    return 2 if problems else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="notify.py", description="Draft-by-default notifications.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="render a template and print it")
    r.add_argument("--config", required=True)
    r.add_argument("--template", required=True)
    r.add_argument("--vars")
    r.add_argument("--var", action="append", default=[])
    r.set_defaults(func=cmd_render)
    s = sub.add_parser("send", help="draft (default) or --send a notification")
    s.add_argument("--config", required=True)
    s.add_argument("--channel", required=True)
    s.add_argument("--template")
    s.add_argument("--vars")
    s.add_argument("--var", action="append", default=[])
    s.add_argument("--to", action="append", default=[])
    s.add_argument("--payload-file")
    s.add_argument("--send", action="store_true", help="actually transmit")
    s.set_defaults(func=cmd_send)
    c = sub.add_parser("check", help="validate config, allowlist and env var presence")
    c.add_argument("--config", required=True)
    c.set_defaults(func=cmd_check)
    return ap


def main(argv=None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        return args.func(args)
    except ConfigError as exc:
        log(f"error: {exc}")
        return 2
    except Blocked as exc:
        log(f"blocked: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
