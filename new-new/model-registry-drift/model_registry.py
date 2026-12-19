#!/usr/bin/env python3
"""model_registry.py - a file-based model registry with gated, attributed promotion.

Answers "is the model running in prod the one we registered, trained on the data we think, and did
it clear the bar to get there?". Every version records the artifact sha256, a fingerprint of the
training data (file hashes plus a small profile), metrics, params and an owner role. Promotion to
`staging` or `prod` happens only when the metrics meet the thresholds in the config, and is always
attributed (`--by`). `verify` compares a deployed artifact hash with the registered one.

Usage:
    python model_registry.py register --config cfg.json --name churn --version 3 \
        --artifact model.json --data train.csv [--data more.csv] \
        --metrics metrics.json [--params params.json] --owner-role model-owner
    python model_registry.py promote  --config cfg.json --name churn --version 3 --stage staging --by "<role-or-id>"
    python model_registry.py card     --config cfg.json --name churn --version 3 [--out CARD.md]
    python model_registry.py verify   --config cfg.json --name churn (--version 3 | --stage prod) \
        (--deployed-hash <sha256> | --deployed-file path)
    python model_registry.py list     --config cfg.json [--name churn]
    python model_registry.py export   --config cfg.json --name churn --version 3 --vendor mlflow

Inputs:
    --config     JSON (copy model-registry-drift.example.json): `registry` path (relative to the
                 config), `promotion` thresholds per stage, `require_staging_before_prod`.
    --metrics    JSON object of metric -> number. --params: JSON object (optional).
    --data       training data files; CSVs also get a profile (rows, columns, null counts).

Outputs:
    registry.json   models -> versions -> {artifact, data_fingerprint, metrics, params, owner_role,
                    stage, history[]}. Commit it; it is the record.
    card            markdown model card on stdout or --out.
    export          prints the vendor CLI argv preset from <vendor>/preset.json. NEVER executes it.

Exit codes: 0 ok, 1 refused promotion / hash mismatch, 2 bad input or config.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAGES = ("staging", "prod")
NULLS = {"", "na", "n/a", "null", "none", "nan"}


class BadInput(Exception):
    pass


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_json(path, what: str):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise BadInput(f"{what} not found: {path}")
    except json.JSONDecodeError as exc:
        raise BadInput(f"{what} is not valid JSON ({path}): {exc}")


def load_config(path: str) -> dict:
    cfg = load_json(path, "config")
    if not isinstance(cfg, dict):
        raise BadInput("config must be a JSON object")
    base = Path(path).resolve().parent
    cfg["_registry_path"] = base / cfg.get("registry", "registry.json")
    promo = cfg.get("promotion", {})
    for stage, rules in promo.items():
        if stage not in STAGES:
            raise BadInput(f"promotion stage '{stage}' is not one of {STAGES}")
        for metric, rule in rules.items():
            if not isinstance(rule, dict) or not set(rule) <= {"min", "max"} or not rule:
                raise BadInput(f"promotion.{stage}.{metric} must be {{'min': x}} and/or {{'max': x}}")
    return cfg


def load_registry(cfg: dict) -> dict:
    p = cfg["_registry_path"]
    if not p.exists():
        return {"registry_version": "0.1.0", "models": {}}
    return load_json(p, "registry")


def save_registry(cfg: dict, reg: dict) -> None:
    p = cfg["_registry_path"]
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(reg, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def profile_csv(path: Path, max_rows: int = 1_000_000) -> dict:
    """Small profile: row count, columns, null count per column. Never stores values."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        cols = list(reader.fieldnames or [])
        nulls = {c: 0 for c in cols}
        rows = 0
        for row in reader:
            rows += 1
            for c in cols:
                v = row.get(c)
                if v is None or v.strip().lower() in NULLS:
                    nulls[c] += 1
            if rows >= max_rows:
                break
    return {"rows": rows, "columns": cols, "null_counts": nulls}


