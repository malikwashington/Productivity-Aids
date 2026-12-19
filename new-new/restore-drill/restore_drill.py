#!/usr/bin/env python3
"""restore_drill.py - run a backup restore drill, time it against RPO/RTO, keep tamper-evident results.

Answers "if we had to restore today, would it work, and how long would it take?". A backup nobody
has restored is a hope, not a control. A drill plan names the source, a scratch target in the SAME
tenant and env (so a drill never moves data across a boundary, and never restores over the source),
the restore commands, how to verify the copy, and the objectives. The tool runs it, times every
step, measures recovery time and data loss, and appends the result to a sha256-chained log, so a
missing or edited drill shows up.

Usage:
    python restore_drill.py run     --plan drill.json [--apply] [--cleanup] [--log drills.jsonl] [--presets-dir .]
    python restore_drill.py report  --log drills.jsonl [--out drills.md]
    python restore_drill.py verify-log --log drills.jsonl

Inputs:
    drill plan (restore-drill.example.json):
      drill_id, source {name, tenant, env}, target {name, tenant, env, scratch: true},
      objectives {rpo_minutes, rto_minutes}, restore_point (ISO-8601 or "latest"),
      preset "aws/rds-pitr" + params (vendor command presets), steps / verify / cleanup lists.
      step: {name, argv, timeout_s, capture {var, json_key}, until {stdout_equals, fail_stdout,
             interval_s, max_s}}
      verify: {type: row_counts, source_argv, target_argv, tolerance} | {type: command, argv, expect_exit}
      rpo_probe: {argv} prints the newest data timestamp in the restored copy (ISO-8601)
    Commands are argv lists run WITHOUT a shell. {{placeholders}} come from params, captures and
    builtins (source, target, tenant, env, restore_point, drill_date); an unknown one is an error.

Outputs:
    run     preview (default): every command, rendered; nothing executes and nothing is logged.
            --apply: executes, prints a timed summary, appends one record to --log.
    report  Markdown summary of every drill in the log, with chain status.

Exit codes: 0 drill passed (or preview ok / log intact), 1 drill failed (step, verification or
objective) or log chain broken, 2 bad plan - including a target outside the source's tenant/env.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
VAR = re.compile(r"\{\{(\w+)\}\}")
SECRET_FLAG = re.compile(r"^--?(password|master-user-password|admin-password|secret|token|key)$", re.I)
SECRET_INLINE = re.compile(r"(password|passwd|secret|token|apikey|api_key)=([^&\s]+)", re.I)


class PlanError(Exception):
    pass


class SubprocessRunner:
    """Runs argv without a shell. Tests inject a fake with the same `run` signature."""

    def run(self, argv: List[str], timeout: Optional[float]) -> Tuple[int, str, str]:
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
            return p.returncode, p.stdout, p.stderr
        except FileNotFoundError:
            return 127, "", f"command not found: {argv[0]}"
        except subprocess.TimeoutExpired:
            return 124, "", f"timed out after {timeout}s"


# ---------------------------------------------------------------- plan
def load_plan(path: str, presets_dir: Path) -> Dict[str, Any]:
    try:
        plan = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise PlanError(f"{path}: {exc}")
    for k in ("drill_id", "source", "target", "objectives"):
        if not plan.get(k):
            raise PlanError(f"plan is missing {k!r}")
    src, tgt = plan["source"], plan["target"]
    for side, d in (("source", src), ("target", tgt)):
        for k in ("name", "tenant", "env"):
            if not d.get(k):
                raise PlanError(f"{side}.{k} is required")
    if (src["tenant"], src["env"]) != (tgt["tenant"], tgt["env"]):
        raise PlanError(f"target {tgt['tenant']}/{tgt['env']} is not in the source's tenant/env "
                        f"{src['tenant']}/{src['env']}: a drill never moves data across that boundary")
    if tgt["name"] == src["name"]:
        raise PlanError("target name equals source name: a drill restores to scratch, never over the source")
    if tgt.get("scratch") is not True:
        raise PlanError("target.scratch must be true (the target is disposable and holds no live traffic)")
    obj = plan["objectives"]
    for k in ("rpo_minutes", "rto_minutes"):
        if not isinstance(obj.get(k), (int, float)) or obj[k] <= 0:
            raise PlanError(f"objectives.{k} must be a positive number")
    if plan.get("preset"):
        merge_preset(plan, presets_dir)
    if not plan.get("steps"):
        raise PlanError("no restore steps (give steps, or a preset)")
    for phase in ("steps", "verify", "cleanup"):
        for s in plan.get(phase) or []:
            argvs = [s.get(k) for k in ("argv", "source_argv", "target_argv") if s.get(k) is not None]
            if not argvs or any(not isinstance(a, list) or not a or not all(isinstance(x, str) for x in a) for a in argvs):
                raise PlanError(f"{phase} {s.get('name', '?')!r}: argv must be a non-empty list of strings")
    return plan


def merge_preset(plan: Dict[str, Any], presets_dir: Path) -> None:
    vendor, _, name = plan["preset"].partition("/")
    path = presets_dir / vendor / "presets.json"
    try:
        presets = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PlanError(f"preset file {path}: {exc}")
    if name not in presets:
        raise PlanError(f"preset {plan['preset']!r} not found; have {sorted(k for k in presets if not k.startswith('_'))}")
    p = presets[name]
    missing = [k for k in p.get("params", []) if k not in (plan.get("params") or {})]
    if missing:
        raise PlanError(f"preset {plan['preset']} needs params {missing}")
    for phase in ("steps", "verify", "cleanup"):
        plan[phase] = list(p.get(phase, [])) + list(plan.get(phase) or [])
    if p.get("rpo_probe") and not plan.get("rpo_probe"):
        plan["rpo_probe"] = p["rpo_probe"]


def builtins(plan: Dict[str, Any], today: str) -> Dict[str, str]:
    return {"source": plan["source"]["name"], "target": plan["target"]["name"],
            "tenant": plan["source"]["tenant"], "env": plan["source"]["env"],
            "restore_point": str(plan.get("restore_point", "latest")), "drill_date": today,
            "drill_id": plan["drill_id"], **{k: str(v) for k, v in (plan.get("params") or {}).items()}}


def render(argv: List[str], values: Dict[str, str], pending: set) -> List[str]:
    def sub(m):
        k = m.group(1)
        if k in values:
            return values[k]
        if k in pending:
            return m.group(0)
        raise PlanError(f"unknown placeholder {{{{{k}}}}} in {argv!r}")
    return [VAR.sub(sub, a) for a in argv]


def redact(argv: List[str]) -> List[str]:
    out, hide = [], False
    for a in argv:
        if hide:
            out.append("***")
            hide = False
            continue
        if SECRET_FLAG.match(a):
            hide = True
        elif "=" in a and SECRET_FLAG.match(a.split("=", 1)[0]):
            a = a.split("=", 1)[0] + "=***"
        out.append(SECRET_INLINE.sub(lambda m: m.group(1) + "=***", a))
    return out


# ---------------------------------------------------------------- run
def parse_counts(text: str) -> Dict[str, int]:
    """Lines of `name count`, `name,count` or `name|count`; headers and junk are ignored."""
    counts = {}
    for line in text.splitlines():
        parts = [p.strip() for p in re.split(r"[,\t|]|\s{1,}", line.strip()) if p.strip()]
        if len(parts) >= 2 and re.fullmatch(r"-?\d+", parts[-1]):
            counts[parts[0]] = int(parts[-1])
    return counts


def parse_ts(text: str) -> dt.datetime:
    s = text.strip().splitlines()[-1].strip() if text.strip() else ""
    s = s.replace("Z", "+00:00").replace(" ", "T", 1)
    t = dt.datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


class Drill:
    def __init__(self, plan, runner, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.timezone.utc),
                 sleep: Callable[[float], None] = time.sleep):
        self.plan, self.runner, self.clock, self.now, self.sleep = plan, runner, clock, now, sleep
        self.started_at = now()
        self.values = builtins(plan, self.started_at.date().isoformat())
        self.pending = {s["capture"]["var"] for s in plan.get("steps", []) if s.get("capture")}

    def preview(self) -> List[str]:
        lines = []
        for phase in ("steps", "verify", "cleanup"):
            for s in self.plan.get(phase) or []:
                for k in ("argv", "source_argv", "target_argv"):
                    if s.get(k):
                        lines.append(f"[{phase}] {s.get('name', '')}: {shlex.join(redact(render(s[k], self.values, self.pending)))}")
        if self.plan.get("rpo_probe"):
            lines.append(f"[rpo] {shlex.join(redact(render(self.plan['rpo_probe']['argv'], self.values, self.pending)))}")
        return lines

    def _exec(self, step, key="argv") -> Dict[str, Any]:
        argv = render(step[key], self.values, set())
        t0 = self.clock()
        until = step.get("until")
        attempts = 0
        while True:
            attempts += 1
            rc, out, err = self.runner.run(argv, step.get("timeout_s", 3600))
            if not until or rc != 0:
                break
            got = out.strip()
            if got in (until.get("fail_stdout") or []):
                rc, err = 1, f"reported {got}"
                break
            if got == until.get("stdout_equals"):
                break
            if self.clock() - t0 >= until.get("max_s", 3600):
                rc, err = 124, f"still {got!r} after {until.get('max_s', 3600)}s"
                break
            self.sleep(until.get("interval_s", 30))
        rec = {"name": step.get("name", argv[0]), "argv": redact(argv), "rc": rc, "attempts": attempts,
               "seconds": round(self.clock() - t0, 3), "stdout_sha256": hashlib.sha256(out.encode()).hexdigest()}
        if rc != 0:
            rec["error"] = (err or "").strip()[-300:]
        if rc == 0 and step.get("capture"):
            cap = step["capture"]
            try:
                doc = json.loads(out)
                for part in cap["json_key"].split("."):
                    doc = doc[part]
                self.values[cap["var"]] = str(doc)
            except (ValueError, KeyError, TypeError):
                rec.update(rc=1, error=f"could not capture {cap['json_key']} from output")
        return rec, out

    def run(self, cleanup: bool = False) -> Dict[str, Any]:
        t_start = self.clock()
        steps, verify, ok = [], [], True
        for s in self.plan["steps"]:
            rec, _ = self._exec(s)
            steps.append(rec)
            if rec["rc"] != 0:
                ok = False
                break
        if ok:
            for v in self.plan.get("verify") or []:
                verify.append(self._verify(v))
        restore_seconds = self.clock() - t_start
        rpo = self._rpo() if ok else {"status": "not_measured"}
        cleaned = [self._exec(c)[0] for c in (self.plan.get("cleanup") or [])] if cleanup else []
        obj = self.plan["objectives"]
        rto_min = round(restore_seconds / 60, 2)
        verdict_parts = {
            "steps": ok,
            "verify": ok and all(v["passed"] for v in verify),
            "rto": rto_min <= obj["rto_minutes"],
            "rpo": rpo.get("status") == "met",
        }
        return {"drill_id": self.plan["drill_id"], "started_at": self.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "source": self.plan["source"], "target": self.plan["target"],
                "restore_point": self.plan.get("restore_point", "latest"),
                "objectives": obj, "rto_minutes": rto_min, "rpo": rpo,
                "steps": steps, "verify": verify, "cleanup": cleaned,
                "checks": verdict_parts, "verdict": "pass" if all(verdict_parts.values()) else "fail"}

    def _verify(self, v) -> Dict[str, Any]:
        kind = v.get("type", "command")
        if kind == "row_counts":
            s_rec, s_out = self._exec(v, "source_argv")
            t_rec, t_out = self._exec(v, "target_argv")
            if s_rec["rc"] or t_rec["rc"]:
                return {"name": v.get("name", "row counts"), "type": kind, "passed": False,
                        "error": s_rec.get("error") or t_rec.get("error")}
            src, tgt = parse_counts(s_out), parse_counts(t_out)
            tol = v.get("tolerance", 0)
            tol_pct = v.get("tolerance_pct", 0)
            diffs = {}
            for table in sorted(set(src) | set(tgt)):
                a, b = src.get(table), tgt.get(table)
                limit = max(tol, (a or 0) * tol_pct / 100)
                if a is None or b is None or abs(a - b) > limit:
                    diffs[table] = {"source": a, "target": b}
            return {"name": v.get("name", "row counts"), "type": kind, "tables": len(set(src) | set(tgt)),
                    "passed": bool(src) and not diffs, "differences": diffs}
        rec, _ = self._exec(v)
        expect = v.get("expect_exit", 0)
        return {"name": rec["name"], "type": kind, "rc": rec["rc"], "passed": rec["rc"] == expect,
                **({"error": rec["error"]} if "error" in rec and rec["rc"] != expect else {})}

    def _rpo(self) -> Dict[str, Any]:
        probe = self.plan.get("rpo_probe")
        if not probe:
            return {"status": "not_measured", "note": "no rpo_probe: data loss was not measured"}
        rec, out = self._exec(probe)
        if rec["rc"]:
            return {"status": "not_measured", "error": rec.get("error")}
        try:
            newest = parse_ts(out)
        except ValueError:
            return {"status": "not_measured", "error": "rpo_probe did not print an ISO-8601 timestamp"}
        rp = self.plan.get("restore_point", "latest")
        ref = self.started_at if rp in (None, "", "latest") else parse_ts(rp)
        lost = max(0.0, (ref - newest).total_seconds() / 60)
        return {"status": "met" if lost <= self.plan["objectives"]["rpo_minutes"] else "missed",
                "data_loss_minutes": round(lost, 2), "newest_data": newest.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "reference": ref.strftime("%Y-%m-%dT%H:%M:%SZ")}


# ---------------------------------------------------------------- log
def _canon(rec: Dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in rec.items() if k != "sha256"}, sort_keys=True, separators=(",", ":"))


def read_log(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def append_log(path: Path, rec: Dict[str, Any]) -> Dict[str, Any]:
    prior = read_log(path)
    rec = dict(rec, seq=len(prior) + 1, prev_sha256=prior[-1]["sha256"] if prior else "0" * 64)
    rec["sha256"] = hashlib.sha256(_canon(rec).encode()).hexdigest()
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, sort_keys=True) + "\n")
    return rec


def verify_chain(records: List[Dict[str, Any]]) -> List[str]:
    problems, prev = [], "0" * 64
    for i, r in enumerate(records, 1):
        if r.get("prev_sha256") != prev:
            problems.append(f"record {i}: prev_sha256 does not match record {i - 1} (missing or reordered record)")
        if hashlib.sha256(_canon(r).encode()).hexdigest() != r.get("sha256"):
            problems.append(f"record {i} ({r.get('drill_id')}): content does not match its sha256 (edited)")
        if r.get("seq") != i:
            problems.append(f"record {i}: seq is {r.get('seq')}")
        prev = r.get("sha256")
    return problems


def report_md(records: List[Dict[str, Any]], problems: List[str]) -> str:
    lines = ["# Restore drills", "",
             f"{len(records)} drill(s); chain: **{'intact' if not problems else 'BROKEN'}**.", ""]
    lines += [f"- {p}" for p in problems]
    if records:
        lines += ["| # | Date | Drill | Source -> target | RTO min (objective) | Data loss min (RPO) | Verify | Verdict |",
                  "|---|---|---|---|---|---|---|---|"]
        for r in records:
            o, rpo = r["objectives"], r.get("rpo", {})
            loss = rpo.get("data_loss_minutes", "n/m")
            ver = sum(1 for v in r.get("verify", []) if v["passed"])
            lines.append(f"| {r['seq']} | {r['started_at'][:10]} | {r['drill_id']} | {r['source']['name']} -> "
                         f"{r['target']['name']} ({r['source']['tenant']}/{r['source']['env']}) | "
                         f"{r['rto_minutes']} ({o['rto_minutes']}) | {loss} ({o['rpo_minutes']}) | "
                         f"{ver}/{len(r.get('verify', []))} | **{r['verdict']}** |")
        last = {}
        for r in records:
            last[r["drill_id"]] = r
        failing = [d for d, r in last.items() if r["verdict"] != "pass"]
        lines += ["", "Latest result per drill: " + (f"failing: {', '.join(sorted(failing))}" if failing else "all passing") + "."]
    return "\n".join(lines) + "\n"


def summary_lines(res: Dict[str, Any]) -> List[str]:
    out = [f"{s['name']:<28} rc={s['rc']} {s['seconds']:>9.1f}s" + (f"  {s['error']}" if s.get("error") else "")
           for s in res["steps"]]
    out += [f"verify {v['name']:<21} {'pass' if v['passed'] else 'FAIL'}" for v in res["verify"]]
    o = res["objectives"]
    out.append(f"RTO {res['rto_minutes']} min (objective {o['rto_minutes']})  "
               f"RPO {res['rpo'].get('data_loss_minutes', 'not measured')} min (objective {o['rpo_minutes']})")
    out.append(f"verdict: {res['verdict'].upper()}  {res['checks']}")
    return out


def main(argv=None, runner=None, **drill_kw) -> int:
    """`runner` and `drill_kw` (clock, now, sleep) are injection points for tests."""
    ap = argparse.ArgumentParser(description="Backup restore drills with RPO/RTO and a hash-chained log.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--plan", required=True)
    r.add_argument("--apply", action="store_true")
    r.add_argument("--cleanup", action="store_true", help="run the plan's cleanup steps after the drill")
    r.add_argument("--log", default="drills.jsonl")
    r.add_argument("--presets-dir", default=str(HERE))
    rp = sub.add_parser("report")
    rp.add_argument("--log", default="drills.jsonl")
    rp.add_argument("--out")
    vl = sub.add_parser("verify-log")
    vl.add_argument("--log", default="drills.jsonl")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "run":
            plan = load_plan(a.plan, Path(a.presets_dir))
            drill = Drill(plan, runner or SubprocessRunner(), **drill_kw)
            if not a.apply:
                for line in drill.preview():
                    print(line)
                print("preview only: nothing executed, nothing logged (add --apply)")
                return 0
            res = drill.run(cleanup=a.cleanup)
            rec = append_log(Path(a.log), res)
            for line in summary_lines(res):
                print(line)
            print(f"logged as #{rec['seq']} in {a.log} (sha256 {rec['sha256'][:12]})")
            return 0 if res["verdict"] == "pass" else 1
        records = read_log(Path(a.log))
    except (PlanError, ValueError, OSError) as exc:
        print(f"restore_drill: {exc}", file=sys.stderr)
        return 2
    problems = verify_chain(records)
    if a.cmd == "verify-log":
        for p in problems:
            print(p)
        print(f"{len(records)} record(s), chain {'intact' if not problems else 'BROKEN'}")
        return 1 if problems else 0
    md = report_md(records, problems)
    if a.out:
        Path(a.out).write_text(md, encoding="utf-8")
    print(md, end="")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
