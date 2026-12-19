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
    columns    per-column actions on CSV: keep, drop, mask, hmac, generalize, null, fake, redact -
               from column-classify's column_classes.csv (class_actions) or explicit config.
    selftest   built-in positive/negative corpus; precision and recall per detector.

Library:
    from redact import redact_text, rehydrate, load_profile
    text, vault = redact_text("mail a.person@example.com", profile)   # profile: dict or name
    original    = rehydrate(model_reply, vault)

Usage:
    python redact.py scan <path>... [--config redact.json] [--profile NAME] [--report scan.json]
    python redact.py redact [--in FILE|-] [--out FILE] [--mode placeholder|mask|token]
                            [--vault vault.json] [--manifest m.json] [--config] [--profile]
    python redact.py rehydrate --in FILE --vault vault.json [--out FILE]
    python redact.py columns --input in.csv --out out.csv [--classes column_classes.csv]
                             [--config] [--profile] [--manifest m.json]
                             [--source-env prod --target-env dev]
    python redact.py selftest [--min-precision 0.95] [--min-recall 0.95]

Exit codes: 0 clean, 1 findings (scan) / gaps (columns) / selftest below threshold,
            2 bad input or config, missing key, expired vault.
Standard library only. The vault holds raw values: it stays on local disk and is never sent.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import ipaddress
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _tokenizer  # noqa: E402

VERSION = "0.1.0"
ALL = ["URL_CREDENTIALS", "EMAIL", "IBAN", "CARD", "NATIONAL_ID", "DOB", "IPV6", "IPV4", "PHONE",
       "PERSON"]
DEFAULT_PROFILE = {"detectors": "all", "mode": "placeholder", "vault_ttl_seconds": 3600,
                   "allow": [], "custom": [], "roster": None, "key_env": None}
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
DOB_KEYWORD = re.compile(r"\b(?:d\.?o\.?b\.?|date of birth|birth ?date|born(?: on)?|birthday)\b\W{0,3}",
                         re.IGNORECASE)
DATE_SHAPE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}"
                        r"|\d{1,2} [A-Za-z]{3,9},? \d{4}|[A-Za-z]{3,9} \d{1,2},? \d{4}")


# --------------------------------------------------------------------------- profiles

class Profile:
    def __init__(self, cfg: dict, name: str = "default", base_dir: Path = None):
        cfg = {**DEFAULT_PROFILE, **(cfg or {})}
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
        for label, _ in self.custom:
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*", label):
                raise RedactError(f"profile {name}: custom label {label!r} must be UPPER_SNAKE")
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
                self._key = _tokenizer.load_key(self.key_env)
            except _tokenizer.KeyMissing as e:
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


def mask_value(value: str, label: str, char: str = "*") -> str:
    keep = 4 if label in ("CARD", "IBAN") else 0
    alnum = [i for i, ch in enumerate(value) if ch.isalnum()]
    visible = set(alnum[-keep:]) if keep else set()
    if label == "EMAIL" and "@" in value:
        return value[:1] + char * 3 + "@" + char * 3
    return "".join(ch if (i in visible or not ch.isalnum()) else char for i, ch in enumerate(value))


def new_vault(ttl: int) -> dict:
    now = int(time.time())
    return {"kind": "redact-vault", "version": VERSION, "created_at": now, "expires_at": now + ttl,
            "map": {}}


def _norm(label, value):
    """Case-fold the labels where case carries no meaning, so A@example.com and a@example.com share a slot."""
    return value.lower() if label in ("EMAIL", "PERSON") else value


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
            repl = _tokenizer.token(profile.key(), value.lower() if label == "EMAIL" else value, label)
        else:
            repl = mask_value(value, label)
        out.append(text[pos:s])
        out.append(repl)
        pos = e
    out.append(text[pos:])
    return "".join(out), (vault if mode == "placeholder" else None)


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

FAKE_FIRST = ["Alex", "Sam", "Jordan", "Taylor", "Casey", "Riley", "Morgan", "Jamie", "Quinn", "Avery"]
FAKE_LAST = ["Sample", "Example", "Tester", "Placeholder", "Demo", "Mock", "Dummy", "Fixture"]
ACTIONS = {"keep", "drop", "mask", "hmac", "generalize", "null", "fake", "redact"}


def _norm_action(a, where):
    if isinstance(a, str):
        a = {"action": a}
    if not isinstance(a, dict) or a.get("action") not in ACTIONS:
        raise RedactError(f"{where}: action must be one of {', '.join(sorted(ACTIONS))}")
    if a["action"] == "generalize" and a.get("how") not in ("year", "month", "zip3", "prefix"):
        raise RedactError(f"{where}: generalize needs how = year | month | zip3 | prefix")
    if a["action"] == "redact" and a.get("mode", "mask") not in ("mask", "token"):
        raise RedactError(f"{where}: redact in a column takes mode mask or token (a per-cell vault "
                          f"would be unusable)")
    return a


def generalize(value: str, how: str, n: int = 3) -> str:
    if not value:
        return value
    if how in ("year", "month"):
        m = re.search(r"\b(\d{4})-(\d{1,2})", value) or None
        if m:
            return m.group(1) if how == "year" else f"{m.group(1)}-{int(m.group(2)):02d}"
        m = re.search(r"\b(\d{4})\b", value)
        return m.group(1) if (m and how == "year") else ""
    if how == "zip3":
        return _digits(value)[:3] or value[:3]
    return value[:n]


