#!/usr/bin/env python3
"""deploy_evidence.py - a hash-chained, append-only ledger of who deployed what, where, and on whose approval.

Answers "can you prove who deployed this, what exactly went out, and who approved it beforehand?"
Every deployment appends one JSON line. Each line carries the sha256 of the line before it, so an
edited, deleted or reordered entry breaks the chain and `verify` says where. The change ticket and
the evidence pack are rendered FROM the ledger, so they cannot disagree with it.

    sha256 = sha256(canonical_json(entry without "sha256"))      prev_sha256 = previous entry's sha256

Usage:
    python deploy_evidence.py record  --from-json deploy.json [--ledger evidence/ledger.jsonl]
    python deploy_evidence.py record  --who ci-bot --trigger <user> --committer <user> \
                                      --approver "<user>@2026-01-01T10:00:00Z" --commit <sha> \
                                      --artifact app=<sha256> --artifact-file dist/app.tar.gz \
                                      --plan-file plan.bin --env prod --tenant t1 --change-ref CHG-1
    python deploy_evidence.py collect --platform github-actions|azure-devops|gitlab [--out deploy.json]
    python deploy_evidence.py verify  [--ledger ...]
    python deploy_evidence.py sod     [--ledger ...] [--min-approvers 1] [--change-ref CHG-1]
    python deploy_evidence.py export  --from 2026-01-01 --to 2026-03-31 [--out evidence/export]
    python deploy_evidence.py render-change (--seq N | --change-ref CHG-1) [--change change.json]
    python deploy_evidence.py check   --change change.json
    python deploy_evidence.py packet  --change change.json [--repo .] [--base <ref> --head <ref>]
                                      [--ci results.xml ...] [--attest-dir attest/] [--out evidence]
                                      [--sign-key ~/.ssh/id_ed25519]
    python deploy_evidence.py packet  --verify evidence/<id> [--allowed-signers f --signer-identity id]

Inputs:
    deploy.json    record fields (see deploy-evidence.example.json): who, trigger, committer,
                   approvers [{name, approved_at?, checked_at?}], commit, artifacts [{name, sha256}], plan_sha256,
                   policy_sha256, tests_sha256, env, tenant, deployed_at, change_ref, run_ref,
                   result (e.g. healthy | smoke_failed | rolled_back)
    change.json    id, title, ticket_id, risk, implementation, rollback, test_plan (all required)

Outputs:
    ledger.jsonl                    one entry per deployment (seq, prev_sha256, sha256 added)
    <out>/evidence.md, evidence.csv export pack
    evidence/<id>/                  CHANGE.md, CHANGE.html, git-log.txt, inputs/*, manifest.json
                                    (sha256 per file + seal_sha256), manifest.json.sig if signed

Exit codes: 0 clean, 1 finding (chain break, SoD violation, secret found, missing field, tampered
packet), 2 bad input.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

LEDGER_VERSION = "0.1.0"
GENESIS = "0" * 64
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402
RECORD_FIELDS = ["who", "trigger", "trigger_event", "committer", "approvers", "commit", "artifacts",
                 "plan_sha256", "policy_sha256", "tests_sha256", "env", "tenant", "deployed_at",
                 "change_ref", "run_ref", "result"]
REQUIRED_RECORD = ["who", "env", "deployed_at"]
CHANGE_REQUIRED = ["id", "title", "ticket_id", "risk", "implementation", "rollback", "test_plan"]
SIG_NAMESPACE = "deploy-evidence"

# Small inline secrets scan. Deliberately narrow: it is a tripwire, not a scanner.
SECRET_PATTERNS = [
    ("aws-access-key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("connection-string-key", re.compile(r"(?i)(AccountKey|SharedAccessKey|SharedAccessSignature)=[^;\s\"]{16,}")),
    ("assigned-secret", re.compile(
        r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|client[_-]?secret)\b"
        r"[\"']?\s*[:=]\s*[\"']?[^\s\"',}]{6,}")),
]


class Finding(Exception):
    """A check failed: exit 1."""


class BadInput(Exception):
    """Unusable input: exit 2."""


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def parse_ts(value: str, field: str) -> dt.datetime:
    if not value:
        raise BadInput(f"{field} is empty")
    text = value.strip().replace("Z", "+00:00")
    try:
        ts = dt.datetime.fromisoformat(text)
    except ValueError:
        raise BadInput(f"{field} is not an ISO-8601 timestamp: {value!r}")
    if ts.tzinfo is None:
        raise BadInput(f"{field} has no timezone; use UTC with a Z suffix: {value!r}")
    return ts.astimezone(dt.timezone.utc)


def load_json(path) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise BadInput(f"{path} not found")
    except json.JSONDecodeError as e:
        raise BadInput(f"{path} is not valid JSON: {e}")


def scan_secrets(text: str) -> list:
    """Return the names of the patterns that trip. Never return or print the matched value."""
    return [name for name, rx in SECRET_PATTERNS if rx.search(text)]


# ---------------------------------------------------------------- ledger

def read_ledger(path: Path) -> list:
    if not path.exists():
        return []
    entries = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            raise Finding(f"line {n}: not valid JSON - the ledger has been damaged")
    return entries


def entry_hash(entry: dict) -> str:
    return sha256_text(canonical({k: v for k, v in entry.items() if k != "sha256"}))


_MISSING = "\x00missing"   # a stored digest or link that is absent compares equal to another absent one


def _chain_verify():
    lib = str(resolve("content-pins", start=HERE))
    if lib not in sys.path:
        sys.path.insert(0, lib)
    from content_pins import chain_verify
    return chain_verify


def chain_problems(entries: list) -> list:
    """The ledger's problems, one string per finding. The seq and genesis checks are the ledger's own;
    which entries were edited or do not link to the one before comes from content-pins `chain_verify`
    (line position as the index, the recomputed entry hash as the payload digest)."""
    if not entries:
        return []
    cv = _chain_verify()
    records, edited = [], []
    for n, e in enumerate(entries):
        recomputed = entry_hash(e)
        stored = e.get("sha256")
        link = e.get("prev_sha256")
        records.append(cv.Record(n, recomputed, None if n == 0 else (_MISSING if link is None else link),
                                 _MISSING if stored is None else stored))
        edited.append(stored != recomputed)
    report = cv.verify(records, digest_of=lambda index, payload, previous: payload)
    broken = {}
    for b in report.breaks:
        broken[b.index] = broken.get(b.index, 0) + 1
    problems, expect = [], 1
    for i, e in enumerate(entries, 1):
        seq = e.get("seq")
        if seq != expect:
            kind = "reorder" if isinstance(seq, int) and seq < expect else "gap"
            problems.append(f"line {i}: {kind} - seq {seq}, expected {expect}")
        if (i == 1 and e.get("prev_sha256") != GENESIS) or broken.get(i - 1, 0) > edited[i - 1]:
            problems.append(f"line {i}: break - prev_sha256 does not match the previous entry")
        if edited[i - 1]:
            problems.append(f"line {i}: break - entry content does not match its sha256 (edited)")
        expect = (seq + 1) if isinstance(seq, int) else expect + 1
    return problems


def normalise_record(raw: dict) -> dict:
    unknown = sorted(set(raw) - set(RECORD_FIELDS) - {"recorded_at"})
    if unknown:
        raise BadInput(f"unknown record fields: {', '.join(unknown)}")
    rec = {k: raw.get(k, "") for k in RECORD_FIELDS}
    rec["approvers"] = list(rec["approvers"] or [])
    rec["artifacts"] = list(rec["artifacts"] or [])
    missing = [k for k in REQUIRED_RECORD if not rec[k]]
    if missing:
        raise BadInput(f"record is missing required fields: {', '.join(missing)}")
    if not rec["commit"] and not rec["artifacts"]:
        raise BadInput("record needs a commit, an artifact digest, or both")
    parse_ts(rec["deployed_at"], "deployed_at")
    for a in rec["approvers"]:
        if not isinstance(a, dict) or not a.get("name"):
            raise BadInput("each approver needs {name} and, optionally, approved_at / checked_at")
        for key in ("approved_at", "checked_at"):
            if key in a:
                parse_ts(a[key], f"{key} for {a['name']}")
    for a in rec["artifacts"]:
        if not isinstance(a, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(a.get("sha256", ""))):
            raise BadInput("each artifact needs {name, sha256} with a 64-hex sha256")
    for k in ("plan_sha256", "policy_sha256", "tests_sha256"):
        if rec[k] and not re.fullmatch(r"[0-9a-f]{64}", rec[k]):
            raise BadInput(f"{k} must be a 64-hex sha256")
    return rec


def _ledger_lock(ledger: Path):
    """Hold the ledger lock across the read, the chain check and the append, so concurrent
    recorders cannot both take the same seq and fork the chain."""
    lib = str(resolve("holder-lock", start=HERE))
    if lib not in sys.path:
        sys.path.insert(0, lib)
    from holder_lock.lock import HolderLock
    return HolderLock(ledger.with_name(ledger.name + ".lock"))


def append_record(ledger: Path, raw: dict) -> dict:
    rec = normalise_record(raw)
    tripped = scan_secrets(canonical(rec))
    if tripped:
        raise Finding("refused: the record looks like it contains a secret "
                      f"({', '.join(tripped)}). Nothing was written.")
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with _ledger_lock(ledger):
        entries = read_ledger(ledger)
        problems = chain_problems(entries)
        if problems:
            raise Finding("refused: the existing ledger does not verify - " + problems[0])
        entry = {"ledger_version": LEDGER_VERSION, "seq": len(entries) + 1,
                 "prev_sha256": entries[-1]["sha256"] if entries else GENESIS,
                 "recorded_at": now(), **rec}
        entry["sha256"] = entry_hash(entry)
        with open(ledger, "a", encoding="utf-8", newline="\n") as f:
            f.write(canonical(entry) + "\n")
    return entry


def record_from_flags(a) -> dict:
    rec = {}
    for k in ("who", "trigger", "trigger_event", "committer", "commit", "env", "tenant",
              "change_ref", "run_ref", "plan_sha256", "policy_sha256", "tests_sha256"):
        v = getattr(a, k, None)
        if v:
            rec[k] = v
    rec["deployed_at"] = a.deployed_at or now()
    rec["approvers"] = []
    for item in a.approver or []:
        if "@" not in item:
            raise BadInput(f"--approver must be name@timestamp: {item!r}")
        name, ts = item.rsplit("@", 1)
        rec["approvers"].append({"name": name, "approved_at": ts})
    arts = []
    for item in a.artifact or []:
        if "=" not in item:
            raise BadInput(f"--artifact must be name=sha256: {item!r}")
        name, digest = item.split("=", 1)
        arts.append({"name": name, "sha256": digest.replace("sha256:", "").lower()})
    for p in a.artifact_file or []:
        path = Path(p)
        if not path.is_file():
            raise BadInput(f"--artifact-file {p} not found")
        arts.append({"name": path.name, "sha256": sha256_file(path)})
    rec["artifacts"] = arts
    for flag, field in (("plan_file", "plan_sha256"), ("policy_file", "policy_sha256"),
                        ("tests_file", "tests_sha256")):
        p = getattr(a, flag, None)
        if p:
            if not Path(p).is_file():
                raise BadInput(f"--{flag.replace('_', '-')} {p} not found")
            rec[field] = sha256_file(Path(p))
    return rec


def collect_platform(platform: str, environ=None) -> dict:
    """Map a CI platform's environment variables onto record fields (see ci/<platform>/fields.json)."""
    environ = os.environ if environ is None else environ
    mapping_file = HERE / "ci" / platform / "fields.json"
    if not mapping_file.exists():
        raise BadInput(f"no collector for platform {platform!r} (expected {mapping_file})")
    mapping = load_json(mapping_file)["fields"]
    rec = {}
    for field, sources in mapping.items():
        for src in sources if isinstance(sources, list) else [sources]:
            if src.startswith("literal:"):
                rec[field] = src[len("literal:"):]
                break
            if environ.get(src):
                rec[field] = environ[src]
                break
    rec.setdefault("deployed_at", now())
    return rec


