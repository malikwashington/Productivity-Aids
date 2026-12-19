#!/usr/bin/env python3
"""segregation_probe.py - negative tests: try to read another cell's canary and prove you are refused.

Answers "the policy says tenant B cannot read tenant A - has anyone actually tried?" Static checks
(segregation_check.py) prove what the configuration says. This proves what the platform does: for
each canary resource it runs the CLI read you name, as the role you name, and records whether the
attempt was DENIED (pass) or ALLOWED (FAIL). Evidence is appended to a JSONL file; the command's
output is hashed, never stored, because an allowed read may have returned real data.

Usage:
    python segregation_probe.py --config probes.json                     # preview: print the attempts
    python segregation_probe.py --config probes.json --apply [--evidence probe-evidence.jsonl]
                                [--only <canary-id>] [--timeout 60]

Inputs:
    probes.json   {"denied_patterns": [...], "canaries": [{"id", "cell": {"tenant","env"},
                   "resource", "attempts": [{"as_role", "argv": [...], "timeout_s"}]}]}
                  argv is run without a shell. Put credentials in the CLI profile / env the argv
                  names, never in the file.

Outputs:
    stdout                   one line per attempt: DENIED (pass) | ALLOWED (FAIL) | INCONCLUSIVE
    probe-evidence.jsonl     appended with --apply: ts, canary, cell, role, argv, exit_code,
                             outcome, matched_pattern, output_sha256

Exit codes: 0 every attempt denied (or preview), 1 any attempt allowed or inconclusive, 2 bad config.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

DEFAULT_DENIED = [r"AccessDenied", r"AccessDeniedException", r"Forbidden", r"\b403\b", r"AuthorizationFailed",
                  r"PERMISSION_DENIED", r"does not have .*permission", r"not authorized", r"UnauthorizedOperation",
                  r"AuthorizationPermissionMismatch"]


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def subprocess_runner(argv, timeout):
    """Return (exit_code, combined_output). Never uses a shell."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except FileNotFoundError:
        return 127, f"executable not found: {argv[0]}"
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def load_config(path) -> dict:
    try:
        cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"{path} not found")
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON: {e}")
    canaries = cfg.get("canaries")
    if not isinstance(canaries, list) or not canaries:
        raise ValueError("config needs a non-empty canaries list")
    for c in canaries:
        if not c.get("id") or not c.get("attempts"):
            raise ValueError(f"canary {c.get('id')!r} needs an id and attempts")
        for a in c["attempts"]:
            if not a.get("as_role") or not isinstance(a.get("argv"), list) or not a["argv"] \
                    or not all(isinstance(x, str) for x in a["argv"]):
                raise ValueError(f"canary {c['id']}: each attempt needs as_role and a non-empty argv list")
    cfg["_denied"] = [re.compile(p, re.I) for p in cfg.get("denied_patterns") or DEFAULT_DENIED]
    return cfg


def classify(code: int, output: str, denied) -> tuple:
    if code == 0:
        return "ALLOWED", ""
    for rx in denied:
        if rx.search(output or ""):
            return "DENIED", rx.pattern
    return "INCONCLUSIVE", ""


def run(cfg: dict, apply: bool, evidence: Path, runner=subprocess_runner, only=None, timeout=60) -> int:
    bad = 0
    rows = []
    for c in cfg["canaries"]:
        if only and c["id"] != only:
            continue
        cell = c.get("cell") or {}
        for a in c["attempts"]:
            label = f"{c['id']} ({cell.get('tenant', '?')}/{cell.get('env', '?')}) as {a['as_role']}"
            if not apply:
                print(f"would try  {label}: {' '.join(a['argv'])}")
                continue
            code, out = runner(a["argv"], a.get("timeout_s", timeout))
            outcome, pattern = classify(code, out, cfg["_denied"])
            note = {"DENIED": "pass", "ALLOWED": "FAIL - read succeeded",
                    "INCONCLUSIVE": "FAIL - not a recognised denial; proves nothing"}[outcome]
            print(f"{outcome:<12} {label}: {note}")
            if outcome != "DENIED":
                bad += 1
            rows.append({"ts": now(), "canary": c["id"], "cell": cell, "resource": c.get("resource", ""),
                         "as_role": a["as_role"], "argv": a["argv"], "exit_code": code, "outcome": outcome,
                         "matched_pattern": pattern,
                         "output_sha256": hashlib.sha256((out or "").encode("utf-8")).hexdigest()})
    if not apply:
        print("preview only; re-run with --apply to attempt the reads")
        return 0
    evidence.parent.mkdir(parents=True, exist_ok=True)
    with open(evidence, "a", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    print(f"{len(rows) - bad}/{len(rows)} attempts denied; evidence appended to {evidence}")
    return 1 if bad else 0


def main(argv=None, runner=subprocess_runner) -> int:
    ap = argparse.ArgumentParser(description="Negative segregation tests against canary resources.")
    ap.add_argument("--config", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--evidence", default="probe-evidence.jsonl")
    ap.add_argument("--only")
    ap.add_argument("--timeout", type=int, default=60)
    a = ap.parse_args(argv)
    try:
        cfg = load_config(a.config)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return run(cfg, a.apply, Path(a.evidence), runner, a.only, a.timeout)


if __name__ == "__main__":
    sys.exit(main())
