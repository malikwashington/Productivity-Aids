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
use the secrets-scan module.

Usage:
    python column_classify.py --columns <columns.csv> --ddl-dir <dir> --config column-classify.json
                              [--out <column_classes.csv>] [--fail-on high|medium|any|never]

Inputs:
    --columns    UTF-8 CSV with headers; by default the columns `table`, `column`, `definition`
                 (rename via the config's object_column / name_column / definition_column).
                 the catalog-harvest module's harvest_*_catalog.py and the STTM extractor both emit one.
    --ddl-dir    one .sql per object, named "<object>.sql" (the file stem is the object id), as
                 harvested by catalog-harvest or the evidence-fetchers module. Without it
                 the run is refused (exit 2, "no DDL read; cannot check gates"): a pass with no gate check proves nothing.
    --config     the policy path (required), classes, their patterns and severity, the gate patterns,
                 and per-column `columns` extends/overrides (copy column-classify.example.json).
                 The default classes and gate patterns are built in; `policy` has no default.

Outputs:
    --out        column_classes.csv: object, column, data_classes, extends, overrides, severity,
                 matched_on, gated, gate, finding, definition, policy_version, policy_sha256.
                 This tool owns the file: `load_classes` is its only reader, and `require_policy`
                 refuses a file written under a different policy.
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
from typing import NamedTuple, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _kitpath import resolve as _resolve  # noqa: E402

sys.path.insert(0, str(_resolve("column-actions", start=HERE)))
sys.path.insert(0, str(_resolve("data-classes", start=HERE)))
from column_actions.actions import ActionError, normalise  # noqa: E402
from column_actions.resolve import Override, Resolution, resolve  # noqa: E402
from data_classes.policy import (DESTINATIONS, Policy, PolicyError, load_policy, rule_for_unclassified,  # noqa: E402
                                 rules_for, validate_decision)

CSV_FIELDS = ["object", "column", "data_classes", "extends", "overrides", "severity", "matched_on",
              "gated", "gate", "finding", "definition", "policy_version", "policy_sha256"]
POLICY_FIELDS = ("extends", "overrides", "policy_version", "policy_sha256")


class ClassifyError(ValueError):
    """A bad config, or a column_classes.csv that cannot be used. A CLI exits 2."""

SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3}