def sod_problems(entries: list, min_approvers: int) -> list:
    out = []
    for e in entries:
        tag = f"seq {e.get('seq')} ({e.get('env')}, {e.get('change_ref') or 'no change_ref'})"
        names = {str(a.get("name", "")).strip().lower() for a in e.get("approvers", [])}
        if len(names) < min_approvers:
            out.append(f"{tag}: {len(names)} distinct approver(s), need {min_approvers}")
        for role in ("committer", "trigger", "who"):
            person = str(e.get(role) or "").strip().lower()
            if person and person in names:
                out.append(f"{tag}: the {role} ({e.get(role)}) is also an approver")
        deployed = parse_ts(e.get("deployed_at", ""), "deployed_at")
        for a in e.get("approvers", []):
            for key, verb in (("approved_at", "approved at"), ("checked_at", "approval checked at")):
                if key in a and parse_ts(a[key], key) > deployed:
                    out.append(f"{tag}: {a.get('name')} {verb} {a[key]}, "
                               f"after the deploy at {e.get('deployed_at')}")
    return out


# ---------------------------------------------------------------- rendering

def md_escape(v) -> str:
    return str(v).replace("|", "\\|").replace("\n", " ")


def approvers_text(e: dict) -> str:
    return "; ".join(f"{a.get('name')} @ {a.get('approved_at') or '(time not given)'}"
                     for a in e.get("approvers", [])) or "(none)"


