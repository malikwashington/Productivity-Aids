#!/usr/bin/env python3
"""column_classify.py - tag catalog columns with data classes, then check the DDL actually gates them.

Answers "which columns in this catalog hold personal or restricted data, and is each one actually
protected where it is defined?". Classifying is the easy half and on its own proves nothing: a
spreadsheet saying `email` is a person identifier does not stop `email` being returned to everyone.
So this reads the deployed DDL too and reports, per column, whether a masking or entitlement gate
really wraps it.

Two findings matter and point opposite ways:
    unmasked              classified sensitive, no gate found in the DDL   -> a hole
    no_ddl                classified sensitive, its object has no DDL       -> unproven; fails
                                                                             --fail-on like unmasked
    gated_not_classified  gated in the DDL, no class in the catalog        -> over-masking, or a
                                                                             class nobody wrote down

This is about columns in a catalog, not secrets in text: for keys and tokens in files being written,
use Gates and Hooks/secrets-scan/secrets_scan.py.

Usage:
    python column_classify.py --columns <columns.csv> --ddl-dir <dir> [--config column-classify.json]
                              [--out <column_classes.csv>] [--fail-on high|medium|any|never]

Inputs:
    --columns    UTF-8 CSV with headers; by default the columns `table`, `column`, `definition`
                 (rename via the config's object_column / name_column / definition_column).
                 Lineage/catalog-harvest/harvest_*_catalog.py and the STTM extractor both emit one.
    --ddl-dir    one .sql per object, named "<object>.sql" (the file stem is the object id), as
                 harvested by catalog-harvest or Investigation Tools/evidence-fetchers. Without it
                 the run is refused (exit 2, "no DDL read; cannot check gates"): a pass with no gate check proves nothing.
    --config     classes, their patterns and severity, the gate patterns, and the allowlist
                 (copy column-classify.example.json). Without one, built-in defaults are used.

Outputs:
    --out        column_classes.csv: object, column, data_classes, severity, matched_on, gated,
                 gate, finding, definition
    stdout       a per-class and per-finding summary, then the unmasked columns in full

Exit codes: 0 nothing at or above --fail-on (default high), 1 findings at that level, 2 bad input (including no DDL read).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3}

DEFAULT_CONFIG = {
    "object_column": "table",
    "name_column": "column",
    "definition_column": "definition",
    "gate_patterns": [
        r"may_see\s*\(", r"\bmask\w*\s*\(", r"redact\w*\s*\(", r"is_account_group_member\s*\(",
        r"is_member\s*\(", r"current_user\s*\(", r"has_role\s*\(", r"session_user\s*\(",
    ],
    "allowlist": [],
    "classes": [
        {
            "name": "credential",
            "severity": "high",
            "name_patterns": ["password", "passwd", "pwd", "secret", "api_key", "apikey",
                              "access_token", "refresh_token", "private_key", "client_secret"],
            "definition_patterns": ["password", "api key", "access token", "private key"],
        },
        {
            "name": "person_identifier",
            "severity": "high",
            "name_patterns": ["email", "e_mail", "email_id", "email_address", "ssn",
                              "social_security", "national_id", "passport", "first_name",
                              "last_name", "full_name", "given_name", "family_name", "surname",
                              "person_name", "worker_name", "employee_name", "user_name",
                              "phone", "mobile", "telephone", "home_address", "street_address",
                              "postal_code", "zip_code", "mail_stop", "employee_id", "worker_id",
                              "personnel_number", "date_of_birth", "dob", "birth_date"],
            "definition_patterns": ["email address", "person's name", "home address",
                                    "date of birth", "social security"],
        },
        {
            "name": "person_attribute",
            "severity": "medium",
            "name_patterns": ["gender", "ethnicity", "race", "nationality", "marital_status",
                              "disability", "religion", "veteran_status", "age"],
            "definition_patterns": ["gender of", "ethnicity", "marital status"],
        },
        {
            "name": "financial",
            "severity": "medium",
            "name_patterns": ["salary", "compensation", "bonus", "pay_rate", "hourly_rate",
                              "bank_account", "iban", "swift", "credit_card", "card_number",
                              "tax_id", "vat_number"],
            "definition_patterns": ["annual salary", "bank account", "credit card"],
        },
        {
            # The "special category" data that privacy regulation singles out, whatever the sector.
            "name": "special_category",
            "severity": "high",
            "name_patterns": ["health_condition", "health_status", "medical_record", "biometric",
                              "fingerprint", "genetic", "criminal_record", "conviction",
                              "trade_union", "political_affiliation", "sexual_orientation"],
            "definition_patterns": ["health condition", "medical record", "biometric",
                                    "criminal conviction", "trade union membership"],
        },
    ],
}


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")


def load_config(path) -> dict:
    if path is None:
        return json.loads(json.dumps(DEFAULT_CONFIG))
    path = Path(path)
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except OSError as e:
        raise SystemExit(f"config {path} could not be read ({e}).")
    except ValueError as e:
        raise SystemExit(f"config {path} is not valid JSON ({e}).")
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    merged.update(cfg)
    if not merged.get("classes"):
        raise SystemExit("the config has no \"classes\".")
    for item in merged["classes"]:
        if not item.get("name"):
            raise SystemExit("every class needs a \"name\".")
        if item.get("severity", "medium") not in SEVERITY_RANK:
            raise SystemExit(f"class {item['name']}: severity must be low, medium or high.")
    return merged


def build_matchers(cfg: dict) -> list:
    out = []
    for item in cfg["classes"]:
        names = [re.compile(rf"(^|_){re.escape(norm(p))}(_|$)")
                 for p in item.get("name_patterns") or []]
        defs = [re.compile(re.escape(str(p)), re.IGNORECASE)
                for p in item.get("definition_patterns") or []]
        out.append({"name": item["name"], "severity": item.get("severity", "medium"),
                    "names": names, "defs": defs,
                    "raw_names": [norm(p) for p in item.get("name_patterns") or []]})
    return out


def classify(column: str, definition: str, matchers: list) -> tuple:
    key = norm(column)
    classes, matched = [], []
    for matcher in matchers:
        for pattern, raw in zip(matcher["names"], matcher["raw_names"]):
            if pattern.search(key):
                classes.append(matcher["name"])
                matched.append(f"name:{raw}")
                break
        else:
            for pattern in matcher["defs"]:
                if definition and pattern.search(definition):
                    classes.append(matcher["name"])
                    matched.append(f"definition:{pattern.pattern.lower()}")
                    break
    return classes, matched


def gate_windows(ddl: str, patterns: list) -> list:
    """For each gate call in the DDL, the text it plausibly guards: up to the next top-level comma."""
    windows = []
    for pattern in patterns:
        for match in re.finditer(pattern, ddl, re.IGNORECASE):
            depth, end = 0, len(ddl)
            for i in range(match.start(), min(len(ddl), match.start() + 2000)):
                ch = ddl[i]
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth < 0:
                        end = i
                        break
                elif ch == "," and depth <= 0:
                    end = i
                    break
            windows.append((match.group(0).strip(), ddl[match.start():end]))
    return windows


def is_gated(column: str, windows: list) -> str | None:
    pattern = re.compile(rf"(^|[^A-Za-z0-9_]){re.escape(column)}([^A-Za-z0-9_]|$)", re.IGNORECASE)
    for gate, text in windows:
        if pattern.search(text):
            return gate
    return None


def read_ddl(ddl_dir: Path) -> dict:
    out = {}
    for path in sorted(ddl_dir.rglob("*.sql")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if text.strip():                       # an empty file is no DDL
            out[path.stem.lower()] = text
    return out


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--columns", required=True, help="catalog columns CSV")
    ap.add_argument("--ddl-dir", help="folder of <object>.sql files, to verify the gates")
    ap.add_argument("--config", help="classes and gate patterns (default: built in)")
    ap.add_argument("--out", default="column_classes.csv")
    ap.add_argument("--fail-on", choices=("high", "medium", "any", "never"), default="high")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    matchers = build_matchers(cfg)
    allow = {norm(a).replace("_", ".") for a in cfg.get("allowlist") or []}
    allow |= {str(a).strip().lower() for a in cfg.get("allowlist") or []}

    path = Path(args.columns)
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = [dict(r) for r in csv.DictReader(fh)]
    except OSError as e:
        raise SystemExit(f"--columns {path} could not be read ({e}).")
    if not rows:
        raise SystemExit(f"--columns {path} has no rows.")
    obj_col, name_col = cfg["object_column"], cfg["name_column"]
    def_col = cfg.get("definition_column")
    for required in (obj_col, name_col):
        if required not in rows[0]:
            raise SystemExit(f"--columns {path} has no \"{required}\" header "
                             f"(it has: {', '.join(rows[0])}).")

    ddl = {}
    if args.ddl_dir:
        ddl_dir = Path(args.ddl_dir)
        if not ddl_dir.is_dir():
            print(f"--ddl-dir {ddl_dir} is not a folder; no DDL read, cannot check gates.", file=sys.stderr)
            return 2
        ddl = read_ddl(ddl_dir)
    if not ddl:
        print("no DDL read; cannot check gates. Give --ddl-dir a folder of <object>.sql files.",
              file=sys.stderr)
        return 2
    windows_cache: dict = {}

    out_rows, by_class, by_finding = [], {}, {}
    seen_gated = set()
    for row in rows:
        object_id = str(row.get(obj_col, "")).strip()
        column = str(row.get(name_col, "")).strip()
        if not object_id or not column:
            continue
        definition = str(row.get(def_col, "") or "") if def_col else ""
        classes, matched = classify(column, definition, matchers)
        severity = max((m["severity"] for m in matchers if m["name"] in classes),
                       key=lambda s: SEVERITY_RANK[s], default="")

        key = object_id.lower()
        if key not in windows_cache:
            windows_cache[key] = gate_windows(ddl[key], cfg["gate_patterns"]) if key in ddl else None
        windows = windows_cache[key]
        gate = is_gated(column, windows) if windows else None
        if gate:
            seen_gated.add((object_id, column))

        if f"{object_id}.{column}".lower() in allow or column.lower() in allow:
            finding = "allowlisted"
        elif classes and windows is None:
            finding = "no_ddl"
        elif classes and gate:
            finding = "gated"
        elif classes:
            finding = "unmasked"
        elif gate:
            finding = "gated_not_classified"
        else:
            finding = ""

        for name in classes:
            by_class[name] = by_class.get(name, 0) + 1
        if finding:
            by_finding[finding] = by_finding.get(finding, 0) + 1
        out_rows.append({
            "object": object_id, "column": column,
            "data_classes": ";".join(classes), "severity": severity,
            "matched_on": ";".join(matched),
            "gated": "true" if gate else ("" if windows is None else "false"),
            "gate": gate or "", "finding": finding,
            "definition": definition,
        })

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(out_rows[0]) if out_rows else
                                ["object", "column", "data_classes", "severity", "matched_on",
                                 "gated", "gate", "finding", "definition"])
        writer.writeheader()
        writer.writerows(out_rows)

    print(f"{len(out_rows)} column(s) in {len({r['object'] for r in out_rows})} object(s)"
          f" -> {out_path}\n")
    if by_class:
        print("data classes")
        for name, count in sorted(by_class.items(), key=lambda kv: -kv[1]):
            severity = next(m["severity"] for m in matchers if m["name"] == name)
            print(f"  {name:<22} {count:>6}  ({severity})")
    else:
        print("data classes: none matched")
    print("\nfindings")
    for name in ("unmasked", "no_ddl", "gated", "gated_not_classified", "allowlisted"):
        if by_finding.get(name):
            print(f"  {name:<22} {by_finding[name]:>6}")

    holes = [r for r in out_rows if r["finding"] == "unmasked"]
    if holes:
        print(f"\nunmasked sensitive columns ({len(holes)}) - classified, but no gate in the DDL:")
        for row in sorted(holes, key=lambda r: (-SEVERITY_RANK.get(r["severity"], 0),
                                                r["object"], r["column"])):
            print(f"  [{row['severity']:<6}] {row['object']}.{row['column']}"
                  f"  ({row['data_classes']}; matched {row['matched_on']})")
    unchecked = [r for r in out_rows if r["finding"] == "no_ddl"]
    if unchecked:
        print(f"\nclassified columns with no DDL to check ({len(unchecked)}) - a gate that cannot be "
              f"checked is not proven:")
        for row in sorted(unchecked, key=lambda r: (-SEVERITY_RANK.get(r["severity"], 0),
                                                    r["object"], r["column"]))[:40]:
            print(f"  [{row['severity']:<6}] {row['object']}.{row['column']}")
    over = [r for r in out_rows if r["finding"] == "gated_not_classified"]
    if over:
        print(f"\ngated but unclassified ({len(over)}) - over-masking, or a class nobody wrote down:")
        for row in sorted(over, key=lambda r: (r["object"], r["column"]))[:40]:
            print(f"  {row['object']}.{row['column']}  (gate: {row['gate']})")
        if len(over) > 40:
            print(f"  ... and {len(over) - 40} more (see {out_path})")

    if args.fail_on == "never":
        return 0
    floor = {"high": 3, "medium": 2, "any": 1}[args.fail_on]
    failing = [r for r in holes + unchecked if SEVERITY_RANK.get(r["severity"], 0) >= floor]
    if failing:
        print(f"\n{len(failing)} unmasked or unchecked column(s) at or above {args.fail_on}.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
