#!/usr/bin/env python3
"""naming_tagging.py - build resource names from one convention, and check names + tags against it.

Answers "does every resource this change creates follow our naming convention, fit the vendor's
name rules, and carry the tags that say who owns it, what data it holds and when it expires?"

    pattern: {org}-{app}-{env}-{region}-{component}-{nn}     e.g. ex-billing-dev-use1-api-01

The pattern is rendered per vendor resource kind: a kind whose names forbid hyphens (an Azure storage
account) gets the separators removed, one that wants underscores (a BigQuery dataset) gets "_".
Vendor limits live in aws/ azure/ gcp/ limits.json, so adding a kind is a data change.

Usage:
    python naming_tagging.py name  --config naming.json --vendor aws --kind s3_bucket \\
                                   --env dev --region us-east-1 --component api [--nn 1] [--var app=billing]
    python naming_tagging.py check --config naming.json --plan plan.json [--today 2026-12-18] [--json]
    python naming_tagging.py check --config naming.json --vendor azure --kind key_vault --name <name>
    python naming_tagging.py check --config naming.json --names names.txt     (lines: "<vendor> <kind> <name>")

Inputs:
    --config   the convention (copy naming-tagging.example.json): pattern, vars, segments, region_codes,
               required_tags, nonprod_required_tags, tag_rules, max_expiry_days
    --plan     `terraform show -json <planfile>` output; resource_changes[].change.after is checked for
               every create/update of a managed resource whose type is mapped in a limits.json
Checks:
    names - vendor length / charset / forbidden sequences, then the convention (segment values)
    tags  - required: owner env tenant cost_center data_class managed_by, plus expires on non-prod;
            tag_rules values/patterns; vendor key/value limits (GCP labels: lowercase, 63 chars);
            expires must be a real future date within max_expiry_days; the env tag must match the
            env segment of the name
Outputs:
    name:  the rendered name on stdout (and problems on stderr)
    check: one "ERROR <address>  <problem>" line per finding and a summary; --json for a report

Exit codes: 0 clean, 1 findings, 2 bad input or config.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENDORS = ("aws", "azure", "gcp")
TF_PREFIX = {"aws_": "aws", "azurerm_": "azure", "google_": "gcp"}
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


class ConfigError(Exception):
    pass


def read_json(path, what):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ConfigError(f"{what} not found: {path}")
    except json.JSONDecodeError as e:
        raise ConfigError(f"{what} is not valid JSON: {e}")


def load_config(path) -> dict:
    c = read_json(path, "config")
    if not isinstance(c, dict) or "pattern" not in c:
        raise ConfigError("config needs a \"pattern\"")
    c.setdefault("vars", {})
    c.setdefault("segments", {})
    c.setdefault("region_codes", {})
    c.setdefault("prod_environments", ["prod"])
    c.setdefault("required_tags", ["owner", "env", "tenant", "cost_center", "data_class", "managed_by"])
    c.setdefault("nonprod_required_tags", ["expires"])
    c.setdefault("tag_rules", {})
    c.setdefault("max_expiry_days", 180)
    for seg, rule in c["segments"].items():
        if rule.get("pattern"):
            try:
                re.compile(rule["pattern"])
            except re.error as e:
                raise ConfigError(f"segment {seg}: bad pattern: {e}")
    return c


_limits_cache = {}


def load_limits(vendor: str) -> dict:
    if vendor not in VENDORS:
        raise ConfigError(f"--vendor must be one of {', '.join(VENDORS)}")
    if vendor not in _limits_cache:
        _limits_cache[vendor] = read_json(HERE / vendor / "limits.json", f"{vendor}/limits.json")
    return _limits_cache[vendor]


def kind_rules(vendor: str, kind: str) -> dict:
    kinds = load_limits(vendor)["kinds"]
    if kind not in kinds:
        raise ConfigError(f"unknown {vendor} kind {kind!r} (known: {', '.join(sorted(kinds))})")
    return kinds[kind]


# ---------------------------------------------------------------- names

def render(cfg: dict, values: dict, separator: str = "-") -> str:
    v = dict(cfg["vars"], **{k: x for k, x in values.items() if x is not None})
    if "region" in v and v["region"] in cfg["region_codes"]:
        v["region"] = cfg["region_codes"][v["region"]]
    if "nn" in v and str(v["nn"]).isdigit():
        v["nn"] = "%02d" % int(v["nn"])
    missing = [p for p in PLACEHOLDER.findall(cfg["pattern"]) if not v.get(p) or str(v[p]).startswith("<")]
    if missing:
        raise ConfigError(f"no value for {', '.join(missing)} (set it in config vars or pass --var/--{missing[0]})")
    name = PLACEHOLDER.sub(lambda m: str(v[m.group(1)]).lower(), cfg["pattern"])
    return name.replace("-", separator) if separator != "-" else name


def convention_regex(cfg: dict, separator: str = "-"):
    """Full-match regex for the convention, with a named group per segment."""
    parts, pos, pat = [], 0, cfg["pattern"]
    for m in PLACEHOLDER.finditer(pat):
        lit = pat[pos:m.start()]
        parts.append(re.escape(lit.replace("-", separator)))
        seg = m.group(1)
        rule = cfg["segments"].get(seg, {})
        if rule.get("values"):
            body = "|".join(re.escape(str(x)) for x in sorted(rule["values"], key=len, reverse=True))
        elif seg in cfg["vars"] and not str(cfg["vars"][seg]).startswith("<"):
            body = re.escape(str(cfg["vars"][seg]))
        else:
            body = rule.get("pattern") or "[a-z0-9]+"
        parts.append(f"(?P<{seg}>{body})")
        pos = m.end()
    parts.append(re.escape(pat[pos:].replace("-", separator)))
    return re.compile("".join(parts))


def check_name(cfg: dict, vendor: str, kind: str, name: str) -> tuple:
    """Return (problems, segments). segments is {} when the name does not parse."""
    r = kind_rules(vendor, kind)
    problems = []
    if not isinstance(name, str) or not name:
        return ["no name"], {}
    if not (r["min"] <= len(name) <= r["max"]):
        problems.append(f"{vendor} {kind}: length {len(name)} outside {r['min']}-{r['max']}")
    if not re.search(r["pattern"], name):
        problems.append(f"{vendor} {kind}: characters/shape not allowed (must match {r['pattern']})")
    for f in r.get("forbid", []):
        if re.search(f, name):
            problems.append(f"{vendor} {kind}: forbidden sequence /{f}/")
    sep = r.get("separator", "-")
    m = convention_regex(cfg, sep).fullmatch(name.lower() if sep == "" else name)
    if not m:
        problems.append(f"does not follow the convention {cfg['pattern']}" + (" (separators removed)" if sep == "" else ""))
        return problems, {}
    return problems, ({} if sep == "" else m.groupdict())


# ---------------------------------------------------------------- tags

def parse_date(s):
    try:
        return dt.date.fromisoformat(str(s))
    except ValueError:
        return None


def check_tags(cfg: dict, vendor: str, tags, env_hint=None, today=None) -> list:
    today = today or dt.date.today()
    lim = load_limits(vendor)["tags"]
    problems = []
    if not isinstance(tags, dict):
        return [f"no {'labels' if vendor == 'gcp' else 'tags'} at all"]
    word = "label" if vendor == "gcp" else "tag"
    env = tags.get("env") or env_hint
    is_prod = env in cfg["prod_environments"]
    required = list(cfg["required_tags"]) + ([] if is_prod else list(cfg["nonprod_required_tags"]))
    for t in required:
        if tags.get(t) in (None, ""):
            problems.append(f"missing required {word} '{t}'" + ("" if t in cfg["required_tags"] else f" (env '{env}' is not production)"))
    if len(tags) > lim["max_count"]:
        problems.append(f"{len(tags)} {word}s exceeds the {vendor} limit of {lim['max_count']}")
    for k, v in tags.items():
        v = "" if v is None else str(v)
        if len(k) > lim["key_max"] or not re.search(lim["key_pattern"], k):
            problems.append(f"{word} key '{k}' breaks {vendor} rules (max {lim['key_max']}, {lim['key_pattern']})")
        if len(v) > lim["value_max"] or not re.search(lim["value_pattern"], v):
            problems.append(f"{word} '{k}' value breaks {vendor} rules (max {lim['value_max']}, {lim['value_pattern']})")
        if any(k.lower().startswith(p) for p in lim.get("reserved_key_prefixes", [])):
            problems.append(f"{word} key '{k}' uses a reserved prefix")
    for k, rule in cfg["tag_rules"].items():
        v = tags.get(k)
        if v in (None, ""):
            continue
        if rule.get("values") and str(v) not in [str(x) for x in rule["values"]]:
            problems.append(f"{word} '{k}' is not one of {', '.join(map(str, rule['values']))}")
        if rule.get("pattern") and not re.fullmatch(rule["pattern"], str(v)):
            problems.append(f"{word} '{k}' does not match {rule['pattern']}")
    exp = tags.get("expires")
    if exp not in (None, ""):
        d = parse_date(exp)
        if not d:
            problems.append(f"{word} 'expires' is not a YYYY-MM-DD date")
        elif d < today:
            problems.append(f"expired on {d.isoformat()} - renew the expiry or decommission")
        elif cfg.get("max_expiry_days") and not is_prod and (d - today).days > int(cfg["max_expiry_days"]):
            problems.append(f"'expires' is more than {cfg['max_expiry_days']} days out")
    if env_hint and tags.get("env") and tags["env"] != env_hint:
        problems.append(f"env {word} '{tags['env']}' does not match the name's env segment '{env_hint}'")
    return problems


# ---------------------------------------------------------------- plan

def vendor_of(tf_type: str):
    return next((v for p, v in TF_PREFIX.items() if tf_type.startswith(p)), None)


def check_plan(cfg: dict, plan: dict, today=None) -> tuple:
    if not isinstance(plan, dict) or not isinstance(plan.get("resource_changes"), list):
        raise ConfigError("plan JSON has no resource_changes (use: terraform show -json <planfile>)")
    findings, checked, skipped = [], 0, []
    for rc in plan["resource_changes"]:
        addr, tf_type = rc.get("address", "?"), rc.get("type", "")
        actions = (rc.get("change") or {}).get("actions") or []
        if rc.get("mode", "managed") != "managed" or not ({"create", "update"} & set(actions)):
            continue
        vendor = vendor_of(tf_type)
        if not vendor:
            skipped.append(addr)
            continue
        lim = load_limits(vendor)
        after = (rc.get("change") or {}).get("after") or {}
        unknown = (rc.get("change") or {}).get("after_unknown") or {}
        mapping = lim["terraform"].get(tf_type)
        segs = {}
        checked += 1
        if mapping:
            name = after.get(mapping["attr"])
            if name is None and unknown.get(mapping["attr"]):
                findings.append((addr, "warn", f"{mapping['attr']} is unknown until apply; name not checked"))
            else:
                probs, segs = check_name(cfg, vendor, mapping["kind"], name)
                findings += [(addr, "error", p) for p in probs]
        tags = next((after[a] for a in lim["tags"]["attrs"] if isinstance(after.get(a), dict)), None)
        taggable = any(a in after or a in unknown for a in lim["tags"]["attrs"])
        if tags is None and any(unknown.get(a) for a in lim["tags"]["attrs"]):
            findings.append((addr, "warn", "tags are unknown until apply; not checked"))
        elif taggable or mapping:
            findings += [(addr, "error", p) for p in check_tags(cfg, vendor, tags, segs.get("env"), today)]
    return findings, checked, skipped


# ---------------------------------------------------------------- CLI

def report(findings, checked, as_json, skipped=()):
    errors = [f for f in findings if f[1] == "error"]
    if as_json:
        print(json.dumps({"checked": checked, "errors": len(errors), "skipped": list(skipped),
                          "findings": [{"address": a, "level": l, "problem": p} for a, l, p in findings]}, indent=2))
    else:
        for a, l, p in findings:
            print(f"{l.upper():5} {a}  {p}")
        if skipped:
            print(f"note: {len(skipped)} resource(s) of unmapped vendor types skipped")
        print(f"naming-tagging: {checked} checked, {len(errors)} error(s)")
    return 1 if errors else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build and check resource names and tags.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("name")
    n.add_argument("--config", required=True); n.add_argument("--vendor", required=True); n.add_argument("--kind", required=True)
    for seg in ("env", "region", "component", "nn"):
        n.add_argument(f"--{seg}")
    n.add_argument("--var", action="append", default=[], help="extra segment value, k=v (repeatable)")
    c = sub.add_parser("check")
    c.add_argument("--config", required=True)
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan"); g.add_argument("--name"); g.add_argument("--names")
    c.add_argument("--vendor"); c.add_argument("--kind")
    c.add_argument("--today", help="YYYY-MM-DD, pins the date for expiry checks")
    c.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        cfg = load_config(a.config)
        if a.cmd == "name":
            vals = {"env": a.env, "region": a.region, "component": a.component, "nn": a.nn}
            for kv in a.var:
                if "=" not in kv:
                    raise ConfigError(f"--var needs k=v, got {kv!r}")
                k, v = kv.split("=", 1)
                vals[k.strip()] = v.strip()
            rules = kind_rules(a.vendor, a.kind)
            name = render(cfg, vals, rules.get("separator", "-"))
            probs, _ = check_name(cfg, a.vendor, a.kind, name)
            print(name)
            for p in probs:
                print(f"ERROR {p}", file=sys.stderr)
            return 1 if probs else 0
        today = parse_date(a.today) if a.today else None
        if a.today and not today:
            raise ConfigError("--today must be YYYY-MM-DD")
        if a.plan:
            findings, checked, skipped = check_plan(cfg, read_json(a.plan, "plan"), today)
            return report(findings, checked, a.json, skipped)
        if a.name:
            if not (a.vendor and a.kind):
                raise ConfigError("--name needs --vendor and --kind")
            items = [(a.vendor, a.kind, a.name)]
        else:
            items = []
            for i, line in enumerate(Path(a.names).read_text(encoding="utf-8-sig").splitlines(), 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) != 3:
                    raise ConfigError(f"{a.names}:{i}: expected '<vendor> <kind> <name>'")
                items.append(tuple(parts))
        findings = []
        for vendor, kind, name in items:
            findings += [(name, "error", p) for p in check_name(cfg, vendor, kind, name)[0]]
        return report(findings, len(items), a.json)
    except (ConfigError, OSError) as e:
        print(f"naming-tagging: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