def artifacts_text(e: dict) -> str:
    return "; ".join(f"{a.get('name')}=sha256:{a.get('sha256')}" for a in e.get("artifacts", [])) or "(none)"


def export_pack(entries: list, chain_ok: bool, start: str, end: str, out: Path) -> tuple:
    lo = parse_ts(start + ("T00:00:00Z" if len(start) == 10 else ""), "--from")
    hi = parse_ts(end + ("T23:59:59Z" if len(end) == 10 else ""), "--to")
    rows = [e for e in entries if lo <= parse_ts(e["deployed_at"], "deployed_at") <= hi]
    out.mkdir(parents=True, exist_ok=True)
    cols = ["seq", "deployed_at", "env", "tenant", "change_ref", "who", "trigger", "committer",
            "commit", "approvers", "artifacts", "plan_sha256", "policy_sha256", "tests_sha256", "sha256"]
    with open(out / "evidence.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for e in rows:
            w.writerow([approvers_text(e) if c == "approvers" else artifacts_text(e) if c == "artifacts"
                        else e.get(c, "") for c in cols])
    sod = sod_problems(rows, 1)
    lines = [f"# Deployment evidence {start} to {end}", "",
             f"- Generated: {now()}", f"- Entries in range: {len(rows)} of {len(entries)}",
             f"- Ledger chain: {'VERIFIED' if chain_ok else 'BROKEN - see verify output'}",
             f"- Ledger head sha256: `{entries[-1]['sha256'] if entries else GENESIS}`",
             f"- Separation-of-duties findings in range: {len(sod)}", "",
             "| seq | deployed_at | env | tenant | change | who | approvers | commit | entry sha256 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for e in rows:
        lines.append("| " + " | ".join(md_escape(x) for x in (
            e["seq"], e["deployed_at"], e["env"], e["tenant"], e["change_ref"], e["who"],
            approvers_text(e), str(e["commit"])[:12], e["sha256"][:16])) + " |")
    if sod:
        lines += ["", "## Separation-of-duties findings", ""] + [f"- {p}" for p in sod]
    lines += ["", "Each row's full record is in the ledger; recompute any entry's sha256 with "
              "`deploy_evidence.py verify`."]
    (out / "evidence.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return rows, sod


def render_change(entry: dict, change: dict, chain_ok: bool) -> str:
    c = change or {}
    lines = [
        f"CHANGE REQUEST {c.get('ticket_id') or entry.get('change_ref')}",
        f"Title:            {c.get('title', '(from ledger)')}",
        f"Environment:      {entry.get('env')}   Tenant: {entry.get('tenant') or '-'}",
        f"Deployed at:      {entry.get('deployed_at')}",
        f"Deployed by:      {entry.get('who')} (triggered by {entry.get('trigger') or '-'}, "
        f"event {entry.get('trigger_event') or '-'})",
        f"Committer:        {entry.get('committer') or '-'}",
        f"Commit:           {entry.get('commit')}",
        f"Artifacts:        {artifacts_text(entry)}",
        f"Plan sha256:      {entry.get('plan_sha256') or '-'}",
        f"Policy sha256:    {entry.get('policy_sha256') or '-'}",
        f"Tests sha256:     {entry.get('tests_sha256') or '-'}",
        f"Approvals:        {approvers_text(entry)}",
        f"Run:              {entry.get('run_ref') or '-'}",
    ]
    if c:
        lines += ["", f"Risk:             {c.get('risk')}",
                  "Implementation:", "  " + str(c.get("implementation")).replace("\n", "\n  "),
                  "Rollback:", "  " + str(c.get("rollback")).replace("\n", "\n  "),
                  "Test plan:", "  " + str(c.get("test_plan")).replace("\n", "\n  ")]
    lines += ["", f"Evidence: ledger seq {entry.get('seq')}, entry sha256 {entry.get('sha256')}",
              f"Ledger chain verified at render time: {'yes' if chain_ok else 'NO'}",
              "This text is generated from the ledger entry; edit the ledger input, not the ticket."]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- change packet

def change_problems(change: dict) -> list:
    out = [f"missing or empty required field: {k}" for k in CHANGE_REQUIRED
           if not str(change.get(k, "")).strip()]
    if change.get("risk") and str(change["risk"]).lower() not in ("low", "medium", "high"):
        out.append(f"risk must be low|medium|high, got {change['risk']!r}")
    if change.get("id") and not re.fullmatch(r"[A-Za-z0-9._-]+", str(change["id"])):
        out.append("id may contain only letters, digits, . _ -")
    return out


def git_log(repo: Path, base: str, head: str):
    if not shutil.which("git"):
        return None, "git not found on PATH; git log not collected"
    try:
        r = subprocess.run(["git", "-C", str(repo), "log", "--no-color",
                            "--format=%H%x09%an%x09%aI%x09%s", f"{base}..{head}"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"git log failed: {e}"
    if r.returncode != 0:
        return None, f"git log {base}..{head} failed: {r.stderr.strip()[:200]}"
    return r.stdout, None


def _junit():
    lib = str(resolve("testgate", start=HERE))
    if lib not in sys.path:
        sys.path.insert(0, lib)
    from testgate import junit
    return junit


def junit_summary(path: Path) -> str:
    """Cases are counted by testgate `junit`, defaults for declared_totals and ignore_root_errors (no
    config key names them). A report whose own totals contradict its cases is never summarised as
    "0 failed"; the text says so."""
    junit = _junit()
    try:
        c = junit.counts_of({path.name: path.read_text(encoding="utf-8")})
    except junit.Contradictory as e:
        return f"report totals contradict its test cases ({e})"
    except junit.InputError as e:
        text = str(e)
        if "DOCTYPE" in text:
            return "JUnit report not read: DOCTYPE/ENTITY declarations are refused"
        if "nests a testcase" in text:
            return "JUnit report not read: a testcase nested in a testcase is refused"
        if "unparseable report" in text:
            return "not parseable as XML"
        return f"JUnit report not read: {text}"
    except UnicodeDecodeError:
        return "not parseable as XML"
    return f"{c.collected} tests, {c.failed + c.errors} failed"


def ci_summary(path: Path) -> str:
    if path.suffix.lower() == ".xml":
        return junit_summary(path)
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return "not parseable as JSON"
        if isinstance(data, dict):
            for k in ("result", "status", "conclusion", "outcome"):
                if k in data:
                    return f"{k}: {data[k]}"
    return "hashed only"


def change_md(change: dict, commits: list, ci: list, attests: list, notes: list) -> str:
    L = [f"# {change['ticket_id']}: {change['title']}", "", f"- Packet id: `{change['id']}`",
         f"- Risk: **{change['risk']}**", f"- Created: {now()}", ""]
    for key, title in (("implementation", "Implementation"), ("rollback", "Rollback plan"),
                       ("test_plan", "Test plan")):
        L += [f"## {title}", "", str(change[key]), ""]
    L += ["## Commits", ""]
    L += [f"- `{c[0][:12]}` {md_escape(c[3])} ({c[1]}, {c[2]})" for c in commits] or ["- (none collected)"]
    L += ["", "## CI results", ""]
    L += [f"- `{n}` - {s} - sha256 `{h[:16]}`" for n, s, h in ci] or ["- (none supplied)"]
    L += ["", "## Attestations", ""]
    L += [f"- `{n}` - sha256 `{h[:16]}`" for n, h in attests] or ["- (none found)"]
    if notes:
        L += ["", "## Notes", ""] + [f"- {n}" for n in notes]
    L += ["", "Integrity: every file in this packet is listed with its sha256 in `manifest.json`, "
          "which is sealed by `seal_sha256`. Run `deploy_evidence.py packet --verify <dir>`."]
    return "\n".join(L) + "\n"


def change_html(md_text: str, title: str) -> str:
    body = []
    for line in md_text.splitlines():
        esc = html.escape(line)
        esc = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc)
        esc = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", esc)
        if line.startswith("# "):
            body.append(f"<h1>{esc[2:]}</h1>")
        elif line.startswith("## "):
            body.append(f"<h2>{esc[3:]}</h2>")
        elif line.startswith("- "):
            body.append(f"<li>{esc[2:]}</li>")
        elif line.strip():
            body.append(f"<p>{esc}</p>")
    return ("<!doctype html><html><head><meta charset='utf-8'><title>" + html.escape(title) +
            "</title><style>body{font-family:system-ui,sans-serif;max-width:60rem;margin:2rem auto;"
            "color:#222;line-height:1.45}h1{border-bottom:2px solid #444}h2{margin-top:1.6rem;color:#333}"
            "code{background:#f2f2f2;padding:0 .25rem}li{margin:.2rem 0}</style></head><body>\n" +
            "\n".join(body) + "\n</body></html>\n")


def manifest_files(folder: Path) -> list:
    out = []
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder).as_posix()
        if p.is_file() and rel not in ("manifest.json", "manifest.json.sig"):
            out.append({"path": rel, "sha256": sha256_file(p), "bytes": p.stat().st_size})
    return out


def seal_of(manifest: dict) -> str:
    return sha256_text(canonical({k: manifest[k] for k in ("id", "created_at", "files")}))


def build_packet(a) -> Path:
    change = load_json(a.change)
    problems = change_problems(change)
    if problems:
        raise Finding("change.json is incomplete: " + "; ".join(problems))
    tripped = scan_secrets(canonical(change))
    if tripped:
        raise Finding(f"refused: change.json looks like it contains a secret ({', '.join(tripped)})")
    folder = Path(a.out) / change["id"]
    if (folder / "manifest.json").exists():
        raise BadInput(f"{folder} is already sealed; a sealed packet is never rewritten")
    (folder / "inputs").mkdir(parents=True, exist_ok=True)
    notes, commits = [], []
    shutil.copyfile(a.change, folder / "inputs" / "change.json")
    if a.base and a.head:
        log, err = git_log(Path(a.repo), a.base, a.head)
        if err:
            notes.append(err)
        else:
            (folder / "git-log.txt").write_text(log, encoding="utf-8")
            commits = [ln.split("\t", 3) for ln in log.splitlines() if ln.count("\t") >= 3]
    else:
        notes.append("--base/--head not given; git log not collected")
    ci = []
    for p in a.ci or []:
        src = Path(p)
        if not src.is_file():
            raise BadInput(f"--ci {p} not found")
        dst = folder / "inputs" / "ci" / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        ci.append((src.name, ci_summary(src), sha256_file(src)))
    attests = []
    if a.attest_dir:
        d = Path(a.attest_dir)
        if d.is_dir():
            for src in sorted(d.iterdir()):
                if src.is_file() and re.search(r"(\.intoto\.jsonl|\.sigstore(\.json)?|\.att\.json|\.bundle|\.sig)$", src.name):
                    dst = folder / "inputs" / "attest" / src.name
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, dst)
                    attests.append((src.name, sha256_file(src)))
        else:
            notes.append(f"attestation folder {a.attest_dir} not present; skipped")
    md = change_md(change, commits, ci, attests, notes)
    (folder / "CHANGE.md").write_text(md, encoding="utf-8")
    (folder / "CHANGE.html").write_text(change_html(md, change["title"]), encoding="utf-8")
    manifest = {"packet_version": LEDGER_VERSION, "id": change["id"], "created_at": now(),
                "files": manifest_files(folder)}
    manifest["seal_sha256"] = seal_of(manifest)
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if a.sign_key:
        print(sign_manifest(folder / "manifest.json", Path(a.sign_key)))
    return folder


def sign_manifest(manifest: Path, key: Path) -> str:
    if not shutil.which("ssh-keygen"):
        return "note: ssh-keygen not found; packet sealed but not signed"
    if not key.exists():
        return f"note: signing key {key} not found; packet sealed but not signed"
    r = subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(key), "-n", SIG_NAMESPACE, str(manifest)],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return f"note: ssh-keygen sign failed ({r.stderr.strip()[:160]}); packet sealed but not signed"
    return f"signed: {manifest}.sig"


def verify_packet(folder: Path, allowed_signers=None, identity=None) -> list:
    mf = folder / "manifest.json"
    if not mf.exists():
        raise BadInput(f"{mf} not found")
    manifest = load_json(mf)
    problems = []
    if seal_of(manifest) != manifest.get("seal_sha256"):
        problems.append("seal_sha256 does not match the manifest content (manifest edited)")
    listed = {f["path"]: f["sha256"] for f in manifest.get("files", [])}
    actual = {f["path"]: f["sha256"] for f in manifest_files(folder)}
    for p, h in listed.items():
        if p not in actual:
            problems.append(f"missing file: {p}")
        elif actual[p] != h:
            problems.append(f"changed file: {p}")
    problems += [f"unlisted file added: {p}" for p in actual if p not in listed]
    sig = folder / "manifest.json.sig"
    if sig.exists() and allowed_signers and identity:
        if not shutil.which("ssh-keygen"):
            problems.append("signature present but ssh-keygen not available to verify it")
        else:
            with open(mf, "rb") as f:
                r = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", allowed_signers, "-I", identity,
                                    "-n", SIG_NAMESPACE, "-s", str(sig)], stdin=f, capture_output=True,
                                   timeout=60)
            if r.returncode != 0:
                problems.append("signature does not verify")
    return problems