def fake_value(key: bytes, value: str, kind: str, label: str) -> str:
    h = _tokenizer.digest(key, value, "FAKE_" + label)
    if kind == "email":
        return f"user.{h[:8]}@example.com"
    if kind == "phone":
        return f"555-01{int(h[:4], 16) % 100:02d}"
    if kind == "name":
        return f"{FAKE_FIRST[int(h[:4], 16) % len(FAKE_FIRST)]} {FAKE_LAST[int(h[4:8], 16) % len(FAKE_LAST)]}"
    if kind == "digits":
        return _tokenizer.preserve(key, value, label)
    return f"{label.lower()}_{h[:10]}"


def load_classes(path):
    out = {}
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rdr = csv.DictReader(fh)
        if not rdr.fieldnames or "column" not in rdr.fieldnames:
            raise RedactError(f"{path}: expected column-classify output with a `column` header")
        for r in rdr:
            classes = [c for c in re.split(r"[;,|]", r.get("data_classes") or "") if c.strip()]
            if classes and r.get("finding") != "allowlisted":
                out.setdefault(r["column"], set()).update(c.strip() for c in classes)
    return out


def plan_columns(header, cfg: dict, classes: dict):
    """Return ({column: action}, gaps). A classified column with no action is a gap."""
    explicit = {c: _norm_action(a, f"columns.{c}") for c, a in (cfg.get("columns") or {}).items()}
    class_actions = {k: _norm_action(a, f"class_actions.{k}") for k, a in (cfg.get("class_actions") or {}).items()}
    default = _norm_action(cfg.get("default_action", "keep"), "default_action")
    unknown = set(explicit) - set(header)
    if unknown:
        raise RedactError(f"config names columns not in the input: {', '.join(sorted(unknown))}")
    plan, gaps = {}, []
    for col in header:
        if col in explicit:
            plan[col] = explicit[col]
        elif col in classes:
            acts = [class_actions[c] for c in sorted(classes[col]) if c in class_actions]
            if not acts:
                gaps.append(f"{col} (classes: {', '.join(sorted(classes[col]))})")
                continue
            order = ["drop", "null", "hmac", "fake", "mask", "generalize", "redact", "keep"]
            plan[col] = sorted(acts, key=lambda a: order.index(a["action"]))[0]   # strictest wins
        else:
            plan[col] = default
    return plan, gaps


def apply_action(value, act, profile, col, counts):
    a = act["action"]
    if a == "keep" or value is None or value == "":
        return value
    counts[f"{col}:{a}"] += 1
    label = act.get("label", col.upper())
    if a == "mask":
        return mask_value(value, act.get("label", ""))
    if a == "hmac":
        return _tokenizer.token(profile.key(), value, label)
    if a == "generalize":
        return generalize(value, act["how"], int(act.get("n", 3)))
    if a == "null":
        return ""
    if a == "fake":
        return fake_value(profile.key(), value, act.get("kind", "text"), label)
    if a == "redact":
        text, _ = redact_text(value, profile, mode=act.get("mode", "mask"))
        return text
    return value


# --------------------------------------------------------------------------- manifest

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p) -> str:
    return sha256_bytes(Path(p).read_bytes())


def write_manifest(path, profile, mode, inputs, outputs, counts, args=None, extra=None):
    m = {
        "kind": "redaction-manifest", "tool": "redact", "version": VERSION,
        "created_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "profile": {"name": profile.name, "sha256": profile.sha256, "detectors": profile.detectors},
        "mode": mode,
        "key_fingerprint": _tokenizer.key_fingerprint(profile._key) if profile._key else None,
        "inputs": inputs, "outputs": outputs,
        "counts": dict(sorted(counts.items())),
        "flow": {"source_env": getattr(args, "source_env", None), "target_env": getattr(args, "target_env", None)},
    }
    if extra:
        m.update(extra)
    Path(path).write_text(json.dumps(m, indent=2) + "\n", encoding="utf-8")
    return m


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
    profile = load_profile(args.config, args.profile)
    cfg = profile.cfg
    classes = load_classes(args.classes) if args.classes else {}
    try:
        raw = Path(args.input).read_bytes()
        text = raw.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise RedactError(f"{args.input}: {e}")
    rdr = csv.DictReader(io.StringIO(text, newline=""))
    header = rdr.fieldnames or []
    if not header:
        raise RedactError(f"{args.input}: no header row")
    plan, gaps = plan_columns(header, cfg, classes)
    if gaps:
        print("FAIL  classified columns with no action (add class_actions or columns entries):")
        for g in gaps:
            print(f"      - {g}")
        return 1
    needs_key = any(a["action"] in ("hmac", "fake") or (a["action"] == "redact" and a.get("mode") == "token")
                    for a in plan.values())
    if needs_key:
        profile.key()                                     # fail closed before writing anything
    out_cols = [c for c in header if plan[c]["action"] != "drop"]
    counts = Counter()
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=out_cols, lineterminator="\n")
    w.writeheader()
    rows = 0
    for row in rdr:
        w.writerow({c: apply_action(row.get(c), plan[c], profile, c, counts) for c in out_cols})
        rows += 1
    for c in header:
        if plan[c]["action"] == "drop":
            counts[f"{c}:drop"] = rows
    data = buf.getvalue().encode("utf-8")
    Path(args.out).write_bytes(data)
    manifest = args.manifest or str(Path(args.out).with_name("redaction_manifest.json"))
    write_manifest(manifest, profile, "columns",
                   [{"path": str(args.input), "sha256": sha256_bytes(raw)}],
                   [{"path": str(args.out), "sha256": sha256_bytes(data)}], counts, args,
                   extra={"rows": rows, "columns": {c: plan[c] for c in header},
                          "classified": {c: sorted(v) for c, v in classes.items()}})
    print(f"columns: {rows} rows; {sum(1 for a in plan.values() if a['action'] != 'keep')} columns "
          f"transformed; manifest {manifest}")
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
    c.add_argument("--classes")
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
    except RedactError as e:
        sys.stderr.write(f"redact: {e}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