def fingerprint_data(paths) -> dict:
    files = []
    for raw in paths:
        p = Path(raw)
        if not p.is_file():
            raise BadInput(f"training data file not found: {raw}")
        entry = {"file": p.name, "sha256": sha256_file(p), "bytes": p.stat().st_size}
        if p.suffix.lower() == ".csv":
            entry["profile"] = profile_csv(p)
        files.append(entry)
    files.sort(key=lambda e: (e["file"], e["sha256"]))
    combined = hashlib.sha256("\n".join(f"{e['file']}:{e['sha256']}" for e in files).encode()).hexdigest()
    return {"sha256": combined, "files": files}


def numeric_map(obj, what: str) -> dict:
    if not isinstance(obj, dict):
        raise BadInput(f"{what} must be a JSON object")
    for k, v in obj.items():
        if what == "metrics" and (isinstance(v, bool) or not isinstance(v, (int, float))):
            raise BadInput(f"metric '{k}' must be a number, got {v!r}")
    return obj


def get_version(reg: dict, name: str, version: str) -> dict:
    try:
        return reg["models"][name]["versions"][str(version)]
    except KeyError:
        raise BadInput(f"model {name} version {version} is not registered")


def cmd_register(cfg, args) -> int:
    art = Path(args.artifact)
    if not art.is_file():
        raise BadInput(f"artifact not found: {args.artifact}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.name):
        raise BadInput("model name must be [A-Za-z0-9._-]")
    metrics = numeric_map(load_json(args.metrics, "metrics"), "metrics")
    params = numeric_map(load_json(args.params, "params"), "params") if args.params else {}
    reg = load_registry(cfg)
    model = reg["models"].setdefault(args.name, {"versions": {}})
    ver = str(args.version)
    if ver in model["versions"]:
        raise BadInput(f"{args.name} version {ver} already registered; versions are immutable")
    entry = {
        "artifact": {"file": art.name, "sha256": sha256_file(art), "bytes": art.stat().st_size},
        "data_fingerprint": fingerprint_data(args.data),
        "metrics": metrics,
        "params": params,
        "owner_role": args.owner_role,
        "registered_at": now(),
        "stage": "none",
        "history": [{"event": "registered", "at": now(), "by": args.owner_role}],
    }
    model["versions"][ver] = entry
    save_registry(cfg, reg)
    print(f"registered {args.name} v{ver} artifact {entry['artifact']['sha256'][:12]} "
          f"data {entry['data_fingerprint']['sha256'][:12]}")
    return 0


def check_thresholds(metrics: dict, rules: dict) -> list:
    """Return a list of failure strings; empty means the metrics clear every rule."""
    fails = []
    for metric, rule in sorted(rules.items()):
        val = metrics.get(metric)
        if val is None:
            fails.append(f"{metric}: missing (required by threshold)")
            continue
        if "min" in rule and val < rule["min"]:
            fails.append(f"{metric}: {val} < min {rule['min']}")
        if "max" in rule and val > rule["max"]:
            fails.append(f"{metric}: {val} > max {rule['max']}")
    return fails


def cmd_promote(cfg, args) -> int:
    if not args.by or not args.by.strip():
        raise BadInput("--by is required: promotion is attributed")
    reg = load_registry(cfg)
    entry = get_version(reg, args.name, args.version)
    rules = cfg.get("promotion", {}).get(args.stage)
    if rules is None:
        raise BadInput(f"no promotion thresholds configured for stage '{args.stage}'; refusing to promote ungated")
    fails = check_thresholds(entry["metrics"], rules)
    if args.stage == "prod" and cfg.get("require_staging_before_prod", True) and entry["stage"] != "staging":
        fails.append(f"stage is '{entry['stage']}'; prod requires staging first")
    if fails:
        entry["history"].append({"event": "promotion_refused", "stage": args.stage, "by": args.by,
                                 "at": now(), "reasons": fails})
        save_registry(cfg, reg)
        print(f"REFUSED {args.name} v{args.version} -> {args.stage}")
        for f in fails:
            print(f"  - {f}")
        return 1
    # one version per stage: the previous holder is archived (recorded, not deleted)
    for v, other in reg["models"][args.name]["versions"].items():
        if v != str(args.version) and other["stage"] == args.stage:
            other["stage"] = "archived"
            other["history"].append({"event": "archived", "replaced_by": str(args.version),
                                     "stage": args.stage, "by": args.by, "at": now()})
    entry["stage"] = args.stage
    entry["history"].append({"event": "promoted", "stage": args.stage, "by": args.by, "at": now(),
                             "note": args.note or "", "metrics_checked": sorted(rules)})
    save_registry(cfg, reg)
    print(f"promoted {args.name} v{args.version} -> {args.stage} by {args.by}")
    return 0


def resolve_version(reg: dict, name: str, version, stage) -> str:
    if version is not None:
        get_version(reg, name, version)
        return str(version)
    if name not in reg["models"]:
        raise BadInput(f"model {name} is not registered")
    hits = [v for v, e in reg["models"][name]["versions"].items() if e["stage"] == stage]
    if not hits:
        raise BadInput(f"model {name} has no version in stage '{stage}'")
    return hits[0]


def cmd_verify(cfg, args) -> int:
    reg = load_registry(cfg)
    ver = resolve_version(reg, args.name, args.version, args.stage)
    entry = get_version(reg, args.name, ver)
    if args.deployed_file:
        if not Path(args.deployed_file).is_file():
            raise BadInput(f"deployed file not found: {args.deployed_file}")
        deployed = sha256_file(Path(args.deployed_file))
    else:
        deployed = (args.deployed_hash or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", deployed):
            raise BadInput("--deployed-hash must be a 64-hex sha256")
    expected = entry["artifact"]["sha256"]
    if deployed == expected:
        print(f"OK        {args.name} v{ver} ({entry['stage']}) {expected[:12]}")
        return 0
    print(f"MISMATCH  {args.name} v{ver} ({entry['stage']}) registered {expected[:12]} deployed {deployed[:12]}")
    return 1


def render_card(name: str, ver: str, e: dict, cfg: dict) -> str:
    lines = [f"# Model card: {name} v{ver}", "",
             f"- **Stage:** {e['stage']}",
             f"- **Owner role:** {e['owner_role']}",
             f"- **Registered:** {e['registered_at']}",
             f"- **Artifact:** `{e['artifact']['file']}` sha256 `{e['artifact']['sha256']}` ({e['artifact']['bytes']} bytes)",
             f"- **Training data fingerprint:** `{e['data_fingerprint']['sha256']}`", "",
             "## Metrics", "", "| Metric | Value | staging rule | prod rule |", "|---|---|---|---|"]
    promo = cfg.get("promotion", {})

    def rule(stage, m):
        r = promo.get(stage, {}).get(m)
        if not r:
            return ""
        return " ".join(f"{k} {v}" for k, v in sorted(r.items()))
    for m in sorted(e["metrics"]):
        lines.append(f"| {m} | {e['metrics'][m]} | {rule('staging', m)} | {rule('prod', m)} |")
    lines += ["", "## Params", ""]
    if e["params"]:
        lines += ["| Param | Value |", "|---|---|"] + [f"| {k} | {json.dumps(v)} |" for k, v in sorted(e["params"].items())]
    else:
        lines.append("_none recorded_")
    lines += ["", "## Training data", "", "| File | sha256 | Rows | Columns | Nulls |", "|---|---|---|---|---|"]
    for f in e["data_fingerprint"]["files"]:
        pr = f.get("profile", {})
        nulls = sum(pr.get("null_counts", {}).values()) if pr else ""
        lines.append(f"| {f['file']} | `{f['sha256'][:12]}` | {pr.get('rows', '')} | {len(pr.get('columns', [])) or ''} | {nulls} |")
    lines += ["", "## History", "", "| At | Event | Stage | By | Detail |", "|---|---|---|---|---|"]
    for h in e["history"]:
        detail = "; ".join(h.get("reasons", [])) or h.get("note", "") or h.get("replaced_by", "")
        lines.append(f"| {h['at']} | {h['event']} | {h.get('stage', '')} | {h.get('by', '')} | {detail} |")
    lines += ["", "## Intended use and limitations", "",
              "<!-- hand-written: intended use, out-of-scope use, known limitations, review cadence -->", ""]
    return "\n".join(lines)


def cmd_card(cfg, args) -> int:
    reg = load_registry(cfg)
    e = get_version(reg, args.name, args.version)
    text = render_card(args.name, str(args.version), e, cfg)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


def cmd_list(cfg, args) -> int:
    reg = load_registry(cfg)
    for name in sorted(reg["models"]):
        if args.name and name != args.name:
            continue
        for v, e in sorted(reg["models"][name]["versions"].items(), key=lambda kv: kv[0]):
            print(f"{name}\tv{v}\t{e['stage']}\t{e['artifact']['sha256'][:12]}\t{e['owner_role']}")
    return 0


VAR = re.compile(r"\{\{\s*([a-z0-9_]+)\s*\}\}")


def render_strict(value, variables: dict):
    if isinstance(value, str):
        def sub(m):
            if m.group(1) not in variables:
                raise BadInput(f"preset uses unknown variable {{{{{m.group(1)}}}}}")
            return str(variables[m.group(1)])
        return VAR.sub(sub, value)
    if isinstance(value, list):
        return [render_strict(v, variables) for v in value]
    if isinstance(value, dict):
        return {k: render_strict(v, variables) for k, v in value.items()}
    return value


def export_preset(cfg, name: str, version: str, vendor: str) -> dict:
    if not re.fullmatch(r"[a-z0-9-]+", vendor):
        raise BadInput("bad vendor name")
    preset_path = HERE / vendor / "preset.json"
    if not preset_path.exists():
        raise BadInput(f"no preset for vendor '{vendor}' ({preset_path})")
    preset = load_json(preset_path, "preset")
    reg = load_registry(cfg)
    e = get_version(reg, name, version)
    variables = {
        "name": name, "version": version, "stage": e["stage"], "owner_role": e["owner_role"],
        "artifact_file": e["artifact"]["file"], "artifact_sha256": e["artifact"]["sha256"],
        "data_sha256": e["data_fingerprint"]["sha256"],
        "metrics_json": json.dumps(e["metrics"], sort_keys=True, separators=(",", ":")),
        "params_json": json.dumps(e["params"], sort_keys=True, separators=(",", ":")),
    }
    return {"vendor": vendor, "executed": False, "notes": preset.get("notes", ""),
            "mapping": preset.get("mapping", {}),
            "commands": render_strict(preset.get("commands", []), variables)}


def cmd_export(cfg, args) -> int:
    out = export_preset(cfg, args.name, str(args.version), args.vendor)
    print(json.dumps(out, indent=2))
    print("# NOT EXECUTED: review the argv above, fill <placeholders>, run it yourself.", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="file-based model registry with gated promotion")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--config", required=True)
        p.add_argument("--name", required=True)
        return p
    r = common(sub.add_parser("register"))
    r.add_argument("--version", required=True)
    r.add_argument("--artifact", required=True)
    r.add_argument("--data", action="append", required=True)
    r.add_argument("--metrics", required=True)
    r.add_argument("--params")
    r.add_argument("--owner-role", required=True)
    p = common(sub.add_parser("promote"))
    p.add_argument("--version", required=True)
    p.add_argument("--stage", required=True, choices=STAGES)
    p.add_argument("--by", required=True)
    p.add_argument("--note")
    c = common(sub.add_parser("card"))
    c.add_argument("--version", required=True)
    c.add_argument("--out")
    v = common(sub.add_parser("verify"))
    g = v.add_mutually_exclusive_group(required=True)
    g.add_argument("--version")
    g.add_argument("--stage", choices=STAGES)
    h = v.add_mutually_exclusive_group(required=True)
    h.add_argument("--deployed-hash")
    h.add_argument("--deployed-file")
    lst = sub.add_parser("list")
    lst.add_argument("--config", required=True)
    lst.add_argument("--name")
    e = common(sub.add_parser("export"))
    e.add_argument("--version", required=True)
    e.add_argument("--vendor", required=True, choices=("mlflow", "sagemaker", "vertex", "azure-ml"))
    return ap


def main(argv=None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    try:
        cfg = load_config(args.config)
        return {"register": cmd_register, "promote": cmd_promote, "card": cmd_card, "verify": cmd_verify,
                "list": cmd_list, "export": cmd_export}[args.cmd](cfg, args)
    except BadInput as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