DEFAULT_CONFIG = {
    "object_column": "table",
    "name_column": "column",
    "definition_column": "definition",
    "gate_patterns": [
        r"may_see\s*\(", r"\bmask\w*\s*\(", r"redact\w*\s*\(", r"is_account_group_member\s*\(",
        r"is_member\s*\(", r"current_user\s*\(", r"has_role\s*\(", r"session_user\s*\(",
    ],
    "columns": {},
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


def _override(where: str, spec) -> Override:
    if not isinstance(spec, dict):
        raise ClassifyError(f"{where}: an override is an object with destination, action, reason and decision")
    dest = spec.get("destination")
    if dest not in DESTINATIONS:
        raise ClassifyError(f"{where}: destination {dest!r} is not one of {', '.join(DESTINATIONS)}")
    reason = spec.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise ClassifyError(f"{where}: an override needs a reason")
    try:
        decision = validate_decision(where, spec.get("decision"))
    except PolicyError as exc:
        raise ClassifyError(str(exc)) from exc
    try:
        action = normalise(spec.get("action"), where=where)
    except ActionError as exc:
        raise ClassifyError(str(exc)) from exc
    return Override(dest, action, reason.strip(), decision)


def _columns(cfg_columns) -> dict:
    """`{"<object>.<column>" (lower case): (extends, overrides)}`, checked."""
    if not isinstance(cfg_columns, dict):
        raise ClassifyError('"columns" must be an object keyed "<object>.<column>"')
    out = {}
    for key, body in cfg_columns.items():
        where = f"columns.{key}"
        if not isinstance(body, dict):
            raise ClassifyError(f"{where}: must be an object with extends and overrides")
        extends = body.get("extends", [])
        if not isinstance(extends, list) or not all(isinstance(e, str) and e.strip() for e in extends):
            raise ClassifyError(f"{where}.extends must be a list of class names")
        raw = body.get("overrides", [])
        if not isinstance(raw, list):
            raise ClassifyError(f"{where}.overrides must be a list")
        out[str(key).strip().lower()] = (tuple(extends), tuple(_override(f"{where}.overrides", o) for o in raw))
    return out


def load_config(path) -> dict:
    if path is None:
        raise ClassifyError('--config is required: it names the "policy" file')
    path = Path(path)
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except OSError as e:
        raise ClassifyError(f"config {path} could not be read ({e}).")
    except ValueError as e:
        raise ClassifyError(f"config {path} is not valid JSON ({e}).")
    if not isinstance(cfg, dict):
        raise ClassifyError(f"config {path} must be a JSON object.")
    if "allowlist" in cfg:
        raise ClassifyError("allowlist is now a supersede override with a reason: columns.<name>.overrides")
    if not isinstance(cfg.get("policy"), str) or not cfg["policy"].strip():
        raise ClassifyError('the config needs "policy": the path of the client policy file.')
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    merged.update(cfg)
    if not merged.get("classes"):
        raise ClassifyError("the config has no \"classes\".")
    for item in merged["classes"]:
        if not item.get("name"):
            raise ClassifyError("every class needs a \"name\".")
        if item.get("severity", "medium") not in SEVERITY_RANK:
            raise ClassifyError(f"class {item['name']}: severity must be low, medium or high.")
    policy_path = Path(merged["policy"])
    if not policy_path.is_absolute():
        policy_path = path.parent / policy_path
    try:
        merged["_policy"] = load_policy(policy_path)
    except PolicyError as exc:
        raise ClassifyError(str(exc)) from exc
    merged["_columns"] = _columns(merged["columns"])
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


class Classification(NamedTuple):
    object: str
    column: str
    classes: Tuple[str, ...]
    overrides: Tuple[Override, ...]
    finding: str


_QUOTES = (('"', '"'), ('`', '`'), ('[', ']'))


def fold(name) -> str:
    """The key a column or object part is matched on: stripped, one layer of quoting removed,
    casefolded. `Email`, `"EMAIL"` and `[email]` are one column."""
    s = str(name or "").strip()
    if len(s) >= 2 and (s[0], s[-1]) in _QUOTES:
        s = s[1:-1].strip()
    return s.casefold()


def object_key(obj) -> str:
    """The folded last dotted part of an object: `cat.sales.Orders` and `ORDERS` are one table."""
    return fold(str(obj or "").strip().split(".")[-1])


def _object_fold(obj) -> str:
    return ".".join(fold(p) for p in str(obj or "").strip().split("."))


class Classifications(NamedTuple):
    policy_version: str
    policy_sha256: str
    rows: Tuple[Classification, ...]

    def rows_for(self, column, object=None) -> Tuple[Classification, ...]:
        """The rows that classify `column`, matched case-insensitively (see fold). With `object`,
        only rows whose object's last part matches its last part.

        Two rows naming the same object and column in different case, with different classes or
        overrides, raise ClassifyError: which one applies would otherwise depend on the input's case.
        """
        key = fold(column)
        want = None if object is None else object_key(object)
        hits = tuple(r for r in self.rows
                     if fold(r.column) == key and (want is None or object_key(r.object) == want))
        seen = {}
        for r in hits:
            first = seen.setdefault((_object_fold(r.object), key), r)
            if ((first.object, first.column) != (r.object, r.column)
                    and (first.classes, first.overrides) != (r.classes, r.overrides)):
                raise ClassifyError(f"{first.object}.{first.column} and {r.object}.{r.column} differ only in "
                                    f"case but have different classes or overrides; make them agree or "
                                    f"remove one.")
        return hits


def _split_classes(row: dict) -> Tuple[str, ...]:
    """The classes of one row. Nothing is filtered out: a blank entry inside a list stays a class
    named "", which the policy does not define, so resolving it fails closed. A wholly blank cell is
    "no pattern matched"; if the row nevertheless carries a severity or a match, the cell was damaged
    and it counts as one blank class too."""
    cell = row["data_classes"]
    if cell != "":
        return tuple(cell.split(";"))
    if row["severity"] or row["matched_on"]:
        return ("",)
    return ()


def load_classes(path, object: Optional[str] = None) -> Classifications:
    """Read a column_classes.csv. Every row comes back, superseded ones included.

    With `object`, only rows whose object equals it or ends with `.<object>`. A file without the
    policy columns (written before they existed) or with no rows raises ClassifyError.
    """
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            header = reader.fieldnames or []
            rows = [dict(r) for r in reader]
    except OSError as exc:
        raise ClassifyError(f"{path} could not be read ({exc}).") from exc
    missing = [f for f in CSV_FIELDS if f not in header]
    if missing:
        raise ClassifyError(f"{path} is in the old shape: no {', '.join(missing)} column; "
                            f"re-run column-classify with a policy to write it again.")
    if not rows:
        raise ClassifyError(f"{path} has no rows, so the policy it was written under is unknown.")
    versions = {(r["policy_version"], r["policy_sha256"]) for r in rows}
    if len(versions) != 1:
        raise ClassifyError(f"{path} mixes policies: {', '.join(sorted(h for _, h in versions))}.")
    version, sha = versions.pop()
    if not sha:
        raise ClassifyError(f"{path} has a blank policy_sha256; re-run column-classify with a policy.")
    wanted = None if object is None else object.strip().lower()
    out = []
    for r in rows:
        name = r["object"]
        if wanted is not None and name.lower() != wanted and not name.lower().endswith("." + wanted):
            continue
        try:
            raw = json.loads(r["overrides"] or "[]")
        except ValueError as exc:
            raise ClassifyError(f"{path}: overrides of {name}.{r['column']} is not JSON ({exc}).") from exc
        if not isinstance(raw, list):
            raise ClassifyError(f"{path}: overrides of {name}.{r['column']} must be a list.")
        overrides = tuple(_override(f"{path}: {name}.{r['column']}", o) for o in raw)
        out.append(Classification(name, r["column"], _split_classes(r), overrides, r["finding"]))
    return Classifications(version, sha, tuple(out))


def require_policy(c: Classifications, policy: Policy) -> None:
    """Refuse classes that were written under another policy than the one about to be applied."""
    if c.policy_sha256 != policy.sha256:
        raise ClassifyError(f"classified under policy {c.policy_sha256} (version {c.policy_version}), "
                            f"but the policy in use is {policy.sha256} (version {policy.version}); "
                            f"re-run column-classify with this policy.")


def resolve_for(row: Classification, policy: Policy, destination: str) -> Resolution:
    """The action this column gets for `destination`. A class the policy lacks raises PolicyError.
    A row with no class gets the policy's `unclassified` rule for `destination` (keep without one)."""
    return resolve(rules_for(policy, row.classes, destination), destination=destination,
                   overrides=row.overrides, unclassified=rule_for_unclassified(policy, destination))


def resolve_unclassified(policy: Policy, destination: str) -> Resolution:
    """The action for a column that has no row in column_classes.csv: the same as a row with no class."""
    return resolve({}, destination=destination, unclassified=rule_for_unclassified(policy, destination))


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--columns", required=True, help="catalog columns CSV")
    ap.add_argument("--ddl-dir", help="folder of <object>.sql files, to verify the gates")
    ap.add_argument("--config", help="classes and gate patterns (default: built in)")
    ap.add_argument("--out", default="column_classes.csv")
    ap.add_argument("--fail-on", choices=("high", "medium", "any", "never"), default="high")
    args = ap.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ClassifyError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    policy = cfg["_policy"]
    matchers = build_matchers(cfg)

    path = Path(args.columns)
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = [dict(r) for r in csv.DictReader(fh)]
    except OSError as e:
        print(f"--columns {path} could not be read ({e}).", file=sys.stderr)
        return 2
    if not rows:
        print(f"--columns {path} has no rows.", file=sys.stderr)
        return 2
    obj_col, name_col = cfg["object_column"], cfg["name_column"]
    def_col = cfg.get("definition_column")
    for required in (obj_col, name_col):
        if required not in rows[0]:
            print(f"--columns {path} has no \"{required}\" header (it has: {', '.join(rows[0])}).",
                  file=sys.stderr)
            return 2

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
    seen_gated, used_keys = set(), set()
    for row in rows:
        object_id = str(row.get(obj_col, "")).strip()
        column = str(row.get(name_col, "")).strip()
        if not object_id or not column:
            continue
        definition = str(row.get(def_col, "") or "") if def_col else ""
        classes, matched = classify(column, definition, matchers)
        used_keys.add(f"{object_id}.{column}".lower())
        extends, overrides = cfg["_columns"].get(f"{object_id}.{column}".lower(), ((), ()))
        added = [c for c in extends if c not in classes]
        severities = [m["severity"] for m in matchers if m["name"] in classes]
        classes = classes + added
        matched = matched + [f"extends:{c}" for c in added]
        unknown = [c for c in classes if c not in policy.classes]
        if unknown:
            print(f"{object_id}.{column}: class {unknown[0]!r} is not in the policy "
                  f"(version {policy.version}); it defines {', '.join(sorted(policy.classes)) or 'none'}.",
                  file=sys.stderr)
            return 2
        severities += [policy.classes[c].severity for c in added]
        severity = max(severities, key=lambda s: SEVERITY_RANK[s], default="")

        key = object_id.lower()
        if key not in windows_cache:
            windows_cache[key] = gate_windows(ddl[key], cfg["gate_patterns"]) if key in ddl else None
        windows = windows_cache[key]
        gate = is_gated(column, windows) if windows else None
        if gate:
            seen_gated.add((object_id, column))

        if overrides and {o.destination for o in overrides} >= set(DESTINATIONS):
            # Only an override for every destination retires the gate check. A partial one leaves
            # the DDL finding, so a hole for the other destinations still counts toward --fail-on.
            finding = "superseded"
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
            "data_classes": ";".join(classes), "extends": ";".join(extends),
            "overrides": json.dumps([o._asdict() for o in overrides], sort_keys=True,
                                    separators=(",", ":")) if overrides else "",
            "severity": severity,
            "matched_on": ";".join(matched),
            "gated": "true" if gate else ("" if windows is None else "false"),
            "gate": gate or "", "finding": finding,
            "definition": definition,
            "policy_version": policy.version, "policy_sha256": policy.sha256,
        })

    stray = sorted(set(cfg["_columns"]) - used_keys)
    if stray:
        print(f"columns.{stray[0]} matches no column in --columns; a typo would drop its "
              f"extends or overrides. Fix or remove it.", file=sys.stderr)
        return 2

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(out_rows)

    print(f"{len(out_rows)} column(s) in {len({r['object'] for r in out_rows})} object(s)"
          f" -> {out_path}\n")
    if by_class:
        print("data classes")
        for name, count in sorted(by_class.items(), key=lambda kv: -kv[1]):
            severity = next((m["severity"] for m in matchers if m["name"] == name),
                            policy.classes[name].severity)
            print(f"  {name:<22} {count:>6}  ({severity})")
    else:
        print("data classes: none matched")
    print("\nfindings")
    for name in ("unmasked", "no_ddl", "gated", "gated_not_classified", "superseded"):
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
