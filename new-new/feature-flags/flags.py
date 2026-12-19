#!/usr/bin/env python3
"""flags.py - evaluate feature flags from a local JSON file: per-env overrides, stable percentage
rollout, allow/deny lists. No network, no service, no SDK.

Answers "is this feature on for this subject, in this environment, and why?". The decision is a
pure function of (flags file, env, flag name, subject id), so the same inputs give the same answer
on every machine and in every language that implements the same bucket rule (see js/flags.js).

Evaluation order (first match wins):
    1. flag not defined            -> off, reason "undefined"   (fail closed; never raises at runtime)
    2. enabled == false            -> off, reason "killed"      (kill switch, after env overrides)
    3. subject in denylist         -> off, reason "denylist"
    4. subject in allowlist        -> on,  reason "allowlist"
    5. rollout_percent set and a subject is given:
         bucket(flag, subject) < rollout_percent * 100  -> on, reason "rollout"
         otherwise                                      -> default, reason "rollout-miss"
    6. otherwise                   -> default, reason "default"

Bucket rule (shared with js/flags.js - change both or neither):
    bucket = int(sha256("<flag>:<subject>").hexdigest()[:8], 16) % 10000      # 0..9999
so 12.5 percent means buckets 0..1249. Raising the percentage only ever adds subjects.

Per-env overrides: flags.<name>.env.<env> is shallow-merged over the flag's base fields, so prod
can pin rollout_percent to 0 while dev runs at 100.

Usage:
    python flags.py eval  --flags flags.json --env prod --flag new-checkout --subject user-42 [--json]
    python flags.py list  --flags flags.json --env prod [--json]
    python flags.py bucket --flag new-checkout --subject user-42

    library:
        from flags import Flags
        ff = Flags.load("flags.json", env="prod")
        if ff.enabled("new-checkout", subject="user-42"): ...

Inputs:
    --flags    flags JSON (see feature-flags.example.json)
    --env      environment name whose overrides apply (default: base values only)
    --flag     flag name;  --subject  stable subject id (user id, tenant id, device id)

Outputs:
    eval prints "on|off  <flag>  reason=<reason> bucket=<n>"; --json prints the decision object.

Exit codes: 0 evaluated (eval: flag on), 1 eval: flag off, 2 bad input or config.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

BUCKETS = 10000
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
ALLOWED_FIELDS = {"owner", "description", "expires", "default", "enabled", "rollout_percent",
                  "allowlist", "denylist", "env", "created", "ticket"}
OVERRIDABLE = {"default", "enabled", "rollout_percent", "allowlist", "denylist"}


class FlagConfigError(ValueError):
    """The flags file is malformed. Raised at load time so a bad file fails before any decision."""


def bucket(flag: str, subject: str) -> int:
    digest = hashlib.sha256(f"{flag}:{subject}".encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % BUCKETS


def _check_flag(name: str, spec: Any) -> List[str]:
    errs = []
    if not NAME_RE.match(name):
        errs.append(f"{name}: name must match {NAME_RE.pattern}")
    if not isinstance(spec, dict):
        return errs + [f"{name}: definition must be an object"]
    unknown = set(spec) - ALLOWED_FIELDS
    if unknown:
        errs.append(f"{name}: unknown field(s) {sorted(unknown)}")
    layers = [("", spec)]
    env = spec.get("env", {})
    if not isinstance(env, dict):
        errs.append(f"{name}: env must be an object of env-name -> overrides")
        env = {}
    for env_name, ov in env.items():
        if not isinstance(ov, dict):
            errs.append(f"{name}: env.{env_name} must be an object")
            continue
        bad = set(ov) - OVERRIDABLE
        if bad:
            errs.append(f"{name}: env.{env_name} may only override {sorted(OVERRIDABLE)}, not {sorted(bad)}")
        layers.append((f"env.{env_name}.", ov))
    for prefix, layer in layers:
        for key in ("default", "enabled"):
            if key in layer and not isinstance(layer[key], bool):
                errs.append(f"{name}: {prefix}{key} must be true or false")
        if "rollout_percent" in layer:
            p = layer["rollout_percent"]
            if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 100:
                errs.append(f"{name}: {prefix}rollout_percent must be a number 0..100")
        for key in ("allowlist", "denylist"):
            if key in layer and not (isinstance(layer[key], list) and all(isinstance(s, str) for s in layer[key])):
                errs.append(f"{name}: {prefix}{key} must be a list of strings")
    return errs


def validate(doc: Any) -> List[str]:
    if not isinstance(doc, dict) or not isinstance(doc.get("flags"), dict):
        return ['top level must be {"flags": {<name>: {...}}}']
    errs: List[str] = []
    for name, spec in doc["flags"].items():
        errs.extend(_check_flag(name, spec))
    return errs


class Flags:
    def __init__(self, doc: Dict[str, Any], env: Optional[str] = None):
        errs = validate(doc)
        if errs:
            raise FlagConfigError("; ".join(errs))
        self.doc = doc
        self.env = env

    @classmethod
    def load(cls, path: str, env: Optional[str] = None) -> "Flags":
        try:
            doc = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise FlagConfigError(f"cannot read {path}: {exc}") from exc
        return cls(doc, env)

    def names(self) -> List[str]:
        return sorted(self.doc["flags"])

    def resolved(self, name: str) -> Optional[Dict[str, Any]]:
        spec = self.doc["flags"].get(name)
        if spec is None:
            return None
        out = {k: v for k, v in spec.items() if k != "env"}
        if self.env:
            out.update(spec.get("env", {}).get(self.env, {}))
        return out

    def evaluate(self, name: str, subject: Optional[str] = None) -> Dict[str, Any]:
        spec = self.resolved(name)
        result: Dict[str, Any] = {"flag": name, "env": self.env, "subject": subject,
                                  "on": False, "reason": "undefined", "bucket": None}
        if spec is None:
            return result
        default = bool(spec.get("default", False))
        if subject is not None:
            result["bucket"] = bucket(name, subject)
        if spec.get("enabled", True) is False:
            result["reason"] = "killed"
        elif subject is not None and subject in spec.get("denylist", []):
            result["reason"] = "denylist"
        elif subject is not None and subject in spec.get("allowlist", []):
            result.update(on=True, reason="allowlist")
        elif subject is not None and "rollout_percent" in spec:
            hit = result["bucket"] < int(round(float(spec["rollout_percent"]) * 100))
            result.update(on=True if hit else default, reason="rollout" if hit else "rollout-miss")
        else:
            result.update(on=default, reason="default")
        return result

    def enabled(self, name: str, subject: Optional[str] = None) -> bool:
        return bool(self.evaluate(name, subject)["on"])


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Evaluate local feature flags.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("eval")
    e.add_argument("--flags", required=True)
    e.add_argument("--env")
    e.add_argument("--flag", required=True)
    e.add_argument("--subject")
    e.add_argument("--json", action="store_true")
    ls = sub.add_parser("list")
    ls.add_argument("--flags", required=True)
    ls.add_argument("--env")
    ls.add_argument("--json", action="store_true")
    b = sub.add_parser("bucket")
    b.add_argument("--flag", required=True)
    b.add_argument("--subject", required=True)
    args = ap.parse_args(argv)

    if args.cmd == "bucket":
        print(bucket(args.flag, args.subject))
        return 0
    try:
        ff = Flags.load(args.flags, env=args.env)
    except FlagConfigError as exc:
        print(f"flags: {exc}", file=sys.stderr)
        return 2
    if args.cmd == "list":
        rows = [dict(name=n, **{k: v for k, v in (ff.resolved(n) or {}).items()
                                if k in ("owner", "expires", "enabled", "default", "rollout_percent")})
                for n in ff.names()]
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            for r in rows:
                print(f"{r['name']:<32} owner={r.get('owner', '-')} expires={r.get('expires', '-')} "
                      f"enabled={r.get('enabled', True)} default={r.get('default', False)} "
                      f"rollout={r.get('rollout_percent', '-')}")
        return 0
    res = ff.evaluate(args.flag, args.subject)
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"{'on ' if res['on'] else 'off'}  {args.flag}  reason={res['reason']} bucket={res['bucket']}")
    return 0 if res["on"] else 1


if __name__ == "__main__":
    sys.exit(main())
