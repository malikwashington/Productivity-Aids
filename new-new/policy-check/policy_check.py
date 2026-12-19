#!/usr/bin/env python3
"""policy_check.py - policy-as-code over `terraform show -json` output, in plain Python.

Answers "would this plan put anything into the account that we have said we will not allow?":
every resource in the plan is checked against rules that are DATA (JSON files), not code, so a
reviewer can read the rule set the way they read a control list. Each rule names a resource `type`
glob, a JSONPath-lite `path` and an `op`; anything a data rule cannot say goes into a named Python
function in rules/custom.py. Exceptions are a waivers file with an owner and an expiry - an expired
waiver is itself a failure, so nothing is waived forever by accident.

Usage:
    python policy_check.py --plan plan.json [--env prod] [--rules extra.json ...] [--no-default-rules]
                           [--waivers waivers.json] [--format md|json] [--out-md f] [--out-json f]
                           [--sarif f] [--fail-on critical|high|medium|low|info|none] [--today YYYY-MM-DD]
    python policy_check.py --list-rules [--rules ...]

Inputs:
    --plan        `terraform show -json tfplan > plan.json` (state JSON also works)
    --env         environment name; rules may be limited with `envs` / `not_envs`, and values may
                  vary by env with `value_by_env` (cost rules: allowed SKUs per env)
    --rules       extra rule files. By default rules/common.json and rules/cost.json are loaded,
                  plus <vendor>/rules.json for each provider present in the plan (aws, azurerm -> azure, google -> gcp)
    --waivers     JSON list of {rule, address, owner, reason, expires}; `address` may be a glob
    --today       override today's date (tests, reproducible evidence)

Rule ops: equals, not_equals, in, not_in, exists, absent, regex, not_contains, cidr_not_open,
          required_tags. Path syntax: a.b[*].c, a[0].b, `policy|json.Statement[*]` parses a JSON
          string, `@` is the whole resource.

Outputs:
    Markdown table (default) or JSON on stdout; --out-md / --out-json / --sarif (SARIF 2.1.0) files.

Exit codes: 0 no failing finding at or above --fail-on, 1 failing findings (including an expired
waiver), 2 bad input (unreadable plan, malformed rule, malformed waiver).
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import importlib.util
import ipaddress
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _tfjson  # noqa: E402

VERSION = "0.1.0"
SEVERITIES = ["info", "low", "medium", "high", "critical"]
OPS = {"equals", "not_equals", "in", "not_in", "exists", "absent", "regex", "not_contains",
       "cidr_not_open", "required_tags"}
VENDOR_DIRS = {"aws": "aws", "azurerm": "azure", "azuread": "azure", "google": "gcp", "google-beta": "gcp"}
# What happens when the path resolves to nothing. A rule may override with "on_missing".
MISSING_DEFAULT = {"equals": "fail", "in": "fail", "regex": "fail", "required_tags": "fail",
                   "exists": "fail", "absent": "pass", "not_equals": "pass", "not_in": "pass",
                   "not_contains": "pass", "cidr_not_open": "pass"}
OPEN_CIDRS = {"0.0.0.0/0", "::/0"}
_MISSING = object()


class InputError(Exception):
    pass


# ---------------------------------------------------------------- JSONPath-lite
_TOKEN = re.compile(r"([^.\[\]|]+)(\|json)?|\[(\*|\d+)\]")


def parse_path(path: str) -> List[Tuple[str, Any]]:
    if path in ("", "@"):
        return []
    steps: List[Tuple[str, Any]] = []
    pos = 0
    while pos < len(path):
        if path[pos] == ".":
            pos += 1
            continue
        m = _TOKEN.match(path, pos)
        if not m:
            raise InputError(f"bad path {path!r} at offset {pos}")
        if m.group(1):
            steps.append(("key", m.group(1)))
            if m.group(2):
                steps.append(("json", None))
        else:
            steps.append(("index", m.group(3)))
        pos = m.end()
    return steps


def resolve(obj: Any, path: str) -> List[Tuple[str, Any]]:
    """Return [(concrete_path, value)] for every match. Missing keys simply produce no match."""
    current = [("", obj)]
    for kind, arg in parse_path(path):
        nxt = []
        for where, val in current:
            if kind == "key":
                if isinstance(val, dict) and arg in val:
                    nxt.append((f"{where}.{arg}" if where else arg, val[arg]))
            elif kind == "json":
                if isinstance(val, str):
                    try:
                        nxt.append((where, json.loads(val)))
                    except ValueError:
                        pass
                elif isinstance(val, (dict, list)):
                    nxt.append((where, val))
            else:
                if not isinstance(val, list):
                    continue
                if arg == "*":
                    nxt.extend((f"{where}[{i}]", v) for i, v in enumerate(val))
                elif int(arg) < len(val):
                    nxt.append((f"{where}[{arg}]", val[int(arg)]))
        current = nxt
    return current


# ---------------------------------------------------------------- operators
def _elements(value: Any) -> List[Any]:
    return value if isinstance(value, list) else [value]


def _port_specs_cover(specs: List[Any], wanted: List[int]) -> bool:
    for spec in specs:
        s = str(spec).strip()
        if s in ("", "*", "all", "-1"):
            return True
        lo, _, hi = s.partition("-")
        try:
            lo_i, hi_i = int(lo), int(hi or lo)
        except ValueError:
            continue
        if any(lo_i <= p <= hi_i for p in wanted):
            return True
    return False


def _cidr_open(value: Any) -> bool:
    for v in _elements(value):
        if not isinstance(v, str):
            continue
        if v.strip() in OPEN_CIDRS or v.strip().lower() in ("*", "internet", "any"):
            return True
        try:
            if ipaddress.ip_network(v.strip(), strict=False).prefixlen == 0:
                return True
        except ValueError:
            pass
    return False


def check_cidr(value: Any, spec: Any) -> Optional[str]:
    """None when compliant, else a message. `spec` may be a dict describing an object match."""
    if not isinstance(spec, dict):
        return "open to the internet (0.0.0.0/0 or ::/0)" if _cidr_open(value) else None
    if not isinstance(value, dict):
        return "open to the internet (0.0.0.0/0 or ::/0)" if _cidr_open(value) else None
    cidrs: List[Any] = []
    for field in spec.get("cidr_fields", ["cidr_blocks", "ipv6_cidr_blocks"]):
        for _, v in resolve(value, field):
            cidrs.extend(_elements(v))
    if not _cidr_open(cidrs):
        return None
    ports = spec.get("ports")
    if not ports:
        return "open to the internet on any port"
    if spec.get("ports_path"):
        paths = spec["ports_path"] if isinstance(spec["ports_path"], list) else [spec["ports_path"]]
        specs = [p for pp in paths for _, v in resolve(value, pp) for p in _elements(v) if v is not None]
        hits = _port_specs_cover(specs, ports) if specs else True
    else:
        lo, hi = value.get(spec.get("from_field", "from_port")), value.get(spec.get("to_field", "to_port"))
        if lo is None and hi is None:
            hits = True
        else:
            proto = str(value.get("protocol", value.get("ip_protocol", ""))).lower()
            hits = proto in ("-1", "all") or _port_specs_cover([f"{lo}-{hi if hi is not None else lo}"], ports)
    return f"open to the internet on port(s) {ports}" if hits else None


def evaluate(op: str, value: Any, expected: Any) -> Optional[str]:
    """Return None when `value` satisfies the op, else a human-readable reason."""
    if op == "equals":
        bad = [v for v in _elements(value) if v != expected] if isinstance(value, list) and not isinstance(expected, list) else ([value] if value != expected else [])
        return f"is {value!r}, expected {expected!r}" if bad else None
    if op == "not_equals":
        return f"must not be {expected!r}" if value == expected else None
    if op == "in":
        bad = [v for v in _elements(value) if v not in expected]
        return f"{bad[0]!r} is not one of {expected!r}" if bad else None
    if op == "not_in":
        bad = [v for v in _elements(value) if v in expected]
        return f"{bad[0]!r} is not allowed" if bad else None
    if op == "exists":
        return "is null" if value is None else None
    if op == "absent":
        return f"must not be set (is {value!r})" if value not in (None, "", [], {}) else None
    if op == "regex":
        bad = [v for v in _elements(value) if not re.search(expected, str(v))]
        return f"{bad[0]!r} does not match /{expected}/" if bad else None
    if op == "not_contains":
        for forbidden in _elements(expected):
            if isinstance(value, list) and forbidden in value:
                return f"contains {forbidden!r}"
            if isinstance(value, str) and str(forbidden) in value:
                return f"contains {forbidden!r}"
            if isinstance(value, dict) and forbidden in value:
                return f"has key {forbidden!r}"
        return None
    if op == "cidr_not_open":
        return check_cidr(value, expected)
    if op == "required_tags":
        tags = value if isinstance(value, dict) else {}
        missing = [t for t in expected if str(tags.get(t, "")).strip() == ""]
        return f"missing tag(s) {missing}" if missing else None
    raise InputError(f"unknown op {op!r}")


# ---------------------------------------------------------------- rules
def load_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise InputError(f"{path}: {exc}")


def load_rules(paths: List[Path]) -> List[Dict[str, Any]]:
    rules, seen = [], set()
    for p in paths:
        doc = load_json(p)
        items = doc.get("rules") if isinstance(doc, dict) else doc
        if not isinstance(items, list):
            raise InputError(f"{p}: expected a list of rules or {{\"rules\": [...]}}")
        for r in items:
            rid = r.get("id")
            if not rid or rid in seen:
                raise InputError(f"{p}: rule without id or duplicate id {rid!r}")
            if r.get("severity") not in SEVERITIES:
                raise InputError(f"{p}: {rid}: severity must be one of {SEVERITIES}")
            if not r.get("type"):
                raise InputError(f"{p}: {rid}: missing type glob")
            if "custom" not in r:
                if r.get("op") not in OPS:
                    raise InputError(f"{p}: {rid}: op must be one of {sorted(OPS)}")
                parse_path(r.get("path", "@"))
            seen.add(rid)
            r.setdefault("controls", [])
            r.setdefault("rationale", "")
            r["_file"] = str(p)
            rules.append(r)
    return rules


def load_custom(path: Path):
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("policy_custom", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def rule_applies(rule: Dict[str, Any], res: Dict[str, Any], env: str) -> bool:
    globs = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
    if not any(fnmatch.fnmatchcase(res["type"], g) for g in globs):
        return False
    if rule.get("envs") and env not in rule["envs"]:
        return False
    if rule.get("not_envs") and env in rule["not_envs"]:
        return False
    for path, want in (rule.get("where") or {}).items():
        got = [v for _, v in resolve(res["after"], path)]
        if not got or got[0] != want:
            return False
    return True


def expected_value(rule: Dict[str, Any], env: str) -> Any:
    if "value_by_env" in rule:
        by = rule["value_by_env"]
        if env in by:
            return by[env]
        if "default" in by:
            return by["default"]
        raise InputError(f"{rule['id']}: value_by_env has no entry for env {env!r} and no 'default'")
    return rule.get("value")


def check_resource(rule, res, env, custom, ctx) -> List[Tuple[str, str]]:
    """Return [(path, reason)] failures for one rule against one resource."""
    if "custom" in rule:
        fn = getattr(custom, rule["custom"], None) if custom else None
        if fn is None:
            raise InputError(f"{rule['id']}: custom function {rule['custom']!r} not found in rules/custom.py")
        return [(p, m) for p, m in (fn(res, ctx, rule) or [])]
    path = rule.get("path", "@")
    matches = [(p, v) for p, v in resolve(res["after"], path)]
    if rule["op"] not in ("exists", "absent"):
        matches = [(p, v) for p, v in matches if v is not None]
    if not matches:
        on_missing = rule.get("on_missing", MISSING_DEFAULT[rule["op"]])
        return [] if on_missing == "pass" else [(path, "is not set")]
    want = expected_value(rule, env)
    out = []
    for p, v in matches:
        reason = evaluate(rule["op"], v, want)
        if reason:
            out.append((p or "@", reason))
    return out


# ---------------------------------------------------------------- waivers
def load_waivers(path: Optional[Path]) -> List[Dict[str, Any]]:
    if not path:
        return []
    doc = load_json(path)
    items = doc.get("waivers") if isinstance(doc, dict) else doc
    if not isinstance(items, list):
        raise InputError(f"{path}: expected a list of waivers")
    for w in items:
        missing = [k for k in ("rule", "address", "owner", "reason", "expires") if not str(w.get(k, "")).strip()]
        if missing:
            raise InputError(f"{path}: waiver {w!r} missing {missing}")
        try:
            w["_expires"] = dt.date.fromisoformat(str(w["expires"]))
        except ValueError:
            raise InputError(f"{path}: waiver expires {w['expires']!r} is not YYYY-MM-DD")
    return items


def match_waiver(waivers, rule_id, address):
    for w in waivers:
        if fnmatch.fnmatchcase(rule_id, w["rule"]) and fnmatch.fnmatchcase(address, w["address"]):
            return w
    return None


# ---------------------------------------------------------------- run
def run(plan_doc, rules, waivers, env, custom, today) -> Dict[str, Any]:
    resources = [r for r in _tfjson.managed(_tfjson.flatten(plan_doc)) if r["after"] is not None
                 and r["actions"] != ["delete"]]
    ctx = {"resources": resources, "env": env, "plan": plan_doc}
    findings = []
    for res in resources:
        for rule in rules:
            if not rule_applies(rule, res, env):
                continue
            for path, reason in check_resource(rule, res, env, custom, ctx):
                f = {"rule": rule["id"], "severity": rule["severity"], "address": res["address"],
                     "type": res["type"], "path": path,
                     "message": reason if path == "@" else f"{path} {reason}",
                     "rationale": rule["rationale"], "controls": rule["controls"], "status": "fail"}
                w = match_waiver(waivers, rule["id"], res["address"])
                if w:
                    if w["_expires"] < today:
                        f["status"] = "waiver_expired"
                        f["message"] += f" (waiver by {w['owner']} expired {w['expires']})"
                    else:
                        f["status"] = "waived"
                        f["waiver"] = {k: w[k] for k in ("owner", "reason", "expires")}
                findings.append(f)
    for w in waivers:
        if w["_expires"] < today:
            findings.append({"rule": "WAIVER-EXPIRED", "severity": "high", "address": w["address"],
                             "type": "waiver", "path": "expires", "status": "fail",
                             "message": f"waiver for {w['rule']} owned by {w['owner']} expired {w['expires']}",
                             "rationale": "An exception that is never reviewed becomes the policy.",
                             "controls": ["exception-management"]})
    order = {s: i for i, s in enumerate(SEVERITIES)}
    findings.sort(key=lambda f: (-order[f["severity"]], f["rule"], f["address"], f["path"]))
    return {"tool": "policy-check", "version": VERSION, "env": env, "today": today.isoformat(),
            "resources_checked": len(resources), "rules_loaded": len(rules), "findings": findings}


def failing(report, fail_on: str) -> List[Dict[str, Any]]:
    if fail_on == "none":
        return []
    floor = SEVERITIES.index(fail_on)
    return [f for f in report["findings"] if f["status"] in ("fail", "waiver_expired")
            and SEVERITIES.index(f["severity"]) >= floor]


def to_markdown(report, fail_on) -> str:
    fails = failing(report, fail_on)
    lines = [f"# Policy check ({report['env']})", "",
             f"{report['resources_checked']} resource(s), {report['rules_loaded']} rule(s), "
             f"{len(report['findings'])} finding(s), **{len(fails)} failing at >= {fail_on}**.", ""]
    if report["findings"]:
        lines += ["| Status | Severity | Rule | Address | Message | Controls |", "|---|---|---|---|---|---|"]
        for f in report["findings"]:
            msg = f["message"].replace("|", "\\|")
            lines.append(f"| {f['status']} | {f['severity']} | {f['rule']} | `{f['address']}` | {msg} | "
                         f"{', '.join(f['controls'])} |")
    return "\n".join(lines) + "\n"


def to_sarif(report, rules, plan_uri: str) -> Dict[str, Any]:
    level = {"critical": "error", "high": "error", "medium": "warning", "low": "note", "info": "note"}
    by_id = {r["id"]: r for r in rules}
    used = sorted({f["rule"] for f in report["findings"]})
    sarif_rules = []
    for rid in used:
        r = by_id.get(rid, {"id": rid, "title": rid, "severity": "high", "rationale": "", "controls": []})
        sarif_rules.append({"id": rid, "name": rid,
                            "shortDescription": {"text": r.get("title") or rid},
                            "fullDescription": {"text": r.get("rationale") or r.get("title") or rid},
                            "defaultConfiguration": {"level": level[r["severity"]]},
                            "properties": {"tags": list(r.get("controls", [])), "severity": r["severity"]}})
    results = []
    for f in report["findings"]:
        res = {"ruleId": f["rule"], "ruleIndex": used.index(f["rule"]), "level": level[f["severity"]],
               "message": {"text": f"{f['address']}: {f['message']}"},
               "locations": [{"physicalLocation": {"artifactLocation": {"uri": plan_uri}},
                              "logicalLocations": [{"fullyQualifiedName": f["address"], "kind": "resource"}]}]}
        if f["status"] == "waived":
            res["suppressions"] = [{"kind": "external", "status": "accepted",
                                    "justification": f"{f['waiver']['reason']} (owner {f['waiver']['owner']}, "
                                                     f"expires {f['waiver']['expires']})"}]
        results.append(res)
    return {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0",
            "runs": [{"tool": {"driver": {"name": "policy-check", "version": VERSION, "rules": sarif_rules}},
                      "results": results}]}


def default_rule_files(plan_doc) -> List[Path]:
    files = [HERE / "rules" / "common.json", HERE / "rules" / "cost.json"]
    vendors = sorted({VENDOR_DIRS[r["provider"]] for r in _tfjson.flatten(plan_doc) if r["provider"] in VENDOR_DIRS})
    files += [HERE / v / "rules.json" for v in vendors if (HERE / v / "rules.json").is_file()]
    return files


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Policy-as-code over terraform show -json output.")
    ap.add_argument("--plan")
    ap.add_argument("--env", default="dev")
    ap.add_argument("--rules", action="append", default=[])
    ap.add_argument("--no-default-rules", action="store_true")
    ap.add_argument("--custom", default=str(HERE / "rules" / "custom.py"))
    ap.add_argument("--waivers")
    ap.add_argument("--format", choices=["md", "json"], default="md")
    ap.add_argument("--out-md")
    ap.add_argument("--out-json")
    ap.add_argument("--sarif")
    ap.add_argument("--fail-on", choices=SEVERITIES + ["none"], default="high")
    ap.add_argument("--today")
    ap.add_argument("--list-rules", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.list_rules:
            files = [] if a.no_default_rules else (
                [HERE / "rules" / "common.json", HERE / "rules" / "cost.json"] + sorted(HERE.glob("*/rules.json")))
            for r in load_rules(files + [Path(p) for p in a.rules]):
                print(f"{r['id']:<12} {r['severity']:<9} {r.get('title', '')}")
            return 0
        if not a.plan:
            raise InputError("--plan is required")
        plan_doc = _tfjson.load(a.plan)
        files = [] if a.no_default_rules else default_rule_files(plan_doc)
        rules = load_rules(files + [Path(p) for p in a.rules])
        today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
        report = run(plan_doc, rules, load_waivers(Path(a.waivers) if a.waivers else None), a.env,
                     load_custom(Path(a.custom)), today)
    except (InputError, OSError, ValueError) as exc:
        print(f"policy-check: {exc}", file=sys.stderr)
        return 2
    md = to_markdown(report, a.fail_on)
    js = json.dumps(report, indent=2)
    print(md if a.format == "md" else js)
    if a.out_md:
        Path(a.out_md).write_text(md, encoding="utf-8")
    if a.out_json:
        Path(a.out_json).write_text(js + "\n", encoding="utf-8")
    if a.sarif:
        Path(a.sarif).write_text(json.dumps(to_sarif(report, rules, Path(a.plan).name), indent=2) + "\n",
                                 encoding="utf-8")
    return 1 if failing(report, a.fail_on) else 0


if __name__ == "__main__":
    sys.exit(main())
