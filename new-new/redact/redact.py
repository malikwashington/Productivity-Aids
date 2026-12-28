#!/usr/bin/env python3
"""redact.py - the one PII engine: detect, redact, tokenize and rehydrate, for data and for prompts.

Answers "does this file / prompt / extract contain personal data, and if it must leave, has every
instance been replaced in a way we can prove?". One detector set serves both jobs that usually get
two half-tools: a data pipeline masking columns on a prod -> lower copy, and an LLM call that must
not carry a customer's email address to a model. Both write the same redaction manifest, which
segregation-check uses to prove a flow went through redaction.

Detectors (stdlib regex + validators; each finding has a typed label):
    EMAIL            address shape
    PHONE            international (+CC ...) and national shapes; 8-15 digits
    CARD             13-19 digits, network prefix 2-6, Luhn-valid
    IBAN             country + check digits + BBAN, ISO 7064 mod-97 valid
    IPV4 / IPV6      validated with the ipaddress module
    NATIONAL_ID      generic 3-2-4 digit shape (no all-zero group); add country shapes as custom
    DOB              a date within 30 characters after a birth keyword (dob, born, date of birth)
    URL_CREDENTIALS  scheme://user:password@host... (the whole URL is replaced)
    PERSON           names from a supplied roster file (one per line), whole-word, case-insensitive
    <custom>         regexes from config, with their own labels

Subcommands:
    scan       files (CSV, JSON, JSONL, text/logs): report label, location and count - NEVER the
               value. Exit 1 on any finding. Use it as a gate on fixtures and before an LLM call.
    redact     free text, mode mask | token (HMAC) | placeholder. Placeholder mode gives stable
               <EMAIL_1>, <PERSON_2> within a document and writes a LOCAL vault (JSON, with a TTL).
    rehydrate  swap placeholders back from the vault (refuses an expired vault).
    columns    per-column actions on CSV for one --destination: each column classified in
               column-classify's column_classes.csv gets its classes' rules from the client policy
               (--policy, data-classes), or its recorded override; actions come from column-actions.
    selftest   built-in positive/negative corpus; precision and recall per detector.

Library:
    from redact import redact_text, redact_for, rehydrate, load_profile
    text, vault = redact_text("mail a.person@example.com", profile)   # profile: dict or name
    original    = rehydrate(model_reply, vault)
    text, counts = redact_for(prompt, policy=policy, destination="llm")  # each span by its class's rule

Usage:
    python redact.py scan <path>... [--config redact.json] [--profile NAME] [--report scan.json]
    python redact.py redact [--in FILE|-] [--out FILE] [--mode placeholder|mask|token]
                            [--vault vault.json] [--manifest m.json] [--config] [--profile]
    python redact.py rehydrate --in FILE --vault vault.json [--out FILE]
    python redact.py columns --input in.csv --out out.csv --policy policy.json --destination dev_copy
                             [--classes column_classes.csv [--object schema.table]] [--config] [--profile]
                             [--manifest m.json]
                             [--source-env prod --target-env dev]
    python redact.py selftest [--min-precision 0.95] [--min-recall 0.95]

Exit codes: 0 clean, 1 findings (scan) / gaps (columns) / selftest below threshold,
            2 bad input or config, missing key, expired vault, a classification made under another
            policy, an unknown class, or an action redact cannot apply.
Standard library only. Needs column-actions, data-classes and column-classify, found by name
through `_kitpath`. The vault holds raw values: it stays on local disk and is never sent.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import importlib.util
import io
import ipaddress
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Dict, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402

try:
    sys.path.insert(0, str(resolve("column-actions", start=HERE)))
    sys.path.insert(0, str(resolve("data-classes", start=HERE)))
    from column_actions import actions, manifest, tokenizer  # noqa: E402
    from column_actions.actions import VOCABULARY, ActionError  # noqa: E402
    from column_actions.resolve import explain  # noqa: E402
    from data_classes.policy import DESTINATIONS, PolicyError, load_policy, parse_policy, rules_for  # noqa: E402,F401

    _spec = importlib.util.spec_from_file_location("column_classify",
                                                   str(resolve("column-classify", "column_classify", start=HERE)))
    column_classify = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(column_classify)
except LookupError as exc:  # a required module is not in the registry: bad input, exit 2
    if __name__ != "__main__":
        raise
    print(f"redact: required module missing: {exc}", file=sys.stderr)
    sys.exit(2)

VERSION = "0.1.0"
ALL = ["URL_CREDENTIALS", "EMAIL", "IBAN", "CARD", "NATIONAL_ID", "DOB", "IPV6", "IPV4", "PHONE",
       "PERSON"]
DEFAULT_PROFILE = {"detectors": "all", "mode": "placeholder", "vault_ttl_seconds": 3600,
                   "allow": [], "custom": [], "roster": None, "key_env": None}
# Profile keys that moved out of redact; an old config fails with the new place named (no reader for it).
MOVED_KEYS = {
    "class_actions": "a class's action is now its rule per destination in the client policy "
                     "(classes.<class>.rules.<destination>), given with --policy",
    "columns": "a per-column action is now an override in column-classify's config "
               "(columns.<object>.<column>.overrides)",
    "default_action": "a column no pattern classified is kept; classify it with column-classify "
                      "(columns.<object>.<column>.extends) to change that",
}
# Every action column-actions knows except date_shift (a text span has no entity to shift by), plus the
# detector scrub, which only redact can apply.
REDACT_SUPPORTS = (frozenset(VOCABULARY) - {"date_shift"}) | {"redact:detected"}
PLACEHOLDER = re.compile(r"<([A-Z][A-Z0-9_]*)_(\d+)>")
TEXT_EXT = {".txt", ".log", ".md", ".sql", ".yaml", ".yml", ".xml", ".html", ".ini", ".cfg", ""}


class RedactError(Exception):
    """Bad config/input, missing key, or expired vault. Maps to exit 2."""


# --------------------------------------------------------------------------- validators

def luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def iban_ok(raw: str) -> bool:
    s = raw.replace(" ", "").upper()
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    num = "".join(str(int(c, 36)) for c in moved)
    return int(num) % 97 == 1


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _card(m):
    d = _digits(m.group(0))
    return 13 <= len(d) <= 19 and d[0] in "23456" and len(set(d)) > 1 and luhn_ok(d)


def _phone(m):
    d = _digits(m.group(0))
    return 8 <= len(d) <= 15 and len(set(d)) > 2


def _ipv4(m):
    try:
        ipaddress.IPv4Address(m.group(0))
        return True
    except ValueError:
        return False


def _ipv6(m):
    s = m.group(0)
    if s.count(":") < 2 or not re.search(r"[0-9A-Fa-f]", s) or re.fullmatch(r"[\d:]+", s) and s.count(":") < 3:
        return False                                  # "12:30:45" is a time, not an address
    try:
        ipaddress.IPv6Address(s)
        return True
    except ValueError:
        return False


FILE_TLDS = {"png", "jpg", "jpeg", "gif", "svg", "webp", "css", "js", "ts", "py", "json", "map", "ico"}


def _email(m):
    return m.group(0).rsplit(".", 1)[-1].lower() not in FILE_TLDS   # icon@2x.png is an asset


def _national(m):
    a, b, c = m.group(0).split("-")
    return a != "000" and b != "00" and c != "0000"


DETECTORS = {
    "URL_CREDENTIALS": (re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s/:@]+:[^\s/@]+@[^\s\"'<>]+"), None),
    "EMAIL": (re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"), _email),
    "IBAN": (re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b"),
             lambda m: iban_ok(m.group(0))),
    "CARD": (re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])"), _card),
    "NATIONAL_ID": (re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])"), _national),
    "IPV6": (re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Fa-f:])"), _ipv6),
    "IPV4": (re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"), _ipv4),
    "PHONE": (re.compile(r"(?<![\w+])\+\d{1,3}(?:[ .-]?(?:\(\d{1,4}\)|\d{1,4})){2,5}(?![\w])"
                         r"|(?<![\w(])(?:\(\d{3}\) ?|\d{3}[ .-])\d{3}[ .-]\d{4}(?!\w)"
                         r"|(?<!\w)0\d{1,4}[ .-]\d{3,4}[ .-]\d{3,4}(?!\w)"), _phone),
}
# The data class of each detector's finding, looked up in the client policy by redact_for.
DETECTOR_CLASS = {
    "EMAIL": "person_identifier", "PHONE": "person_identifier", "NATIONAL_ID": "person_identifier",
    "DOB": "person_identifier", "PERSON": "person_identifier", "IPV4": "person_identifier",
    "IPV6": "person_identifier",
    "CARD": "financial", "IBAN": "financial",
    "URL_CREDENTIALS": "credential",
}
DOB_KEYWORD = re.compile(r"\b(?:d\.?o\.?b\.?|date of birth|birth ?date|born(?: on)?|birthday)\b\W{0,3}",
                         re.IGNORECASE)
DATE_SHAPE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}"
                        r"|\d{1,2} [A-Za-z]{3,9},? \d{4}|[A-Za-z]{3,9} \d{1,2},? \d{4}")


# --------------------------------------------------------------------------- profiles

class Profile:
    def __init__(self, cfg: dict, name: str = "default", base_dir: Path = None):
        cfg = {**DEFAULT_PROFILE, **(cfg or {})}
        for old, now in MOVED_KEYS.items():
            if old in cfg:
                raise RedactError(f"profile {name}: {old} is no longer read; {now}")
        self.name = name
        self.cfg = cfg
        det = cfg["detectors"]
        self.detectors = list(ALL) if det == "all" else list(det)
        for d in self.detectors:
            if d not in ALL:
                raise RedactError(f"profile {name}: unknown detector {d!r}; known: {', '.join(ALL)}")
        self.mode = cfg["mode"]
        if self.mode not in ("placeholder", "mask", "token"):
            raise RedactError(f"profile {name}: mode must be placeholder, mask or token")
        try:
            self.allow = [re.compile(p) for p in cfg.get("allow", [])]
            self.custom = [(c["label"].upper(), re.compile(c["pattern"], re.IGNORECASE if c.get("ignore_case") else 0))
                           for c in cfg.get("custom", [])]
        except (KeyError, re.error, AttributeError) as e:
            raise RedactError(f"profile {name}: bad allow/custom pattern ({e})")
        self.classes = dict(DETECTOR_CLASS)
        for (label, _), c in zip(self.custom, cfg.get("custom", [])):
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*", label):
                raise RedactError(f"profile {name}: custom label {label!r} must be UPPER_SNAKE")
            if label in ALL:
                raise RedactError(f"profile {name}: custom label {label} is a built-in detector; a custom "
                                  f"detector needs its own label, or it would reclassify every {label} match")
            if not isinstance(c.get("class"), str) or not c["class"].strip():
                raise RedactError(f"profile {name}: custom detector {label} needs a \"class\" "
                                  f"(the data class the policy rules it by)")
            self.classes[label] = c["class"]
        self.roster = None
        if cfg.get("roster") and "PERSON" in self.detectors:
            path = Path(cfg["roster"])
            if base_dir and not path.is_absolute():
                path = base_dir / path
            try:
                names = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()
                         if ln.strip() and not ln.lstrip().startswith("#")]
            except OSError as e:
                raise RedactError(f"profile {name}: roster {path} unreadable ({e})")
            if names:
                alt = "|".join(re.escape(n) for n in sorted(set(names), key=len, reverse=True))
                self.roster = re.compile(rf"(?<!\w)(?:{alt})(?!\w)", re.IGNORECASE)
        self.ttl = int(cfg.get("vault_ttl_seconds", 3600))
        self.key_env = cfg.get("key_env")
        self._key = None
        self.sha256 = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode("utf-8")).hexdigest()

    def key(self) -> bytes:
        if self._key is None:
            try:
                self._key = tokenizer.load_key(self.key_env)
            except tokenizer.KeyMissing as e:
                raise RedactError(str(e))
        return self._key


def load_profile(config=None, name=None) -> Profile:
    """config: path, dict, or None (built-in default). name: profile within config['profiles']."""
    base_dir = None
    if config is None:
        return Profile({}, "default")
    if isinstance(config, (str, Path)):
        try:
            base_dir = Path(config).resolve().parent
            config = json.loads(Path(config).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise RedactError(f"config unreadable ({e})")
    if "profiles" not in config:                       # a bare profile dict
        return Profile(config, name or "inline", base_dir)
    name = name or config.get("default_profile") or next(iter(config["profiles"]))
    if name not in config["profiles"]:
        raise RedactError(f"profile {name!r} not in config; have {', '.join(config['profiles'])}")
    return Profile(config["profiles"][name], name, base_dir)


def _as_profile(profile) -> Profile:
    if isinstance(profile, Profile):
        return profile
    if profile is None or isinstance(profile, dict):
        return Profile(profile or {}, "inline")
    return load_profile(None) if profile == "default" else load_profile(profile)


# --------------------------------------------------------------------------- detection

def find_spans(text: str, profile) -> list:
    """Non-overlapping (start, end, label) spans, earliest-then-longest wins."""
    profile = _as_profile(profile)
    cands = []
    for label in profile.detectors:
        if label in DETECTORS:
            rx, ok = DETECTORS[label]
            for m in rx.finditer(text):
                if ok is None or ok(m):
                    cands.append((m.start(), m.end(), label))
        elif label == "DOB":
            for k in DOB_KEYWORD.finditer(text):
                m = DATE_SHAPE.search(text, k.end(), min(len(text), k.end() + 30))
                if m and "\n" not in text[k.end():m.start()]:
                    cands.append((m.start(), m.end(), "DOB"))
        elif label == "PERSON" and profile.roster:
            cands += [(m.start(), m.end(), "PERSON") for m in profile.roster.finditer(text)]
    for label, rx in profile.custom:
        cands += [(m.start(), m.end(), label) for m in rx.finditer(text) if m.end() > m.start()]
    priority = {lab: i for i, lab in enumerate(["URL_CREDENTIALS", "DOB"] + [c[0] for c in profile.custom]
                                                 + [d for d in ALL if d not in ("URL_CREDENTIALS", "DOB")])}
    cands.sort(key=lambda c: (c[0], -(c[1] - c[0]), priority.get(c[2], 99)))
    out, last = [], -1
    for s, e, lab in cands:
        if s >= last and not any(a.fullmatch(text[s:e]) for a in profile.allow):
            out.append((s, e, lab))
            last = e
    return out


def new_vault(ttl: int) -> dict:
    now = int(time.time())
    return {"kind": "redact-vault", "version": VERSION, "created_at": now, "expires_at": now + ttl,
            "map": {}}


def _norm(label, value):
    """Case-fold the labels where case carries no meaning, so A@example.com and a@example.com share a slot."""
    return value.lower() if label in ("EMAIL", "PERSON") else value


def _token(profile, value, label):
    """The HMAC token of one span; an email is case-folded first, so A@example.com and a@example.com join."""
    return tokenizer.token(profile.key(), value.lower() if label == "EMAIL" else value, label)


def _vault_index(vault):
    rev, counters = {}, Counter()
    for ph, val in vault["map"].items():
        m = PLACEHOLDER.fullmatch(ph)
        if m:
            rev[(m.group(1), _norm(m.group(1), val))] = ph
            counters[m.group(1)] = max(counters[m.group(1)], int(m.group(2)))
    return rev, counters


def redact_text(text: str, profile=None, mode: str = None, vault: dict = None, counts: Counter = None):
    """Return (redacted_text, vault). vault is None unless mode is placeholder."""
    profile = _as_profile(profile)
    mode = mode or profile.mode
    if mode == "placeholder":
        if vault is None:
            vault = new_vault(profile.ttl)
        check_vault(vault)
        rev, counters = _vault_index(vault)
    out, pos = [], 0
    for s, e, label in find_spans(text, profile):
        value = text[s:e]
        if counts is not None:
            counts[label] += 1
        if mode == "placeholder":
            ph = rev.get((label, _norm(label, value)))
            if ph is None:                                  # first sighting: next number, remember it
                counters[label] += 1
                ph = f"<{label}_{counters[label]}>"
                rev[(label, _norm(label, value))] = ph
                vault["map"][ph] = value
            repl = ph
        elif mode == "token":
            repl = _token(profile, value, label)
        else:
            repl = actions.apply(value, {"action": "mask"}, key=None, label=label)
        out.append(text[pos:s])
        out.append(repl)
        pos = e
    out.append(text[pos:])
    return "".join(out), (vault if mode == "placeholder" else None)


def spans_for(text: str, *, policy, destination: str, profile=None, counts: Counter = None) -> list:
    """The spans redact_for replaces in `text`, as (start, end, replacement), in order and non-overlapping.

    A span whose class's rule is `keep` is not listed: it is not replaced. Every class the profile's
    detectors use is looked up before the text is read, so a class the policy does not define raises
    PolicyError even when nothing matches. A class with no rule for the destination fails closed:
    `[<LABEL>]`, also counted as `fail_closed:<class>`. `counts`, when given, gains the replaced spans
    per label.
    """
    profile = _as_profile(profile)
    labels = list(profile.detectors) + [label for label, _ in profile.custom]
    rules = rules_for(policy, sorted({profile.classes[label] for label in labels}), destination)  # all, up front
    out = []
    for s, e, label in find_spans(text, profile):
        cls = profile.classes[label]
        rule = rules[cls]
        if rule is not None and rule["action"] == "keep":
            continue
        if rule is None and counts is not None:
            counts[f"fail_closed:{cls}"] += 1
        repl = _token(profile, text[s:e], label) if rule is not None and rule["action"] == "hmac" else f"[{label}]"
        if counts is not None:
            counts[label] += 1
        out.append((s, e, repl))
    return out


def redact_for(text: str, *, policy, destination: str, profile=None) -> Tuple[str, Dict[str, int]]:
    """Redact `text` for one destination: each detected span gets its class's rule in `policy`.

    `keep` leaves the span, `hmac` writes its token, any other action writes `[<LABEL>]`; see
    spans_for, which decides each span. Returns the text and the counts of replaced spans per label.
    """
    counts: Counter = Counter()
    out, pos = [], 0
    for s, e, repl in spans_for(text, policy=policy, destination=destination, profile=profile, counts=counts):
        out += [text[pos:s], repl]
        pos = e
    out.append(text[pos:])
    return "".join(out), dict(counts)


def check_vault(vault: dict):
    if not isinstance(vault, dict) or vault.get("kind") != "redact-vault" or "map" not in vault:
        raise RedactError("not a redact vault")
    if int(time.time()) > int(vault.get("expires_at", 0)):
        raise RedactError("vault has expired (TTL); it can no longer be used - redact again")


def rehydrate(text: str, vault: dict) -> str:
    """Swap <LABEL_N> placeholders back. Unknown placeholders are left as they are."""
    check_vault(vault)
    return PLACEHOLDER.sub(lambda m: vault["map"].get(m.group(0), m.group(0)), text)


def save_vault(vault: dict, path: Path):
    path.write_text(json.dumps(vault, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_vault(path: Path) -> dict:
    try:
        vault = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RedactError(f"vault {path} unreadable ({e})")
    check_vault(vault)
    return vault


# --------------------------------------------------------------------------- scan

def _walk_json(node, path, sink):
    if isinstance(node, dict):
        for k, v in node.items():
            _walk_json(v, f"{path}.{k}" if re.fullmatch(r"[A-Za-z_]\w*", str(k)) else f"{path}[{json.dumps(k)}]", sink)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _walk_json(v, f"{path}[{i}]", sink)
    elif isinstance(node, (str, int, float)) and not isinstance(node, bool):
        sink(path, str(node))


def scan_text_units(path: Path):
    """Yield (location, text) units for a file. Never yields anything but text to scan."""
    data = path.read_bytes()
    if b"\x00" in data[:4096] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    else:
        text = data.decode("utf-8-sig", errors="replace")
    ext = path.suffix.lower()
    if ext in (".csv", ".tsv"):
        rdr = csv.reader(io.StringIO(text, newline=""), delimiter="\t" if ext == ".tsv" else ",")
        header = None
        for r, row in enumerate(rdr):
            if header is None:
                header = row
                for c, cell in enumerate(row):
                    yield f"header column {c + 1}", cell
                continue
            for c, cell in enumerate(row):
                col = header[c] if c < len(header) else f"#{c + 1}"
                yield f"row {r} column {col}", cell
    elif ext == ".json":
        try:
            doc = json.loads(text)
        except ValueError:
            yield from ((f"line {i}", ln) for i, ln in enumerate(text.splitlines(), 1))
            return
        units = []
        _walk_json(doc, "$", lambda p, v: units.append((p, v)))
        yield from units
    elif ext in (".jsonl", ".ndjson"):
        for i, ln in enumerate(text.splitlines(), 1):
            if not ln.strip():
                continue
            try:
                doc = json.loads(ln)
            except ValueError:
                yield f"line {i}", ln
                continue
            units = []
            _walk_json(doc, "$", lambda p, v: units.append((p, v)))
            yield from ((f"line {i} {p}", v) for p, v in units)
    else:
        yield from ((f"line {i}", ln) for i, ln in enumerate(text.splitlines(), 1))


def iter_files(paths):
    for p in paths:
        p = Path(p)
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and not any(part.startswith(".") or part == "__pycache__" for part in f.parts):
                    yield f
        elif p.is_file():
            yield p
        else:
            raise RedactError(f"{p}: no such file or directory")


def scan(paths, profile, ignore=()):
    """Return findings: [{file, location, label, count}] - labels and counts only, never values."""
    profile = _as_profile(profile)
    findings = []
    for f in iter_files(paths):
        try:
            units = list(scan_text_units(f))
        except OSError as e:
            raise RedactError(f"{f}: {e}")
        for loc, text in units:
            c = Counter(lab for _, _, lab in find_spans(text, profile) if lab not in ignore)
            for lab, n in sorted(c.items()):
                findings.append({"file": str(f), "location": loc, "label": lab, "count": n})
    return findings


# --------------------------------------------------------------------------- columns

def plan_columns(header, classes, policy, destination: str):
    """Return ({column: Resolution}, gaps) for one destination.

    A column with no row in `classes` resolves like a row with no class: the policy's `unclassified`
    rule for the destination, kept without one. A column name under several objects must resolve to
    the same action under each, or RedactError names them (narrow the file with --object). Gaps are `explain` lines for the columns where a class had no
    rule; such a column resolves to drop.
    """
    rows = {col: (classes.rows_for(col) if classes else ()) for col in header}
    plan, gaps = {}, []
    for col in header:
        found = [column_classify.resolve_for(r, policy, destination) for r in rows[col]]
        if not found:
            res = column_classify.resolve_unclassified(policy, destination)
        else:
            if any(r.action != found[0].action for r in found[1:]):
                objects = ", ".join(f"{row.object} ({json.dumps(r.action, sort_keys=True)} from {r.source})"
                                    for row, r in zip(rows[col], found))
                raise RedactError(f"column {col} resolves differently under {objects}; "
                                  f"pass --object to say which object the input is")
            res = found[0]._replace(gaps=tuple(sorted({g for r in found for g in r.gaps})))
        actions.require_supported(res.action, REDACT_SUPPORTS, tool="redact",
                                  where=f"column {col} ({res.source}, destination {destination})")
        plan[col] = res
        if res.gaps:
            gaps.append(explain(res, column=col))
    return plan, gaps


# --------------------------------------------------------------------------- manifest

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p) -> str:
    return sha256_bytes(Path(p).read_bytes())


def write_manifest(path, profile, mode, inputs, outputs, counts, args=None, extra=None,
                   destination=None, policy=None):
    """Write the redaction manifest through column-actions' writer. Text redaction has no policy:
    its destination and policy fields are null."""
    return manifest.write_manifest(
        path, tool="redact", version=VERSION, destination=destination,
        policy=(policy.version, policy.sha256) if policy else (None, None),
        inputs=inputs, outputs=outputs, counts=counts,
        key_fingerprint=tokenizer.key_fingerprint(profile._key) if profile._key else None,
        flow={"source_env": getattr(args, "source_env", None), "target_env": getattr(args, "target_env", None)},
        now=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        extra={"profile": {"name": profile.name, "sha256": profile.sha256, "detectors": profile.detectors},
               "mode": mode, **(extra or {})})


# --------------------------------------------------------------------------- selftest

SELFTEST = {
    "EMAIL": (["contact a.person@example.com today", "x+tag@sub.example.org", "Mail: B_P@mail.example.org"],
              ["user at example dot com", "@handle only", "file@2x.png is an asset"]),
    "PHONE": (["call +1 555 0100 1234", "tel (555) 010-0199", "+44 20 7946 0018", "555-010-0142",
               "ring 020 7946 0018"],
              ["order 2026-01-15", "build 1.2.3", "id 1234", "ref 12-34"]),
    "CARD": (["card 4111111111111111", "4111 1111 1111 1111", "5555-5555-5555-4444", "378282246310005"],
             ["4111111111111112", "1234567890123456", "0000000000000000", "order 41111111"]),
    "IBAN": (["IBAN DE89 3704 0044 0532 0130 00", "GB82WEST12345698765432"],
             ["DE89 3704 0044 0532 0130 01", "AB12 CDEF GHIJ"]),
    "IPV4": (["from 192.0.2.10 ok", "host 10.0.0.1", "198.51.100.255"],
             ["999.1.1.1", "version 1.2.3", "1.2.3.4.5"]),
    "IPV6": (["addr 2001:db8::1 up", "fe80::1ff:fe23:4567:890a"],
             ["at 12:30:45", "ratio 1:2", "a::b::c"]),
    "NATIONAL_ID": (["id 123-45-6789", "ssn: 987-65-4321"],
                    ["000-12-3456", "123-00-4567", "phone 555-0100", "123-456-7890"]),
    "DOB": (["DOB: 1990-02-14", "born on 14/02/1990", "date of birth 3 March 1985"],
            ["shipped 1990-02-14", "dob field empty", "born in a small town"]),
    "URL_CREDENTIALS": (["postgres://svc:s3cret@db.example.com:5432/app", "https://user:pw@example.com/x"],
                        ["https://example.com/a", "mailto:a@example.com"]),
}


def selftest(min_precision=0.95, min_recall=0.95):
    prof = Profile({"detectors": [d for d in ALL if d != "PERSON"]}, "selftest")
    rows, ok = [], True
    for label, (pos, neg) in SELFTEST.items():
        tp = sum(1 for t in pos if any(lab == label for _, _, lab in find_spans(t, prof)))
        fn = len(pos) - tp
        fp = sum(1 for t in neg if any(lab == label for _, _, lab in find_spans(t, prof)))
        precision = tp / (tp + fp) if tp + fp else 1.0
        recall = tp / (tp + fn) if tp + fn else 1.0
        passed = precision >= min_precision and recall >= min_recall
        ok &= passed
        rows.append({"detector": label, "tp": tp, "fp": fp, "fn": fn,
                     "precision": round(precision, 3), "recall": round(recall, 3), "pass": passed})
    roster = Profile({"detectors": ["PERSON"]}, "selftest")
    roster.roster = re.compile(r"(?<!\w)(?:Alex Sample|Jamie Example)(?!\w)", re.IGNORECASE)
    pos = ["met alex sample today", "Jamie Example wrote"]
    neg = ["Alexandra Sampler", "example data"]
    tp = sum(1 for t in pos if find_spans(t, roster))
    fp = sum(1 for t in neg if find_spans(t, roster))
    p, r = tp / (tp + fp) if tp + fp else 1.0, tp / len(pos)
    rows.append({"detector": "PERSON", "tp": tp, "fp": fp, "fn": len(pos) - tp, "precision": round(p, 3),
                 "recall": round(r, 3), "pass": p >= min_precision and r >= min_recall})
    ok &= rows[-1]["pass"]
    return rows, ok


# --------------------------------------------------------------------------- CLI

def _read_in(path):
    if path in (None, "-"):
        return sys.stdin.read(), "stdin"
    try:
        return Path(path).read_text(encoding="utf-8"), str(path)
    except (OSError, UnicodeDecodeError) as e:
        raise RedactError(f"{path}: {e}")


def _write_out(text, path):
    if path in (None, "-"):
        sys.stdout.buffer.write(text.encode("utf-8"))
    else:
        Path(path).write_text(text, encoding="utf-8")


def cmd_scan(args):
    profile = load_profile(args.config, args.profile)
    findings = scan(args.paths, profile, ignore=set(args.ignore_label or []))
    by_label = Counter()
    for f in findings:
        by_label[f["label"]] += f["count"]
    report = {"tool": "redact scan", "version": VERSION, "profile": profile.name,
              "files_scanned": len(list(iter_files(args.paths))), "total": sum(by_label.values()),
              "by_label": dict(sorted(by_label.items())), "findings": findings}
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for f in findings[:200]:
        print(f"FOUND  {f['label']:<16} x{f['count']:<3} {f['file']}  {f['location']}")
    if len(findings) > 200:
        print(f"...    {len(findings) - 200} more locations (see --report)")
    print(f"scan: {report['files_scanned']} files, {report['total']} findings"
          + (f" ({', '.join(f'{k} {v}' for k, v in report['by_label'].items())})" if findings else ""))
    return 1 if findings else 0


def cmd_redact(args):
    profile = load_profile(args.config, args.profile)
    mode = args.mode or profile.mode
    text, src = _read_in(args.inp)
    vault = None
    if mode == "placeholder":
        vault = load_vault(args.vault) if args.vault and Path(args.vault).exists() else new_vault(profile.ttl)
    counts = Counter()
    out, vault = redact_text(text, profile, mode=mode, vault=vault, counts=counts)
    if mode == "placeholder":
        if not args.vault:
            raise RedactError("placeholder mode needs --vault <path> (local only) so rehydrate can work")
        save_vault(vault, Path(args.vault))
    _write_out(out, args.out)
    if args.manifest:
        write_manifest(args.manifest, profile, mode,
                       [{"path": src, "sha256": sha256_bytes(text.encode("utf-8"))}],
                       [{"path": args.out or "stdout", "sha256": sha256_bytes(out.encode("utf-8"))}],
                       counts, args)
    sys.stderr.write(f"redact: {sum(counts.values())} replaced ({', '.join(f'{k} {v}' for k, v in sorted(counts.items())) or 'none'}); mode {mode}\n")
    return 0


def cmd_rehydrate(args):
    text, _ = _read_in(args.inp)
    _write_out(rehydrate(text, load_vault(args.vault)), args.out)
    return 0


def cmd_columns(args):
    if args.object and not args.classes:
        raise RedactError("--object needs --classes: it selects that object's rows of the classes file")
    profile = load_profile(args.config, args.profile)
    policy = load_policy(args.policy)
    classes = None
    if args.classes:
        classes = column_classify.load_classes(args.classes, object=args.object)
        if args.object and not classes.rows:
            raise RedactError(f"{args.classes} has no row for object {args.object}")
        column_classify.require_policy(classes, policy)
    try:
        raw = Path(args.input).read_bytes()
        text = raw.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise RedactError(f"{args.input}: {e}")
    rdr = csv.DictReader(io.StringIO(text, newline=""))
    header = rdr.fieldnames or []
    if not header:
        raise RedactError(f"{args.input}: no header row")
    plan, gaps = plan_columns(header, classes, policy, args.destination)
    if gaps:
        print(f"FAIL  classes with no rule for destination {args.destination} (add the rule to the policy, "
              f"or an override in column-classify); nothing written:")
        for g in gaps:
            print(f"      - {g}")
        return 1
    acts = {c: r.action for c, r in plan.items()}
    scrubs = [c for c, a in acts.items() if actions.strictness_key(a) == "redact:detected"]
    if scrubs and profile.mode == "placeholder":
        raise RedactError(f"columns {', '.join(scrubs)}: a detector scrub needs profile mode mask or token "
                          f"(a per-cell placeholder vault would be unusable)")
    if any(a["action"] in actions.KEYED for a in acts.values()) or (scrubs and profile.mode == "token"):
        profile.key()                                     # fail closed before writing anything
    key = profile._key

    def scrub(v):
        return redact_text(v, profile, profile.mode)[0]

    out_cols = [c for c in header if acts[c]["action"] != "drop"]
    counts = Counter()
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=out_cols, lineterminator="\n")
    w.writeheader()
    rows = 0
    for row in rdr:
        out = {}
        for c in out_cols:
            value = row.get(c)
            if acts[c]["action"] != "keep" and value not in (None, ""):
                counts[f"{c}:{acts[c]['action']}"] += 1
            out[c] = actions.apply(value, acts[c], key=key, label=c.upper(), row=row, scrub=scrub)
        w.writerow(out)
        rows += 1
    for c in header:
        if acts[c]["action"] == "drop":
            counts[f"{c}:drop"] = rows
    data = buf.getvalue().encode("utf-8")
    Path(args.out).write_bytes(data)
    path = args.manifest or str(Path(args.out).with_name("redaction_manifest.json"))
    write_manifest(path, profile, "columns",
                   [{"path": str(args.input), "sha256": sha256_bytes(raw)}],
                   [{"path": str(args.out), "sha256": sha256_bytes(data)}], counts, args,
                   destination=args.destination, policy=policy,
                   extra={"rows": rows, "columns": acts, "sources": {c: plan[c].source for c in header},
                          "classified": {f"{r.object}.{r.column}": list(r.classes)
                                         for r in (classes.rows if classes else ()) if r.classes}})
    print(f"columns: {rows} rows; {sum(1 for a in acts.values() if a['action'] != 'keep')} columns "
          f"transformed for {args.destination}; manifest {path}")
    return 0


def cmd_selftest(args):
    rows, ok = selftest(args.min_precision, args.min_recall)
    print(f"{'detector':<16} {'tp':>3} {'fp':>3} {'fn':>3} {'precision':>9} {'recall':>7}")
    for r in rows:
        print(f"{r['detector']:<16} {r['tp']:>3} {r['fp']:>3} {r['fn']:>3} {r['precision']:>9.3f} "
              f"{r['recall']:>7.3f}  {'ok' if r['pass'] else 'BELOW THRESHOLD'}")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Detect, redact, tokenize and rehydrate PII.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--config")
        p.add_argument("--profile")

    s = sub.add_parser("scan")
    s.add_argument("paths", nargs="+")
    s.add_argument("--report")
    s.add_argument("--ignore-label", action="append")
    common(s)
    r = sub.add_parser("redact")
    r.add_argument("--in", dest="inp")
    r.add_argument("--out")
    r.add_argument("--mode", choices=["placeholder", "mask", "token"])
    r.add_argument("--vault")
    r.add_argument("--manifest")
    r.add_argument("--source-env")
    r.add_argument("--target-env")
    common(r)
    h = sub.add_parser("rehydrate")
    h.add_argument("--in", dest="inp", required=True)
    h.add_argument("--vault", required=True)
    h.add_argument("--out")
    c = sub.add_parser("columns")
    c.add_argument("--input", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--policy", required=True, help="the client policy (data-classes)")
    c.add_argument("--destination", required=True, choices=DESTINATIONS)
    c.add_argument("--classes", help="column_classes.csv written by column-classify under --policy")
    c.add_argument("--object", help="use only the --classes rows of this object (equal, or ending .<object>)")
    c.add_argument("--manifest")
    c.add_argument("--source-env")
    c.add_argument("--target-env")
    common(c)
    t = sub.add_parser("selftest")
    t.add_argument("--min-precision", type=float, default=0.95)
    t.add_argument("--min-recall", type=float, default=0.95)
    args = ap.parse_args(argv)
    try:
        return {"scan": cmd_scan, "redact": cmd_redact, "rehydrate": cmd_rehydrate,
                "columns": cmd_columns, "selftest": cmd_selftest}[args.cmd](args)
    except (RedactError, ActionError, PolicyError, column_classify.ClassifyError) as e:
        sys.stderr.write(f"redact: {e}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
