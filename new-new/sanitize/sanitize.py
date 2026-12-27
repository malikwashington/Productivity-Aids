#!/usr/bin/env python3
"""sanitize.py - a cleansing and normalisation pipeline over CSV, driven by a JSON rule set.

Answers "is every value in this file in the shape downstream code assumes, and where it was not,
what did we change, what did we refuse, and can we prove it?". Dirty input is not an edge case;
it is the input. A stray zero-width space breaks a join, a cp1252 round-trip turns "é" into "Ã©",
"01/02/2026" means two different days depending on who typed it, and "(1,234)" is a negative
number that a naive cast reads as an error. This fixes what can be fixed deterministically, FLAGS
what cannot be fixed without guessing, and QUARANTINES what violates a declared rule - with an
audit that says which rule touched which column how many times.

Rules (global, applied to every column first, then per column, in the order listed):
    mojibake       repair UTF-8 that was decoded as cp1252 ("CafÃ©" -> "Café"); only when the
                   re-decode is strict-valid UTF-8, so real text is never "repaired". Runs first,
                   because strip_control would delete the C1 bytes a repair needs.
    strip_control  remove C0/C1 control characters (tab, CR and LF become a space for `trim` to
                   collapse) and zero-width / format characters (U+200B..U+200D, U+2060, U+FEFF,
                   soft hyphen, bidi marks)
    nfc            Unicode NFC normalisation
    trim           strip and collapse internal whitespace runs to one space (collapse: false keeps them)
    nulls          canonical null: any of null_tokens (case-insensitive) becomes null_output
    required       a null value fails
    date           parse with the listed `formats` to ISO 8601. A value two formats read as two
                   different dates (01/02/2026 under %d/%m/%Y and %m/%d/%Y) is AMBIGUOUS: flagged and
                   left unchanged, never guessed. Declare one format to resolve it.
    number         thousands separators, (1,234) -> -1234, currency symbols/codes, percent
    boolean        true/false vocabularies -> one canonical pair
    case           upper | lower | title
    key            identifier column: never numeric-coerced, leading zeros kept, optional zero-pad
    max_length     longer values fail (or truncate)
    regex          full-match validation
Every validating rule takes on_fail: reject (row -> quarantine) | flag | null | keep.

Usage:
    python sanitize.py run --input <in.csv> --rules <sanitize.json> --out <clean.csv>
                           [--quarantine quarantine.csv] [--flags flags.csv] [--audit audit.json]
                           [--classes column_classes.csv --policy policy.json] [--max-reject-rate 0.05]
    python sanitize.py sql --rules <sanitize.json> --dialect postgres|snowflake|databricks
                           --table <schema.table> --columns a,b,c [--view <schema.clean_view>]
                           [--out clean.sql]

Inputs:
    --input       CSV. Encoding is detected: BOM (utf-8-sig / utf-16), then strict utf-8, then a
                  cp1252 fallback. The encoding used is recorded in the audit.
    --rules       rule set JSON (copy sanitize.example.json)
    --classes     column-classify's column_classes.csv, read with its `load_classes`. A column is
                  classified when its dev_copy action under --policy is anything but keep (also:
                  "classified_columns" in the rule set). A column name classified under any object in
                  the file counts. The raw value of a classified column is never written to
                  quarantine or flags - only its hash.
    --policy      the client policy (data-classes) the classes were written under; required with
                  --classes, and a file classified under another policy is refused (exit 2).

Outputs:
    --out         cleaned CSV (utf-8), rejected rows removed
    quarantine    one line per failed reject rule: row, rule, column, value_hash, value, reason
    flags         same shape, for flagged values that stayed in the output (e.g. ambiguous dates)
    audit         JSON: counts per column and rule, rows in/out/rejected, reject rate, encoding,
                  sha256 of the input, output, quarantine and flags files, and of the rule set
    sql           (sql subcommand) one SELECT/VIEW that applies the same rules in-warehouse

Exit codes: 0 clean, 1 reject rate above --max-reject-rate, 2 bad input / config / missing key.
Standard library only (the sql/ dialects too). Needs the column-actions, data-classes and
column-classify modules, found by name through `_kitpath`.
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import datetime as dt
import hashlib
import io
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402

try:
    sys.path.insert(0, str(resolve("column-actions", start=HERE)))
    sys.path.insert(0, str(resolve("data-classes", start=HERE)))
    from column_actions import tokenizer  # noqa: E402
    from column_actions.actions import ActionError  # noqa: E402
    from data_classes.policy import PolicyError, load_policy, parse_policy  # noqa: E402,F401

    _spec = importlib.util.spec_from_file_location("column_classify",
                                                   str(resolve("column-classify", "column_classify", start=HERE)))
    column_classify = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(column_classify)
except LookupError as exc:  # a required module is not in the registry: bad input, exit 2
    if __name__ != "__main__":
        raise
    print(f"sanitize: required module missing: {exc}", file=sys.stderr)
    sys.exit(2)

VERSION = "0.1.0"
# Classes decide which raw values stay out of quarantine and flags in a copy headed for development.
DESTINATION = "dev_copy"
DEFAULT_NULLS = ["", "N/A", "NA", "NULL", "-", "NONE", "NIL", "#N/A"]
DEFAULT_GLOBAL = [{"rule": "mojibake"}, {"rule": "strip_control"}, {"rule": "nfc"},
                  {"rule": "trim"}, {"rule": "nulls"}]
DEFAULT_TRUE = ["true", "t", "yes", "y", "1"]
DEFAULT_FALSE = ["false", "f", "no", "n", "0"]
DEFAULT_CURRENCY = "$€£¥₹₩₽¢"
ON_FAIL = {"reject", "flag", "null", "keep"}
VALIDATING = {"required", "date", "number", "boolean", "key", "max_length", "regex"}
TRANSFORMING = {"strip_control", "mojibake", "nfc", "trim", "nulls", "case"}
RULES = VALIDATING | TRANSFORMING

ZERO_WIDTH = {0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x200E, 0x200F, 0x202A, 0x202B, 0x202C,
              0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069, 0x00AD}
MOJIBAKE_HINT = re.compile("[ÃÂâÅÆÐÑØ][\u0080-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e"
                           "\u0192\u02c6\u02dc\u2013\u2014\u2018-\u201e\u2020-\u2022\u2026\u2030"
                           "\u2039\u203a\u20ac\u2122]")
WS = re.compile(r"\s+")


class ConfigError(Exception):
    """Bad rule set or input. Maps to exit 2."""


# --------------------------------------------------------------------------- encoding

def read_text(path: Path):
    """Return (text, encoding). BOM first, then strict utf-8, then cp1252 (latin-1 for its holes)."""
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8"), "utf-8-sig"
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16"), "utf-16"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    out = []
    for b in data:                       # cp1252 leaves 0x81 0x8d 0x8f 0x90 0x9d undefined
        try:
            out.append(bytes([b]).decode("cp1252"))
        except UnicodeDecodeError:
            out.append(chr(b))
    return "".join(out), "cp1252"


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- transforms

def strip_control(v: str) -> str:
    out = []
    for ch in v:
        cp = ord(ch)
        if ch in "\t\n\r":
            out.append(" ")
        elif cp < 0x20 or 0x7F <= cp <= 0x9F or cp in ZERO_WIDTH:
            continue
        elif unicodedata.category(ch) == "Cf":          # other invisible format characters
            continue
        else:
            out.append(ch)
    return "".join(out)


def _to_cp1252_bytes(v: str):
    out = bytearray()
    for ch in v:
        try:
            out += ch.encode("cp1252")
        except UnicodeEncodeError:
            if ord(ch) < 256:
                out.append(ord(ch))
            else:
                return None
    return bytes(out)


def fix_mojibake(v: str) -> str:
    """Undo up to two rounds of UTF-8-read-as-cp1252. Strict decode is the safety catch."""
    for _ in range(2):
        if not MOJIBAKE_HINT.search(v):
            return v
        raw = _to_cp1252_bytes(v)
        if raw is None:
            return v
        try:
            fixed = raw.decode("utf-8")
        except UnicodeDecodeError:
            return v
        if fixed == v:
            return v
        v = fixed
    return v


# --------------------------------------------------------------------------- parsers

def parse_date(v: str, formats):
    """Return (iso, status) where status is ok | fail | ambiguous."""
    results = {}
    for fmt in formats:
        try:
            parsed = dt.datetime.strptime(v, fmt)
        except ValueError:
            continue
        has_time = any(t in fmt for t in ("%H", "%I", "%M", "%S"))
        iso = parsed.isoformat() if has_time else parsed.date().isoformat()
        results.setdefault(iso, fmt)
    if not results:
        return None, "fail"
    if len(results) > 1:
        return None, "ambiguous"
    return next(iter(results)), "ok"


def parse_number(v: str, rule: dict):
    """Return the canonical decimal string, or None when it is not a number."""
    s = v.strip()
    thousands = rule.get("thousands", ",")
    decimal = rule.get("decimal", ".")
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1].strip()
    if s.endswith("-") and not s.startswith("-"):           # trailing minus, ledger style
        negative, s = True, s[:-1].strip()
    percent = s.endswith("%")
    if percent:
        s = s[:-1].strip()
    for code in rule.get("currency_codes", ["USD", "EUR", "GBP", "JPY"]):
        if s.upper().startswith(code):
            s = s[len(code):].strip()
        elif s.upper().endswith(code):
            s = s[:-len(code)].strip()
    s = s.strip(rule.get("currency_symbols", DEFAULT_CURRENCY)).strip()
    if s.startswith("-"):
        negative, s = (not negative), s[1:].strip()
    elif s.startswith("+"):
        s = s[1:].strip()
    s = s.strip(rule.get("currency_symbols", DEFAULT_CURRENCY)).strip()
    if thousands:
        parts = s.split(decimal) if decimal else [s]
        if len(parts) > 2:
            return None
        whole = parts[0]
        if thousands in whole:
            groups = whole.split(thousands)
            if not (1 <= len(groups[0]) <= 3 and all(len(g) == 3 for g in groups[1:])):
                return None                                   # "1,23,4" is not a grouped number
            whole = "".join(groups)
        s = whole + ("." + parts[1] if len(parts) == 2 else "")
    elif decimal != ".":
        s = s.replace(decimal, ".")
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", s):
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    if percent and rule.get("percent", "fraction") == "fraction":
        d = d / Decimal(100)
    if negative:
        d = -d
    return format(d, "f")


# --------------------------------------------------------------------------- engine

class Ruleset:
    def __init__(self, cfg: dict, classified=()):
        if not isinstance(cfg, dict):
            raise ConfigError("rule set must be a JSON object")
        self.cfg = cfg
        self.null_tokens = {t.upper() for t in cfg.get("null_tokens", DEFAULT_NULLS)}
        self.null_output = cfg.get("null_output", "")
        self.global_rules = cfg.get("global", DEFAULT_GLOBAL)
        self.columns = cfg.get("columns", {})
        self.key_columns = set(cfg.get("key_columns", []))
        self.classified = set(cfg.get("classified_columns", [])) | set(classified)
        self.key_env = cfg.get("key_env")
        self._validate()

    def _validate(self):
        if not isinstance(self.global_rules, list) or not isinstance(self.columns, dict):
            raise ConfigError("`global` must be a list and `columns` an object")
        for where, rules in [("global", self.global_rules)] + list(self.columns.items()):
            if not isinstance(rules, list):
                raise ConfigError(f"rules for {where} must be a list")
            for r in rules:
                name = r.get("rule") if isinstance(r, dict) else None
                if name not in RULES:
                    raise ConfigError(f"{where}: unknown rule {name!r}; known: {', '.join(sorted(RULES))}")
                allowed = ON_FAIL | ({"truncate"} if name == "max_length" else set())
                if r.get("on_fail", "reject") not in allowed:
                    raise ConfigError(f"{where}.{name}: on_fail must be one of {sorted(allowed)}")
                if name == "date" and not r.get("formats"):
                    raise ConfigError(f"{where}.date: list at least one format in `formats`")
                if name == "regex":
                    try:
                        re.compile(r.get("pattern", ""))
                    except re.error as e:
                        raise ConfigError(f"{where}.regex: bad pattern ({e})")
                    if not r.get("pattern"):
                        raise ConfigError(f"{where}.regex: `pattern` is required")
                if name == "max_length" and not isinstance(r.get("max"), int):
                    raise ConfigError(f"{where}.max_length: `max` must be an integer")
                if name == "case" and r.get("mode") not in ("upper", "lower", "title"):
                    raise ConfigError(f"{where}.case: mode must be upper, lower or title")
                if name == "number" and (where in self.key_columns or where == "global"):
                    raise ConfigError(f"{where}: `number` on a key column (or globally) would strip "
                                      f"leading zeros from identifiers; use `key` instead")
        for col in self.key_columns:
            if not any(r.get("rule") == "key" for r in self.columns.get(col, [])):
                self.columns.setdefault(col, []).append({"rule": "key"})

    def rules_for(self, column: str):
        return list(self.global_rules) + list(self.columns.get(column, []))


def apply_rule(rule: dict, v, rs: Ruleset):
    """Return (new_value, outcome, reason). outcome: None | changed | fail | ambiguous."""
    name = rule["rule"]
    is_null = v is None or v == rs.null_output and name != "nulls"
    if name == "nulls":
        if v is not None and v.strip().upper() in rs.null_tokens and v != rs.null_output:
            return rs.null_output, "changed", ""
        return v, None, ""
    if name == "required":
        return (v, "fail", "value is required") if is_null else (v, None, "")
    if is_null:
        return v, None, ""
    if name == "strip_control":
        nv = strip_control(v)
    elif name == "mojibake":
        nv = fix_mojibake(v)
    elif name == "nfc":
        nv = unicodedata.normalize("NFC", v)
    elif name == "trim":
        nv = WS.sub(" ", v).strip() if rule.get("collapse", True) else v.strip()
    elif name == "case":
        nv = {"upper": v.upper(), "lower": v.lower(), "title": v.title()}[rule["mode"]]
    elif name == "date":
        iso, status = parse_date(v, rule["formats"])
        if status == "fail":
            return v, "fail", f"not a date in {rule['formats']}"
        if status == "ambiguous":
            return v, "ambiguous", "day/month ambiguous under the listed formats; declare one format"
        nv = iso
    elif name == "number":
        nv = parse_number(v, rule)
        if nv is None:
            return v, "fail", "not a number"
    elif name == "boolean":
        low = v.strip().lower()
        out_true, out_false = rule.get("output", ["true", "false"])
        if low in [t.lower() for t in rule.get("true", DEFAULT_TRUE)]:
            nv = out_true
        elif low in [f.lower() for f in rule.get("false", DEFAULT_FALSE)]:
            nv = out_false
        else:
            return v, "fail", "not a recognised boolean"
    elif name == "key":
        nv = v
        width = rule.get("width")
        if rule.get("digits_only") and not v.isdigit():
            return v, "fail", "key must be digits only"
        if width and v.isdigit() and len(v) < width:
            if rule.get("pad", True):
                nv = v.zfill(width)
            else:
                return v, "fail", f"key shorter than {width} digits (leading zeros lost upstream?)"
        if re.fullmatch(r"\d+\.0+|\d+(\.\d+)?[eE][+-]?\d+", v):
            return v, "fail", "key looks numeric-coerced (float or exponent form); re-extract as text"
    elif name == "max_length":
        if len(v) <= rule["max"]:
            return v, None, ""
        if rule.get("on_fail") == "truncate":
            return v[:rule["max"]], "changed", ""
        return v, "fail", f"longer than {rule['max']} characters"
    elif name == "regex":
        if re.fullmatch(rule["pattern"], v):
            return v, None, ""
        return v, "fail", rule.get("message", "does not match the declared pattern")
    else:  # pragma: no cover - guarded by _validate
        raise ConfigError(f"unknown rule {name}")
    return nv, ("changed" if nv != v else None), ""


def clean_row(row: dict, rs: Ruleset, counts):
    """Apply all rules to one row. Return (row, rejects, flags) - lists of (rule, column, raw, reason)."""
    rejects, flags = [], []
    out = {}
    for col, raw in row.items():
        v = raw
        for rule in rs.rules_for(col):
            name = rule["rule"]
            nv, outcome, reason = apply_rule(rule, v, rs)
            if outcome == "changed":
                counts[col][name]["changed"] += 1
                v = nv
            elif outcome == "ambiguous":
                counts[col][name]["flagged"] += 1
                action = rule.get("on_ambiguous", "flag")
                (rejects if action == "reject" else flags).append((name, col, raw, reason))
                if action == "reject":
                    counts[col][name]["rejected"] += 1
                    counts[col][name]["flagged"] -= 1
            elif outcome == "fail":
                action = rule.get("on_fail", "reject")
                if action == "reject":
                    counts[col][name]["rejected"] += 1
                    rejects.append((name, col, raw, reason))
                elif action == "flag":
                    counts[col][name]["flagged"] += 1
                    flags.append((name, col, raw, reason))
                elif action == "null":
                    counts[col][name]["nulled"] += 1
                    v = rs.null_output
                    break
        out[col] = v
    return out, rejects, flags


def unclassified_columns(header, classes, policy) -> set:
    """Header columns with no row in `classes`, when the policy's `unclassified` dev_copy rule is not
    keep: such a column is withheld like a classified one."""
    if column_classify.resolve_unclassified(policy, DESTINATION).action["action"] == "keep":
        return set()
    return {h for h in header if not classes.rows_for(h)}


def classified_columns(header, classes, policy) -> set:
    """Header columns whose dev_copy action is not keep under `policy`, matched to the file's rows
    case-insensitively (column_classify's rows_for).

    Sanitize withholds a raw value whatever the action is, so a name that is classified under any
    object in the file counts, and row order cannot decide. A class without a dev_copy rule
    resolves to drop, so its column counts; a class the policy lacks raises PolicyError.
    """
    return {h for h in header
            if any(column_classify.resolve_for(row, policy, DESTINATION).action["action"] != "keep"
                   for row in classes.rows_for(h))}


class Hasher:
    """value_hash for quarantine/flags: HMAC when key_env is configured, else plain sha256."""

    def __init__(self, key_env):
        self.key = tokenizer.load_key(key_env) if key_env else None
        self.method = (f"hmac-sha256 (key {tokenizer.key_fingerprint(self.key)})" if self.key
                       else "sha256 (unkeyed: dictionary-reversible for low-entropy values; set key_env)")

    def __call__(self, value) -> str:
        value = "" if value is None else value
        if self.key:
            return tokenizer.digest(self.key, value, "SANITIZE")[:16]
        return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


ISSUE_FIELDS = ["row", "rule", "column", "value_hash", "value", "reason"]


def run(args) -> int:
    policy = classes = None
    try:
        cfg = json.loads(Path(args.rules).read_text(encoding="utf-8"))
        if args.classes:
            if not args.policy:
                raise ConfigError("--classes needs --policy, the client policy column-classify ran under")
            policy = load_policy(args.policy)
            classes = column_classify.load_classes(args.classes)
            column_classify.require_policy(classes, policy)
            for row in classes.rows:              # a class the policy lacks is exit 2 before any input is read
                column_classify.resolve_for(row, policy, DESTINATION)
        rs = Ruleset(cfg)
        hasher = Hasher(rs.key_env)
        text, encoding = read_text(Path(args.input))
    except tokenizer.KeyMissing as e:
        sys.stderr.write(f"sanitize: {e}\n")
        return 2
    except (OSError, ValueError, ConfigError) as e:   # PolicyError, ActionError and ClassifyError too
        sys.stderr.write(f"sanitize: {e}\n")
        return 2
    rdr = csv.DictReader(io.StringIO(text, newline=""))
    if not rdr.fieldnames:
        sys.stderr.write("sanitize: input has no header row\n")
        return 2
    header = [strip_control(h).strip() for h in rdr.fieldnames]
    try:
        if policy is not None:
            rs.classified |= classified_columns(header, classes, policy)
            rs.classified |= unclassified_columns(header, classes, policy)
    except ValueError as e:                           # ClassifyError: a case-only clash in the file
        sys.stderr.write(f"sanitize: {e}\n")
        return 2
    named = {column_classify.fold(c) for c in rs.classified}   # config classified_columns, in any case
    rs.classified |= {h for h in header if column_classify.fold(h) in named}
    if len(set(header)) != len(header):
        sys.stderr.write("sanitize: duplicate column names in the header\n")
        return 2
    unknown = set(rs.columns) - set(header)
    if unknown and not cfg.get("allow_missing_columns", False):
        sys.stderr.write(f"sanitize: rules name columns not in the input: {', '.join(sorted(unknown))}\n")
        return 2
    counts = defaultdict(lambda: defaultdict(Counter))
    out_path = Path(args.out)
    q_path = Path(args.quarantine or out_path.with_name("quarantine.csv"))
    f_path = Path(args.flags or out_path.with_name("flags.csv"))
    a_path = Path(args.audit or out_path.with_name("sanitize_audit.json"))
    rows_in = rows_out = rows_rejected = 0

    def issue(writer, rownum, rule, col, raw, reason):
        writer.writerow({"row": rownum, "rule": rule, "column": col, "value_hash": hasher(raw),
                         "value": "" if col in rs.classified else (raw or ""), "reason": reason})

    with open(out_path, "w", encoding="utf-8", newline="") as fo, \
            open(q_path, "w", encoding="utf-8", newline="") as fq, \
            open(f_path, "w", encoding="utf-8", newline="") as ff:
        wo = csv.DictWriter(fo, fieldnames=header)
        wq = csv.DictWriter(fq, fieldnames=ISSUE_FIELDS)
        wf = csv.DictWriter(ff, fieldnames=ISSUE_FIELDS)
        wo.writeheader()
        wq.writeheader()
        wf.writeheader()
        for i, raw_row in enumerate(rdr, start=1):
            if None in raw_row:
                sys.stderr.write(f"sanitize: row {i} has more fields than the header\n")
                return 2
            row = {h: raw_row.get(orig) for h, orig in zip(header, rdr.fieldnames)}
            rows_in += 1
            clean, rejects, flags = clean_row(row, rs, counts)
            for rule, col, raw, reason in flags:
                issue(wf, i, rule, col, raw, reason)
            if rejects:
                rows_rejected += 1
                for rule, col, raw, reason in rejects:
                    issue(wq, i, rule, col, raw, reason)
                continue
            wo.writerow(clean)
            rows_out += 1
    rate = rows_rejected / rows_in if rows_in else 0.0
    breached = args.max_reject_rate is not None and rate > args.max_reject_rate
    audit = {
        "tool": "sanitize", "version": VERSION,
        "run_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input": {"path": str(args.input), "sha256": sha256_file(args.input), "encoding": encoding},
        "rules": {"path": str(args.rules), "sha256": sha256_file(args.rules)},
        "output": {"path": str(out_path), "sha256": sha256_file(out_path)},
        "quarantine": {"path": str(q_path), "sha256": sha256_file(q_path)},
        "flags": {"path": str(f_path), "sha256": sha256_file(f_path)},
        "rows_in": rows_in, "rows_out": rows_out, "rows_rejected": rows_rejected,
        "reject_rate": round(rate, 6), "max_reject_rate": args.max_reject_rate,
        "threshold_breached": breached,
        "classified_columns": sorted(rs.classified & set(header)),
        "policy": {"version": policy.version, "sha256": policy.sha256} if policy else None,
        "value_hash": hasher.method,
        "counts": {c: {r: dict(v) for r, v in rules.items()} for c, rules in sorted(counts.items())},
    }
    a_path.write_text(json.dumps(audit, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    flagged = sum(v.get("flagged", 0) for rules in counts.values() for v in rules.values())
    print(f"sanitize: {rows_in} rows in, {rows_out} out, {rows_rejected} rejected "
          f"({rate:.2%}), {flagged} flagged; input encoding {encoding}")
    print(f"          out {out_path}  quarantine {q_path}  flags {f_path}  audit {a_path}")
    if breached:
        print(f"FAIL      reject rate {rate:.2%} is above --max-reject-rate {args.max_reject_rate:.2%}")
        return 1
    return 0


def sql_cmd(args) -> int:
    try:
        cfg = json.loads(Path(args.rules).read_text(encoding="utf-8"))
        rs = Ruleset(cfg)
        from sql import get_dialect
        dialect = get_dialect(args.dialect)
    except (OSError, ValueError, ConfigError) as e:
        sys.stderr.write(f"sanitize: {e}\n")
        return 2
    columns = [c.strip() for c in args.columns.split(",") if c.strip()]
    if not columns:
        sys.stderr.write("sanitize: --columns is required for sql (the warehouse column list)\n")
        return 2
    try:
        text = dialect.select_sql(args.table, columns, rs, view=args.view)
    except ValueError as e:
        sys.stderr.write(f"sanitize: {e}\n")
        return 2
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"sanitize: wrote {args.out} ({args.dialect}; preview only, not executed)")
    else:
        sys.stdout.buffer.write(text.encode("utf-8"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Cleanse and normalise a CSV with a JSON rule set.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="cleanse a CSV")
    r.add_argument("--input", required=True)
    r.add_argument("--rules", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--quarantine")
    r.add_argument("--flags")
    r.add_argument("--audit")
    r.add_argument("--classes", help="column_classes.csv written by column-classify under --policy")
    r.add_argument("--policy", help="the client policy (data-classes); required with --classes")
    r.add_argument("--max-reject-rate", type=float, default=None, help="e.g. 0.05 for 5%%")
    s = sub.add_parser("sql", help="emit the same rules as warehouse SQL (preview only)")
    s.add_argument("--rules", required=True)
    s.add_argument("--dialect", required=True, choices=["postgres", "snowflake", "databricks"])
    s.add_argument("--table", required=True)
    s.add_argument("--columns", required=True)
    s.add_argument("--view", help="wrap as CREATE OR REPLACE VIEW <view> AS ...")
    s.add_argument("--out", help="write the SQL here instead of stdout")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return run(args) if args.cmd == "run" else sql_cmd(args)


if __name__ == "__main__":
    sys.exit(main())