# ---------------------------------------------------------------- CLI

def find_entry(entries: list, seq, change_ref):
    match = [e for e in entries if (seq is not None and e.get("seq") == seq) or
             (change_ref and e.get("change_ref") == change_ref)]
    if not match:
        raise BadInput("no ledger entry matches")
    return match[-1]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Hash-chained deployment evidence ledger.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def ledger_arg(p):
        p.add_argument("--ledger", default="evidence/ledger.jsonl")

    r = sub.add_parser("record")
    ledger_arg(r)
    r.add_argument("--from-json")
    for k in ("who", "trigger", "trigger-event", "committer", "commit", "env", "tenant", "change-ref",
              "run-ref", "deployed-at", "plan-sha256", "policy-sha256", "tests-sha256",
              "plan-file", "policy-file", "tests-file"):
        r.add_argument("--" + k)
    r.add_argument("--approver", action="append", help="name@ISO-timestamp, repeatable")
    r.add_argument("--artifact", action="append", help="name=sha256, repeatable")
    r.add_argument("--artifact-file", action="append", help="file to hash, repeatable")

    c = sub.add_parser("collect")
    c.add_argument("--platform", required=True)
    c.add_argument("--out")

    v = sub.add_parser("verify")
    ledger_arg(v)
    s = sub.add_parser("sod")
    ledger_arg(s)
    s.add_argument("--min-approvers", type=int, default=1)
    s.add_argument("--change-ref")
    e = sub.add_parser("export")
    ledger_arg(e)
    e.add_argument("--from", dest="start", required=True)
    e.add_argument("--to", dest="end", required=True)
    e.add_argument("--out", default="evidence/export")
    rc = sub.add_parser("render-change")
    ledger_arg(rc)
    rc.add_argument("--seq", type=int)
    rc.add_argument("--change-ref")
    rc.add_argument("--change")
    rc.add_argument("--out")
    ck = sub.add_parser("check")
    ck.add_argument("--change", required=True)
    pk = sub.add_parser("packet")
    pk.add_argument("--change")
    pk.add_argument("--verify", metavar="DIR")
    pk.add_argument("--repo", default=".")
    pk.add_argument("--base")
    pk.add_argument("--head")
    pk.add_argument("--ci", action="append")
    pk.add_argument("--attest-dir")
    pk.add_argument("--out", default="evidence")
    pk.add_argument("--sign-key")
    pk.add_argument("--allowed-signers")
    pk.add_argument("--signer-identity")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "record":
            raw = load_json(a.from_json) if a.from_json else record_from_flags(a)
            entry = append_record(Path(a.ledger), raw)
            print(f"recorded seq {entry['seq']} sha256 {entry['sha256']}")
            return 0
        if a.cmd == "collect":
            rec = collect_platform(a.platform)
            text = json.dumps(rec, indent=2) + "\n"
            if a.out:
                Path(a.out).write_text(text, encoding="utf-8")
                print(f"wrote {a.out}")
            else:
                sys.stdout.write(text)
            return 0
        if a.cmd == "check":
            problems = change_problems(load_json(a.change))
            for p in problems:
                print(f"FAIL  {p}")
            print("ok - change is complete" if not problems else f"{len(problems)} problem(s)")
            return 1 if problems else 0
        if a.cmd == "packet":
            if a.verify:
                problems = verify_packet(Path(a.verify), a.allowed_signers, a.signer_identity)
                for p in problems:
                    print(f"FAIL  {p}")
                print("ok - packet intact" if not problems else f"{len(problems)} problem(s)")
                return 1 if problems else 0
            if not a.change:
                raise BadInput("packet needs --change or --verify")
            print(f"sealed {build_packet(a)}")
            return 0

        entries = read_ledger(Path(a.ledger))
        problems = chain_problems(entries)
        if a.cmd == "verify":
            for p in problems:
                print(f"FAIL  {p}")
            print(f"ok - {len(entries)} entries, head {entries[-1]['sha256'] if entries else GENESIS}"
                  if not problems else f"{len(problems)} problem(s)")
            return 1 if problems else 0
        if a.cmd == "sod":
            scope = [x for x in entries if not a.change_ref or x.get("change_ref") == a.change_ref]
            found = sod_problems(scope, a.min_approvers)
            for p in found:
                print(f"FAIL  {p}")
            print(f"ok - {len(scope)} entries clean" if not found else f"{len(found)} violation(s)")
            return 1 if found else 0
        if a.cmd == "export":
            rows, sod = export_pack(entries, not problems, a.start, a.end, Path(a.out))
            print(f"wrote {a.out}/evidence.md and evidence.csv ({len(rows)} entries)")
            return 1 if problems or sod else 0
        if a.cmd == "render-change":
            entry = find_entry(entries, a.seq, a.change_ref)
            text = render_change(entry, load_json(a.change) if a.change else {}, not problems)
            if a.out:
                Path(a.out).write_text(text, encoding="utf-8")
                print(f"wrote {a.out}")
            else:
                sys.stdout.write(text)
            return 1 if problems else 0
    except Finding as ex:
        print(f"FAIL  {ex}", file=sys.stderr)
        return 1
    except BadInput as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2
    except TimeoutError as ex:         # another recorder holds the ledger lock; nothing was written
        print(f"ledger lock: {ex}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
