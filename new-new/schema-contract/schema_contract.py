#!/usr/bin/env python3
"""schema_contract.py - infer a file contract from a sample, verify new files against it, and check a
landing zone is complete before anything loads.

Answers "is this file the file we agreed on, and did every file we expect actually land?". Most
feed breaks are not bad data; they are a renamed column, a date that switched to dd/mm/yyyy, a
delimiter that became `;`, a decimal that grew a digit, or a file that never arrived and a load that
ran anyway on yesterday's. This catches each of those before load, with a decision per change:
breaking (exit 1, stop) or additive (warn, carry on).

Usage:
    python schema_contract.py infer    --csv <sample.csv> --out <name.contract.json> [--name <feed>]
                                       [--row-band-pct 50]
    python schema_contract.py verify   --contract <name.contract.json> --csv <new.csv>
                                       [--policy <policy.json>] [--out report.json] [--md report.md]
    python schema_contract.py manifest --config <manifest.json> [--date YYYY-MM-DD] [--dir <landing>]
                                       [--apply] [--out manifest_report.json]

Inputs:
    --csv        delimited text with a header row. Encoding and BOM are detected (UTF-8, UTF-8 BOM,
                 UTF-16 BOM, else cp1252); the delimiter is the most frequent of , ; | TAB in the
                 header line.
    --contract   the JSON written by `infer`, by aws/glue_to_contract.py or by
                 databricks/delta_to_contract.py. Edit it: it is the agreement, not a cache.
    --policy     {"<change kind>": "breaking" | "additive" | "ignore"}; overrides the contract's own
                 policy, which overrides the defaults below.
    --config     manifest config (copy schema-contract.example.json): landing folder, expected
                 files as globs with a {date} token, checksum and trailer rules, optional contract.

Change kinds (default policy):
    breaking: missing, renamed, widened, type_changed, format_changed, null_in_required,
              row_count_out_of_band, delimiter_changed, encoding_changed
    additive: new, narrowed, reordered, bom_changed

Outputs:
    infer        the contract JSON
    verify       one line per change on stdout; --out JSON and --md Markdown reports
    manifest     one line per expected file; --out JSON report. Bad files are moved to
                 <landing>/quarantine/<date>/ only with --apply. Nothing is ever deleted.

Exit codes: 0 clean (or additive changes only), 1 breaking change / missing or bad file,
2 bad input or config.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import difflib
import fnmatch
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

VERSION = "0.1.0"
DELIMITERS = [",", ";", "|", "\t"]
NULL_TOKENS = {"", "null", "none", "nan", "n/a"}
BOOL_TOKENS = {"true", "false", "yes", "no", "t", "f", "y", "n"}
NUM_RE = re.compile(r"^[+-]?(\d+)(?:\.(\d+))?$")
ISO_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?(Z|[+-]\d{2}:?\d{2})?$")
DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y", "%d.%m.%Y", "%d-%b-%Y"]
TS_FORMATS = ["iso8601", "%d/%m/%Y %H:%M:%S", "%m/%d/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M"]
CHAINS = [["int", "decimal", "str"], ["date", "timestamp", "str"], ["bool", "str"]]
DATE_TOKEN = re.compile(r"\{date(?::([^}]+))?\}")

DEFAULT_POLICY = {
    "missing": "breaking", "renamed": "breaking", "widened": "breaking", "type_changed": "breaking",
    "format_changed": "breaking", "null_in_required": "breaking", "row_count_out_of_band": "breaking",
    "delimiter_changed": "breaking", "encoding_changed": "breaking",
    "new": "additive", "narrowed": "additive", "reordered": "additive", "bom_changed": "additive",
}


class InputError(Exception):
    """Bad input or config: exit 2."""


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path, what: str):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except OSError as e:
        raise InputError(f"{what} {path} could not be read ({e}).")
    except ValueError as e:
        raise InputError(f"{what} {path} is not valid JSON ({e}).")


# ---------------------------------------------------------------------------------------------- file format

def detect_format(path: Path) -> dict:
    if not path.is_file():
        raise InputError(f"{path} not found.")
    with path.open("rb") as fh:
        head = fh.read(1 << 20)
    if head.startswith(b"\xef\xbb\xbf"):
        enc, bom, py = "utf-8", True, "utf-8-sig"
    elif head.startswith((b"\xff\xfe", b"\xfe\xff")):
        enc, bom, py = "utf-16", True, "utf-16"
    else:
        bom = False
        try:
            head.decode("utf-8")
            enc = py = "utf-8"
        except UnicodeDecodeError as e:
            # a multi-byte character cut by the 1 MiB read is still UTF-8
            enc = py = "utf-8" if e.start >= len(head) - 3 else "cp1252"
    with path.open(encoding=py, newline="") as fh:
        first = fh.readline()
    delimiter = max(DELIMITERS, key=first.count) if first.strip() and any(d in first for d in DELIMITERS) else ","
    return {"encoding": enc, "bom": bom, "delimiter": delimiter, "header": True, "quotechar": '"', "_py": py}


class TypeState:
    """Streaming type inference for one column."""

    def __init__(self):
        self.count = self.nulls = 0
        self.max_len = 0
        self.can_bool = self.can_num = self.can_int = True
        self.int_digits = self.scale = 0
        self.date_fmts = list(DATE_FORMATS)
        self.ts_fmts = list(TS_FORMATS)

    def add(self, raw) -> None:
        self.count += 1
        v = (raw or "").strip()
        if v.lower() in NULL_TOKENS:
            self.nulls += 1
            return
        self.max_len = max(self.max_len, len(v))
        if self.can_bool and v.lower() not in BOOL_TOKENS:
            self.can_bool = False
        if self.can_num:
            m = NUM_RE.match(v)
            if not m or (len(m.group(1)) > 1 and m.group(1).startswith("0")):   # 00123 is an identifier
                self.can_num = self.can_int = False
            else:
                self.int_digits = max(self.int_digits, len(m.group(1)))
                if m.group(2) is not None:
                    self.can_int = False
                    self.scale = max(self.scale, len(m.group(2)))
        if self.date_fmts:
            self.date_fmts = [f for f in self.date_fmts if _parses(v, f)]
        if self.ts_fmts:
            self.ts_fmts = [f for f in self.ts_fmts if _parses(v, f)]

    def column(self) -> dict:
        col = {"type": "str", "nullable": self.nulls > 0}
        if self.count == self.nulls:
            col["empty"] = True
        elif self.can_bool:
            col["type"] = "bool"
        elif self.can_int:
            col["type"] = "int"
        elif self.can_num:
            col.update(type="decimal", precision=self.int_digits + self.scale, scale=self.scale)
        elif self.date_fmts:
            col.update(type="date", format=self.date_fmts[0])
            if len(self.date_fmts) > 1:
                col["format_ambiguous"] = self.date_fmts
        elif self.ts_fmts:
            col.update(type="timestamp", format=self.ts_fmts[0])
            if len(self.ts_fmts) > 1:
                col["format_ambiguous"] = self.ts_fmts
        if col["type"] == "str":
            col["max_length"] = None
        col["sample_max_length"] = self.max_len
        return col


def _parses(v: str, fmt: str) -> bool:
    if fmt == "iso8601":
        return bool(ISO_TS_RE.match(v))
    if len(v) > 32 or not v[:1].isdigit():
        return False
    try:
        dt.datetime.strptime(v, fmt)
        return True
    except ValueError:
        return False


def scan(path: Path, fmt=None, skip_trailer=False):
    """Read a file once: (format, header, [TypeState], data rows). skip_trailer drops the last record."""
    fmt = fmt or detect_format(path)
    try:
        with path.open(encoding=fmt["_py"], newline="") as fh:
            reader = csv.reader(fh, delimiter=fmt["delimiter"], quotechar=fmt.get("quotechar") or '"')
            try:
                header = [h.strip() for h in next(reader)]
            except StopIteration:
                raise InputError(f"{path} is empty.")
            states = [TypeState() for _ in header]
            rows, held = 0, None
            for row in reader:
                if not any(c.strip() for c in row):
                    continue
                if skip_trailer:
                    row, held = held, row
                    if row is None:
                        continue
                rows += 1
                for i, st in enumerate(states):
                    st.add(row[i] if i < len(row) else "")
    except UnicodeDecodeError as e:
        raise InputError(f"{path} is not valid {fmt['encoding']} ({e.reason} at byte {e.start}).")
    return fmt, header, states, rows


# ---------------------------------------------------------------------------------------------- contract

def new_contract(name: str, columns: list, fmt=None, row_count=None, source=None, band_pct=50) -> dict:
    fmt = {k: v for k, v in (fmt or {"encoding": "utf-8", "bom": False, "delimiter": ",", "header": True,
                                     "quotechar": '"'}).items() if not k.startswith("_")}
    for i, c in enumerate(columns, 1):
        c.setdefault("position", i)
        c.setdefault("nullable", True)
    band = None
    if row_count is not None:
        band = {"sample": row_count, "min": int(row_count * (1 - band_pct / 100.0)),
                "max": int(row_count * (1 + band_pct / 100.0)) + 1}
    return {"contract_version": VERSION, "name": name, "created_at": now(), "source": source,
            "format": fmt, "row_count": band or {"sample": None, "min": None, "max": None},
            "columns": [{"name": c.pop("name"), **c} for c in columns], "policy": dict(DEFAULT_POLICY)}


def infer(path: Path, name=None, band_pct=50) -> dict:
    fmt, header, states, rows = scan(path)
    dup = sorted({h for h in header if header.count(h) > 1})
    if dup:
        raise InputError(f"{path}: duplicate header(s) {', '.join(dup)}.")
    cols = [{"name": h, **st.column()} for h, st in zip(header, states)]
    return new_contract(name or path.stem, cols, fmt, rows, {"kind": "csv", "file": path.name}, band_pct)


def _chain_rank(a: str, b: str):
    for chain in CHAINS:
        if a in chain and b in chain:
            return chain.index(a), chain.index(b)
    return None


def compare_column(c: dict, o: dict) -> list:
    """Changes between contract column c and observed column o, as (kind, expected, observed, detail)."""
    out = []
    if not o.get("empty"):
        ct, ot = c["type"], o["type"]
        if ct == ot:
            if ct == "decimal" and c.get("precision") is not None:
                c_int = c["precision"] - (c.get("scale") or 0)
                o_int = o["precision"] - o["scale"]
                if o_int > c_int or o["scale"] > (c.get("scale") or 0):
                    out.append(("widened", f"decimal({c['precision']},{c.get('scale') or 0})",
                                f"decimal({o['precision']},{o['scale']})", "needs more digits than the contract"))
            elif ct in ("date", "timestamp") and c.get("format") and c["format"] not in \
                    ([o["format"]] + o.get("format_ambiguous", [])):
                out.append(("format_changed", c["format"], o["format"], f"{ct} format"))
        else:
            rank = _chain_rank(ct, ot)
            if rank is None:
                out.append(("type_changed", ct, ot, "incompatible types"))
            elif rank[1] > rank[0]:
                out.append(("widened", ct, ot, "values no longer fit the contract type"))
            elif ct != "str":
                out.append(("narrowed", ct, ot, "every value fits a narrower type"))
        if c.get("max_length") and o.get("sample_max_length", 0) > c["max_length"]:
            out.append(("widened", f"max_length {c['max_length']}", f"{o['sample_max_length']}", "value too long"))
    if not c.get("nullable", True) and o.get("nulls"):
        out.append(("null_in_required", "not null", f"{o['nulls']} null(s)", "required column has nulls"))
    return out


def verify(contract: dict, path: Path, policy_override=None, skip_trailer=False) -> list:
    policy = dict(DEFAULT_POLICY)
    policy.update(contract.get("policy") or {})
    policy.update(policy_override or {})
    expect_fmt = contract.get("format") or {}
    fmt, header, states, rows = scan(path, skip_trailer=skip_trailer)
    findings = []

    def add(kind, column, expected, observed, detail=""):
        findings.append({"kind": kind, "column": column, "expected": expected, "observed": observed,
                         "detail": detail, "severity": policy.get(kind, "breaking")})

    for key, kind in (("delimiter", "delimiter_changed"), ("encoding", "encoding_changed"), ("bom", "bom_changed")):
        if key in expect_fmt and expect_fmt[key] != fmt[key]:
            add(kind, "", expect_fmt[key], fmt[key])
    observed = {}
    for h, st in zip(header, states):
        col = st.column()
        col["nulls"] = st.nulls
        observed[h] = col
    ccols = {c["name"]: c for c in contract["columns"]}
    cpos = {c["name"]: i for i, c in enumerate(contract["columns"])}
    fpos = {h: i for i, h in enumerate(header)}
    missing = [n for n in ccols if n not in observed]
    extra = [h for h in header if h not in ccols]

    # pair renames: highest name similarity first, a same-position pair gets a nudge
    scored = []
    for m in missing:
        for n in extra:
            sim = difflib.SequenceMatcher(None, m.lower(), n.lower()).ratio()
            same_pos = cpos[m] == fpos[n]
            if sim >= 0.6 or (same_pos and ccols[m]["type"] == observed[n]["type"]):
                scored.append((sim + (0.2 if same_pos else 0), sim, m, n))
    pairs = {}
    for _, sim, m, n in sorted(scored, key=lambda t: (-t[0], t[2], t[3])):
        if m not in pairs and n not in pairs.values():
            pairs[m] = n
            add("renamed", m, m, n, f"similarity {sim:.2f}" + (", same position" if cpos[m] == fpos[n] else ""))
    for m in missing:
        if m not in pairs:
            add("missing", m, "present", "absent")
    for n in extra:
        if n not in pairs.values():
            add("new", n, "absent", observed[n]["type"])
    matched = [(c, c) for c in ccols if c in observed] + list(pairs.items())
    for cname, fname in matched:
        for kind, exp, obs, detail in compare_column(ccols[cname], observed[fname]):
            add(kind, fname, exp, obs, detail)
    common = [c for c in ccols if c in observed]
    if common != sorted(common, key=lambda c: fpos[c]):
        add("reordered", "", ", ".join(common), ", ".join(sorted(common, key=lambda c: fpos[c])))
    band = contract.get("row_count") or {}
    lo, hi = band.get("min"), band.get("max")
    if (lo is not None and rows < lo) or (hi is not None and rows > hi):
        add("row_count_out_of_band", "", f"{lo}..{hi}", rows)
    return findings


def verify_md(findings: list, contract_path, csv_path) -> str:
    lines = ["# Schema contract check", "", f"Contract `{contract_path}`, file `{csv_path}`.", ""]
    if not findings:
        return "\n".join(lines + ["No changes.", ""])
    lines += ["| severity | kind | column | expected | observed | detail |", "|---|---|---|---|---|---|"]
    for f in findings:
        lines.append("| " + " | ".join(str(f[k]).replace("|", "\\|") for k in
                                        ("severity", "kind", "column", "expected", "observed", "detail")) + " |")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------- manifest

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def expand_glob(pattern: str, day: dt.date, default_fmt: str) -> str:
    return DATE_TOKEN.sub(lambda m: day.strftime(m.group(1) or default_fmt), pattern)


def last_line(path: Path, encoding: str) -> str:
    with path.open(encoding=encoding, newline="") as fh:
        last = ""
        for line in fh:
            if line.strip():
                last = line.strip()
    return last


def check_file(path: Path, spec: dict, sums: dict, base: Path) -> list:
    problems = []
    if path.stat().st_size == 0:
        return ["zero-byte file"]
    mode = spec.get("checksum", "none")
    if mode == "sha256_sidecar":
        side = path.with_name(path.name + ".sha256")
        if not side.is_file():
            problems.append(f"checksum sidecar {side.name} missing")
        else:
            tokens = side.read_text(encoding="utf-8-sig").split()
            if not tokens or tokens[0].lower() != sha256_file(path):
                problems.append("checksum mismatch (sidecar)")
    elif mode == "sums_file":
        want = sums.get(path.name)
        if want is None:
            problems.append("not listed in the sums file")
        elif want != sha256_file(path):
            problems.append("checksum mismatch (sums file)")
    fmt = None
    if spec.get("trailer_regex"):
        fmt = detect_format(path)
        m = re.match(spec["trailer_regex"], last_line(path, fmt["_py"]))
        if not m:
            problems.append("trailer row missing or not in the expected form")
        else:
            with path.open(encoding=fmt["_py"], newline="") as fh:
                records = sum(1 for r in csv.reader(fh, delimiter=fmt["delimiter"]) if any(c.strip() for c in r))
            data_rows = records - int(spec.get("header_rows", 1)) - 1
            if int(m.group(1)) != data_rows:
                problems.append(f"trailer says {m.group(1)} rows, file has {data_rows}")
    if spec.get("contract") and not problems:
        cpath = Path(spec["contract"])
        cpath = cpath if cpath.is_absolute() else base / cpath
        try:
            breaking = [f for f in verify(load_json(cpath, "contract"), path,
                                                     skip_trailer=bool(spec.get("trailer_regex"))) if f["severity"] == "breaking"]
        except InputError as e:
            breaking = [{"kind": "unreadable", "column": str(e)}]
        problems += [f"contract: {f['kind']} {f['column']}".rstrip() for f in breaking]
    return problems


def manifest(cfg: dict, base: Path, landing: Path, day: dt.date, apply: bool) -> dict:
    if not landing.is_dir():
        raise InputError(f"landing folder {landing} not found.")
    default_fmt = cfg.get("date_format", "%Y%m%d")
    quarantine = landing / cfg.get("quarantine_dir", "quarantine") / day.strftime(default_fmt)
    sums = {}
    if cfg.get("sums_file"):
        sums_path = landing / expand_glob(cfg["sums_file"], day, default_fmt)
        if sums_path.is_file():
            for line in sums_path.read_text(encoding="utf-8-sig").splitlines():
                parts = line.split()
                if len(parts) >= 2:
                    sums[parts[-1].lstrip("*")] = parts[0].lower()
    present = sorted(p for p in landing.iterdir() if p.is_file())
    claimed, results, actions = set(), [], []
    for spec in cfg.get("files", []):
        if not spec.get("name") or not spec.get("glob"):
            raise InputError("every manifest entry needs name and glob.")
        pattern = expand_glob(spec["glob"], day, default_fmt)
        matches = [p for p in present if fnmatch.fnmatch(p.name, pattern) and not p.name.endswith(".sha256")]
        claimed.update(p.name for p in matches)
        claimed.update(p.name + ".sha256" for p in matches)
        entry = {"name": spec["name"], "pattern": pattern, "files": [], "status": "ok"}
        lo, hi = int(spec.get("min_count", 1)), spec.get("max_count")
        if len(matches) < lo:
            entry["status"] = "missing"
            entry["detail"] = f"expected at least {lo}, found {len(matches)}"
        elif hi is not None and len(matches) > int(hi):
            entry["status"] = "bad"
            entry["detail"] = f"expected at most {hi}, found {len(matches)}"
        for p in matches:
            problems = check_file(p, spec, sums, base)
            entry["files"].append({"file": p.name, "bytes": p.stat().st_size, "problems": problems})
            if problems:
                entry["status"] = "bad" if entry["status"] == "ok" else entry["status"]
                for f in [p, p.with_name(p.name + ".sha256")]:
                    if f.is_file():
                        dest = quarantine / f.name
                        n = 1
                        while dest.exists():
                            dest = quarantine / f"{f.stem}.{n}{f.suffix}"
                            n += 1
                        actions.append({"move": f.name, "to": str(dest.relative_to(landing)), "applied": apply})
                        if apply:
                            quarantine.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(f), str(dest))
        results.append(entry)
    if sums:
        claimed.add(expand_glob(cfg["sums_file"], day, default_fmt))
    unexpected = [p.name for p in present if p.name not in claimed] if cfg.get("flag_unexpected", True) else []
    return {"date": day.isoformat(), "landing": str(landing), "generated_at": now(), "expected": results,
            "unexpected": unexpected, "quarantine": actions}


# ---------------------------------------------------------------------------------------------- cli

def write(path, text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def cmd_infer(a) -> int:
    contract = infer(Path(a.csv), a.name, a.row_band_pct)
    write(a.out, json.dumps(contract, indent=1) + "\n")
    for c in contract["columns"]:
        extra = c.get("format") or (f"({c['precision']},{c['scale']})" if c["type"] == "decimal" else "")
        print(f"  {c['position']:3d} {c['name']:30s} {c['type']}{extra and ' ' + str(extra)}"
              f"{'' if c['nullable'] else '  NOT NULL'}{'  (ambiguous format)' if c.get('format_ambiguous') else ''}")
    print(f"wrote {a.out}: {len(contract['columns'])} columns, {contract['row_count']['sample']} sample rows, "
          f"delimiter {contract['format']['delimiter']!r}, {contract['format']['encoding']}"
          f"{' with BOM' if contract['format']['bom'] else ''}")
    return 0


def cmd_verify(a) -> int:
    contract = load_json(a.contract, "contract")
    if not isinstance(contract.get("columns"), list):
        raise InputError("contract needs a \"columns\" list.")
    override = load_json(a.policy, "policy") if a.policy else None
    findings = verify(contract, Path(a.csv), override)
    if a.out:
        write(a.out, json.dumps({"contract": a.contract, "file": a.csv, "generated_at": now(),
                                 "findings": findings}, indent=1) + "\n")
    if a.md:
        write(a.md, verify_md(findings, a.contract, a.csv))
    for f in findings:
        if f["severity"] != "ignore":
            print(f"{f['severity'].upper():9s} {f['kind']:22s} {f['column']}  {f['expected']} -> {f['observed']}"
                  f"  {f['detail']}".rstrip())
    breaking = sum(1 for f in findings if f["severity"] == "breaking")
    additive = sum(1 for f in findings if f["severity"] == "additive")
    print(f"RESULT: {breaking} breaking, {additive} additive")
    return 1 if breaking else 0


def cmd_manifest(a) -> int:
    cfg_path = Path(a.config)
    cfg = load_json(cfg_path, "manifest config")
    base = cfg_path.resolve().parent
    landing = Path(a.dir or cfg.get("landing_dir") or "")
    landing = landing if landing.is_absolute() else base / landing
    try:
        day = dt.date.fromisoformat(a.date) if a.date else dt.datetime.now(dt.timezone.utc).date()
    except ValueError:
        raise InputError("--date must be YYYY-MM-DD.")
    report = manifest(cfg, base, landing, day, a.apply)
    if a.out:
        write(a.out, json.dumps(report, indent=1) + "\n")
    for e in report["expected"]:
        print(f"{e['status'].upper():8s} {e['name']:20s} {e['pattern']}  {e.get('detail', '')}".rstrip())
        for f in e["files"]:
            for prob in f["problems"]:
                print(f"         {f['file']}: {prob}")
    for name in report["unexpected"]:
        print(f"UNEXPECTED {name}")
    for act in report["quarantine"]:
        print(f"{'MOVED' if act['applied'] else 'WOULD MOVE'} {act['move']} -> {act['to']}")
    if report["quarantine"] and not a.apply:
        print("preview only: re-run with --apply to quarantine")
    bad = [e for e in report["expected"] if e["status"] != "ok"]
    print(f"RESULT: {len(bad)} of {len(report['expected'])} expected feed(s) missing or bad")
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("infer")
    i.add_argument("--csv", required=True)
    i.add_argument("--out", required=True)
    i.add_argument("--name")
    i.add_argument("--row-band-pct", type=float, default=50)
    v = sub.add_parser("verify")
    v.add_argument("--contract", required=True)
    v.add_argument("--csv", required=True)
    v.add_argument("--policy")
    v.add_argument("--out")
    v.add_argument("--md")
    m = sub.add_parser("manifest")
    m.add_argument("--config", required=True)
    m.add_argument("--date")
    m.add_argument("--dir")
    m.add_argument("--apply", action="store_true")
    m.add_argument("--out")
    a = ap.parse_args(argv)
    try:
        return {"infer": cmd_infer, "verify": cmd_verify, "manifest": cmd_manifest}[a.cmd](a)
    except InputError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
