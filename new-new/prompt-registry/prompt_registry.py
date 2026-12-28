#!/usr/bin/env python3
"""prompt_registry.py - versioned prompt files, strict rendering, and an "evaluated" pin CI can check.

Answers "is the prompt running in production the exact prompt that passed evaluation?". Prompts
are plain Markdown files with a small front matter. The lock file records each prompt's sha256 and
the sha256 that last passed evaluation. `verify` fails when they differ, so an edited prompt cannot
reach production without being evaluated again. This is the report-pin certify/decertify model
applied to prompts: nothing re-certifies itself; mark-evaluated is explicit, dated and attributed.

Prompt file (prompts/<name>.md):
    ---
    id: triage-summary
    version: 1.2.0
    model_hint: claude-sonnet-5-5
    vars: ticket_text, audience
    output_schema: schemas/triage.schema.json
    owner_role: prompt-owner
    ---
    Summarise for {{audience}}:
    {{ticket_text}}

Rendering is strict: a declared var not supplied, a supplied var not declared, a placeholder not
declared, or a declared var never used is an ERROR. Values are inserted once and never re-rendered,
so a value containing "{{x}}" stays literal.

Usage:
    python prompt_registry.py list   [--dir prompts] [--lock prompts.lock.json]
    python prompt_registry.py render --id ID [--var k=v ...] [--vars-json vars.json] [--json]
    python prompt_registry.py lock
    python prompt_registry.py mark-evaluated --id ID --by NAME --eval-run DIR [--sha EXPECTED]
    python prompt_registry.py verify          (CI: exit 1 if any prompt differs from its evaluated sha)
    python prompt_registry.py diff   --id ID  (current vs the evaluated snapshot)

Inputs:
    --dir        prompts folder (default: prompts beside --lock, else ./prompts)
    --lock       lock file (default prompts.lock.json beside the prompts folder)
    snapshots    <lock folder>/.prompt-snapshots/<sha256>.md, written by mark-evaluated (for diff)

Outputs:
    prompts.lock.json  {"prompts": {id: {file, version, sha256, locked_at, evaluated_sha256,
                        evaluated_at, evaluated_by, evaluation_ref}}}

Exit codes: 0 ok, 1 verify finding / refused mark, 2 bad input (lint error, unknown id, bad vars).
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import importlib
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
FRONT_KEYS = ("id", "version", "model_hint", "vars", "output_schema", "owner_role")
REQUIRED_KEYS = ("id", "version")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


class PromptError(ValueError):
    pass


_LIB: Dict[str, object] = {}


def _version_lock():
    """content-pins' version_lock, found by registry name and imported on first use.
    A missing content-pins raises LookupError."""
    if "version_lock" not in _LIB:
        folder = str(resolve("content-pins", start=HERE))
        if folder not in sys.path:
            sys.path.insert(0, folder)
        _LIB["version_lock"] = importlib.import_module("content_pins.version_lock")
    return _LIB["version_lock"]


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize(text: str) -> str:
    """Hash input: line endings normalised (git autocrlf must not change the sha), BOM dropped."""
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


class Prompt:
    def __init__(self, path: Path):
        self.path = path
        raw = normalize(path.read_text(encoding="utf-8"))
        self.sha256 = sha256_text(raw)
        self.text = raw
        self.meta, self.body = parse_front_matter(raw, path)
        self.id = self.meta["id"]
        self.version = self.meta["version"]
        self.vars = [v.strip() for v in self.meta.get("vars", "").split(",") if v.strip()]

    def lint(self) -> List[str]:
        errs = []
        if not ID_RE.match(self.id):
            errs.append(f"{self.path.name}: id {self.id!r} must be lower-case kebab/dot form")
        used = set(PLACEHOLDER.findall(self.body))
        declared = set(self.vars)
        if len(declared) != len(self.vars):
            errs.append(f"{self.id}: duplicate names in vars")
        for v in sorted(used - declared):
            errs.append(f"{self.id}: placeholder {{{{{v}}}}} is not declared in vars")
        for v in sorted(declared - used):
            errs.append(f"{self.id}: var {v!r} is declared but never used")
        return errs

    def render(self, values: Dict[str, object]) -> str:
        errs = self.lint()
        missing = [v for v in self.vars if v not in values]
        extra = [k for k in values if k not in self.vars]
        if missing:
            errs.append(f"{self.id}: missing vars: {', '.join(missing)}")
        if extra:
            errs.append(f"{self.id}: unexpected vars: {', '.join(sorted(extra))}")
        if errs:
            raise PromptError("; ".join(errs))
        return PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), self.body)


def parse_front_matter(text: str, path: Path):
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        raise PromptError(f"{path.name}: must start with a '---' front matter block")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise PromptError(f"{path.name}: front matter is not closed with '---'")
    meta: Dict[str, str] = {}
    for n, line in enumerate(lines[1:end], 2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            raise PromptError(f"{path.name}:{n}: expected 'key: value'")
        k, v = line.split(":", 1)
        k = k.strip()
        if k not in FRONT_KEYS:
            raise PromptError(f"{path.name}:{n}: unknown front matter key {k!r} (allowed: {', '.join(FRONT_KEYS)})")
        if k in meta:
            raise PromptError(f"{path.name}:{n}: duplicate key {k!r}")
        meta[k] = v.strip()
    for k in REQUIRED_KEYS:
        if not meta.get(k):
            raise PromptError(f"{path.name}: front matter needs {k!r}")
    body = "\n".join(lines[end + 1:])
    return meta, body.lstrip("\n")


_REF_RE = re.compile(r"^llm-eval:[0-9a-f]{64}$")


def check_eval_run(run_dir, pid: str, prompt_sha: str) -> str:
    """Return the evaluation_ref for a passing llm-eval run of this prompt, or raise RuntimeError.

    Every case for the prompt must carry prompt_sha256 equal to prompt_sha, so a run of an
    older text cannot certify the edited one."""
    run_dir = Path(run_dir)
    try:
        manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        raw = (run_dir / "results.jsonl").read_bytes()
    except (OSError, ValueError) as e:
        raise RuntimeError(f"{run_dir}: cannot read llm-eval run.json and results.jsonl ({e})")
    want = manifest.get("results_sha256") if isinstance(manifest, dict) else None
    got = hashlib.sha256(raw).hexdigest()
    if want != got:
        raise RuntimeError(f"{run_dir}: results.jsonl sha256 {got[:12]} does not match run.json results_sha256 "
                           f"{str(want)[:12]}; the results were changed after the run")
    cases = []
    for line in raw.decode("utf-8").splitlines():
        if line.strip():
            try:
                row = json.loads(line)
            except ValueError as e:
                raise RuntimeError(f"{run_dir}: results.jsonl has an unreadable line ({e})")
            if isinstance(row, dict) and row.get("prompt_id") == pid:
                cases.append(row)
    if not cases:
        raise RuntimeError(f"{pid}: no case for this prompt in {run_dir}")
    other = sorted({str(c.get("prompt_sha256")) for c in cases if c.get("prompt_sha256") != prompt_sha})
    if other:
        raise RuntimeError(f"{pid}: {run_dir} evaluated prompt sha {', '.join(o[:12] for o in other)}, but the "
                           f"current prompt sha is {prompt_sha[:12]}; the prompt changed after the run - re-run it")
    failed = [c.get("id") for c in cases if c.get("pass") is not True]
    if failed:
        raise RuntimeError(f"{pid}: {len(failed)} case(s) did not pass in {run_dir}: {', '.join(map(str, failed[:5]))}")
    return f"llm-eval:{got}"


class Registry:
    def __init__(self, prompts_dir, lock_path=None):
        self.dir = Path(prompts_dir)
        self.lock_path = Path(lock_path) if lock_path else self.dir.parent / "prompts.lock.json"
        self.snap_dir = self.lock_path.parent / ".prompt-snapshots"
        if not self.dir.is_dir():
            raise PromptError(f"prompts folder not found: {self.dir}")
        self.prompts: Dict[str, Prompt] = {}
        for f in sorted(self.dir.glob("*.md")):
            p = Prompt(f)
            if p.id in self.prompts:
                raise PromptError(f"duplicate prompt id {p.id!r} in {f.name} and {self.prompts[p.id].path.name}")
            self.prompts[p.id] = p
        self.lock = self._read_lock()

    def _read_lock(self) -> dict:
        if not self.lock_path.is_file():
            return {"version": 1, "prompts": {}}
        try:
            data = json.loads(self.lock_path.read_text(encoding="utf-8"))
        except ValueError as e:
            raise PromptError(f"lock file is not valid JSON: {e}")
        data.setdefault("prompts", {})
        return data

    def save_lock(self):
        self.lock_path.write_text(json.dumps(self.lock, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def get(self, pid: str) -> Prompt:
        if pid not in self.prompts:
            raise PromptError(f"unknown prompt id {pid!r}; known: {', '.join(sorted(self.prompts)) or '(none)'}")
        return self.prompts[pid]

    def render(self, pid: str, values: Dict[str, object]) -> str:
        return self.get(pid).render(values)

    def status(self, pid: str) -> str:
        p, entry = self.get(pid), self.lock["prompts"].get(pid)
        if not entry:
            return "unlocked"
        if entry.get("sha256") != p.sha256:
            return "lock-stale"
        if not entry.get("evaluated_sha256"):
            return "never-evaluated"
        if entry["evaluated_sha256"] != p.sha256:
            return "changed-since-evaluation"
        return "evaluated"

    def _digests(self) -> Dict[str, str]:
        """pid -> sha256 for every prompt, through version_lock.lock_entries so one identity cannot carry
        two contents. The identity is (id, version); the digest is the bare sha256 hex this module has always locked."""
        vl = _version_lock()
        items = [vl.Item(pid, str(p.version), p.text) for pid, p in self.prompts.items()]
        try:
            entries = vl.lock_entries(items, digest_of=lambda text: sha256_text(normalize(text)))
        except ValueError as e:  # ground_rules InputError, DuplicateName included
            raise PromptError(str(e))
        return {pid: entries[item.entry_id] for pid, item in zip(self.prompts, items)}

    def _entry_id(self, pid: str, version) -> str:
        return _version_lock().Item(pid, str(version), None).entry_id

    def _stale(self) -> set:
        """The ids whose file differs from the lock: changed in place under one version, or, because the
        version is part of the identity, a locked (id, version) removed and a new one added for the same id."""
        vl = _version_lock()
        current = {self._entry_id(pid, p.version): p.sha256 for pid, p in self.prompts.items()}
        by_entry = {self._entry_id(pid, p.version): pid for pid, p in self.prompts.items()}
        locked = {}
        for pid, e in self.lock["prompts"].items():
            if not e:
                continue          # status() reads an empty entry as "unlocked"
            eid = self._entry_id(pid, e.get("version"))
            locked[eid] = e.get("sha256") if isinstance(e.get("sha256"), str) else ""
            by_entry.setdefault(eid, pid)
        if not current:
            # version_lock reads an empty current as INCONCLUSIVE. For this registry nothing read is the
            # existing behaviour: with no lock entries there is nothing to flag, and with entries verify
            # reports each as "prompt file is gone". So the lock is not consulted.
            return set()
        report = vl.check(current, locked)
        stale = {by_entry[c.entry_id] for c in report.of_kind(vl.CHANGED_IN_PLACE)}
        gone = {by_entry[c.entry_id] for c in report.of_kind(vl.REMOVED)}
        added = {by_entry[c.entry_id] for c in report.of_kind(vl.ADDED)}
        return stale | (gone & added)

    def lock_all(self) -> List[str]:
        changes = []
        digests = self._digests()
        for pid, p in self.prompts.items():
            entry = self.lock["prompts"].setdefault(pid, {})
            if entry.get("sha256") != digests[pid]:
                changes.append(f"{pid}: {(entry.get('sha256') or 'new')[:12]} -> {digests[pid][:12]}")
                entry.update({"sha256": digests[pid], "locked_at": now()})
            entry["file"] = p.path.name
            entry["version"] = p.version
            for k in ("evaluated_sha256", "evaluated_at", "evaluated_by", "evaluation_ref"):
                entry.setdefault(k, None)
        for pid in sorted(set(self.lock["prompts"]) - set(self.prompts)):
            changes.append(f"{pid}: removed (file gone)")
            del self.lock["prompts"][pid]
        self.save_lock()
        return changes

    def mark_evaluated(self, pid: str, by: str, eval_run, expected_sha: Optional[str] = None) -> dict:
        p = self.get(pid)
        if not by or not by.strip():
            raise PromptError("--by is required: evaluation is an attributed act")
        ref = check_eval_run(eval_run, pid, p.sha256)
        if expected_sha and not p.sha256.startswith(expected_sha):
            raise RuntimeError(f"{pid}: current sha {p.sha256[:12]} is not the evaluated sha "
                               f"{expected_sha[:12]}; the prompt changed after evaluation - re-run it")
        lint = p.lint()
        if lint:
            raise PromptError("; ".join(lint))
        entry = self.lock["prompts"].setdefault(pid, {})
        entry.update({"file": p.path.name, "version": p.version, "sha256": p.sha256,
                      "locked_at": entry.get("locked_at") or now(), "evaluated_sha256": p.sha256,
                      "evaluated_at": now(), "evaluated_by": by.strip(), "evaluation_ref": ref})
        self.snap_dir.mkdir(parents=True, exist_ok=True)
        (self.snap_dir / f"{p.sha256}.md").write_text(p.text, encoding="utf-8")
        self.save_lock()
        return entry

    def verify(self) -> List[str]:
        problems = []
        stale = self._stale()
        for pid, p in sorted(self.prompts.items()):
            problems += p.lint()
            st = "lock-stale" if pid in stale else self.status(pid)
            if st == "unlocked":
                problems.append(f"{pid}: not in the lock file (run lock, then evaluate)")
            elif st == "lock-stale":
                problems.append(f"{pid}: file sha {p.sha256[:12]} differs from lock {self.lock['prompts'][pid]['sha256'][:12]}")
            elif st == "evaluated" and not _REF_RE.match(str(self.lock["prompts"][pid].get("evaluation_ref"))):
                problems.append(f"{pid}: evaluation_ref is not llm-eval:<64 hex>; re-run mark-evaluated with --eval-run")
            elif st == "never-evaluated":
                problems.append(f"{pid}: never evaluated")
            elif st == "changed-since-evaluation":
                e = self.lock["prompts"][pid]
                problems.append(f"{pid}: changed since evaluation (evaluated {e['evaluated_sha256'][:12]} "
                                f"by {e.get('evaluated_by')} at {e.get('evaluated_at')}); re-evaluate")
        for pid in sorted(set(self.lock["prompts"]) - set(self.prompts)):
            problems.append(f"{pid}: in the lock file but the prompt file is gone")
        return problems

    def diff(self, pid: str) -> str:
        p = self.get(pid)
        ev = (self.lock["prompts"].get(pid) or {}).get("evaluated_sha256")
        if not ev:
            return f"{pid}: never evaluated; nothing to diff against"
        if ev == p.sha256:
            return f"{pid}: identical to the evaluated version ({ev[:12]})"
        snap = self.snap_dir / f"{ev}.md"
        if not snap.is_file():
            return f"{pid}: evaluated snapshot {ev[:12]} not found in {self.snap_dir}"
        old = snap.read_text(encoding="utf-8").splitlines(keepends=True)
        new = p.text.splitlines(keepends=True)
        return "".join(difflib.unified_diff(old, new, f"{pid}@evaluated:{ev[:12]}", f"{pid}@current:{p.sha256[:12]}"))


def _vars(args) -> Dict[str, object]:
    out: Dict[str, object] = {}
    if args.vars_json:
        data = json.loads(Path(args.vars_json).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise PromptError("--vars-json must hold a JSON object")
        out.update(data)
    for kv in args.var or []:
        if "=" not in kv:
            raise PromptError(f"--var needs k=v, got {kv!r}")
        k, v = kv.split("=", 1)
        out[k] = v
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Versioned prompts with an evaluated pin.")
    ap.add_argument("--dir")
    ap.add_argument("--lock")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("render")
    r.add_argument("--id", required=True)
    r.add_argument("--var", action="append")
    r.add_argument("--vars-json")
    r.add_argument("--json", action="store_true")
    sub.add_parser("lock")
    m = sub.add_parser("mark-evaluated")
    m.add_argument("--id", required=True, action="append")
    m.add_argument("--by", required=True)
    m.add_argument("--eval-run", required=True, help="llm-eval output folder holding run.json and results.jsonl")
    m.add_argument("--sha")
    sub.add_parser("verify")
    d = sub.add_parser("diff")
    d.add_argument("--id", required=True)
    a = ap.parse_args(argv)
    lock = Path(a.lock) if a.lock else None
    pdir = Path(a.dir) if a.dir else ((lock.parent / "prompts") if lock else Path("prompts"))
    try:
        reg = Registry(pdir, lock)
        if a.cmd == "list":
            for pid, p in sorted(reg.prompts.items()):
                print(f"{pid:<32} v{p.version:<10} {reg.status(pid):<26} {p.path.name}")
            return 0
        if a.cmd == "render":
            p = reg.get(a.id)
            text = p.render(_vars(a))
            if a.json:
                print(json.dumps({"id": p.id, "version": p.version, "sha256": p.sha256,
                                  "status": reg.status(p.id), "model_hint": p.meta.get("model_hint"),
                                  "output_schema": p.meta.get("output_schema"), "text": text}, indent=2))
            else:
                print(text)
            return 0
        if a.cmd == "lock":
            ch = reg.lock_all()
            print("\n".join(ch) if ch else "lock unchanged")
            return 0
        if a.cmd == "mark-evaluated":
            for pid in a.id:
                e = reg.mark_evaluated(pid, a.by, a.eval_run, a.sha)
                print(f"EVALUATED {pid} {e['evaluated_sha256'][:12]} by {e['evaluated_by']}")
            return 0
        if a.cmd == "verify":
            probs = reg.verify()
            for x in probs:
                print(x)
            if not probs:
                print(f"ok: {len(reg.prompts)} prompt(s) match their evaluated sha")
            return 1 if probs else 0
        if a.cmd == "diff":
            print(reg.diff(a.id))
            return 0
    except RuntimeError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    except (PromptError, OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
