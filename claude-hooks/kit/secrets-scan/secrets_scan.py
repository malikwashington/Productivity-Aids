#!/usr/bin/env python3
"""secrets_scan.py - block secrets (keys, tokens, credentialed URLs, literal password assignments)
from being written to disk. PreToolUse hook AND command-line scanner.

Hook mode (no args; settings.json -> hooks.PreToolUse, matcher "Write|Edit|MultiEdit|NotebookEdit"):
  python "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/secrets-scan/secrets_scan.py"   (timeout 10)
  Scans the content being written BEFORE it reaches disk (Write.content, Edit.new_string,
  MultiEdit.edits[].new_string, NotebookEdit.new_source). Deny = permissionDecision JSON, exit 0.
  An unreadable payload fails CLOSED (exit 2). No env-var kill switch.
Scan mode:
  python secrets_scan.py --scan <file-or-dir> [...]    exit 1 if anything is found (CI / pre-commit)
Findings print as path:line + pattern label only; the matched value is never echoed.

Placeholders are exempt only when the MATCHED value itself is one (REDACTED, <your-key>, ${VAR},
example/sample/dummy...) - surrounding prose exempts nothing. A credential assignment whose value
reads as a pointer to a secret store ("managed via vault") or is code (getenv(...), obj.attr) passes.
Optional config secrets-scan.json beside this file: {"exemptPathPatterns": ["(?i)/tests/fixtures/"]}.
This file itself is exempt (its pattern source matches its own patterns), by full path: another file
with the same name is scanned.
"""
from __future__ import annotations

import json
import os
import re
import sys

SECRET_PATTERNS = [
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]|github_pat)_[A-Za-z0-9_]{20,}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{25,}=*\b")),
    ("url-credentials", re.compile(r"://[^/\s:@'\"]{1,64}:([^@\s/'\"]{1,64})@")),
    ("url-credentials-empty-user", re.compile(r"://:([^@\s/'\"]{3,64})@")),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{36,}\b")),
    ("npmrc-authtoken", re.compile(r"(?i)_authToken\s*=\s*\S{8,}")),
    ("azure-sas-sig", re.compile(r"(?i)[?&]sig=[A-Za-z0-9%]{20,}")),
    ("stripe-key", re.compile(r"\bsk_live_[A-Za-z0-9]{16,}\b")),
    ("google-api-key", re.compile(r"\bAIza[A-Za-z0-9_\-]{35}\b")),
    ("slack-webhook", re.compile(r"hooks\.slack\.com/services/[A-Za-z0-9/]{20,}")),
    ("aws-account-in-arn", re.compile(r"\barn:aws[a-z0-9-]*:[a-z0-9-]+:[a-z0-9*-]*:\d{12}:")),
]
ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|apikey|secret|token|passwd|password|client[_-]?secret|access[_-]?key|auth[_-]?key|private[_-]?key)\b"
    r"\s*[:=]\s*['\"]?([A-Za-z0-9+/=_.\-]{12,})")
# A value that reads as prose pointing at a secret store, not a secret. Anchors are multi-char words:
# short tokens (in|by|per) occur inside real opaque secrets and would whitelist them.
ASSIGN_PROSE = re.compile(r"(?i)(^|[-_ ])(see|via|managed|stored|rotated|refreshed|handled|owned|rotation|cyberark|vault|"
                          r"secrets?[- ]?manager|keyvault|kms|cron|hourly|daily|weekly|\d+-?days?|\d+d)([-_ ]|$)")
PLACEHOLDER = re.compile(r"(?i)(redacted|example|sample|dummy|fake|placeholder|changeme|your[-_]|xxxx|todo|<[^>]*>|\$\{|\$\()")

GUIDANCE = ("Replace live secrets with REDACTED or an environment-variable reference and point to the owning "
            "secret store; never commit credentials or raw exports.")


def scan_text(text: str, label: str) -> list:
    findings = []
    for i, line in enumerate(text.splitlines(), 1):
        for name, pat in SECRET_PATTERNS:
            m = pat.search(line)
            if m and not PLACEHOLDER.search(m.group(0)):
                findings.append(f"{label}:{i}: secret [{name}]")
        m = ASSIGNMENT.search(line)
        if m and not PLACEHOLDER.search(m.group(2)) and not ASSIGN_PROSE.search(m.group(2)):
            nxt = line[m.end(2):m.end(2) + 1]
            if nxt not in (".", "("):
                findings.append(f"{label}:{i}: secret [credential-assignment '{m.group(1)}']")
    return findings


def exempt_patterns() -> list:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "secrets-scan.json")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [re.compile(p) for p in json.load(fh).get("exemptPathPatterns", [])]


SELF_PATH = os.path.normcase(os.path.realpath(__file__))


def is_self(path: str, base: str = "") -> bool:
    if not path:
        return False
    return os.path.normcase(os.path.realpath(os.path.join(base or os.getcwd(), path))) == SELF_PATH


def content_of(tool: str, ti: dict) -> str:
    """The text a call writes. Raises when it cannot be found, so the write is blocked, not passed unread."""
    if tool == "Write":
        return str(ti["content"] or "")
    if tool == "Edit":
        return str(ti["new_string"] or "")
    if tool == "MultiEdit":
        return "\n".join(str(e["new_string"] or "") for e in ti["edits"])
    if tool == "NotebookEdit":
        return "" if ti.get("edit_mode") == "delete" else str(ti["new_source"] or "")
    raise ValueError(f"no rule for reading what {tool or 'this tool'} writes")


def hook_main() -> None:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        sys.stderr.write("secrets-scan: BLOCKED. hook payload is not valid JSON, so the write could not be scanned.\n")
        sys.exit(2)
    tool = payload.get("tool_name", "") or ""
    ti = payload.get("tool_input", {}) or {}
    path = str(ti.get("file_path") or ti.get("notebook_path") or "").replace("\\", "/")
    if is_self(path, str(payload.get("cwd") or "")) or any(p.search(path) for p in exempt_patterns()):
        sys.exit(0)
    findings = scan_text(content_of(tool, ti), os.path.basename(path) or "content")
    if findings:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "[secrets-scan] " + "; ".join(findings[:10]) + ". " + GUIDANCE,
        }}))
    sys.exit(0)


def scan_main(targets: list) -> None:
    exempt = exempt_patterns()
    findings = []
    for t in targets:
        files = [t] if os.path.isfile(t) else [os.path.join(d, f) for d, _, fs in os.walk(t) for f in fs]
        for f in files:
            norm = f.replace("\\", "/")
            if is_self(f) or any(p.search(norm) for p in exempt) or "/.git/" in norm or "/node_modules/" in norm:
                continue
            try:
                with open(f, encoding="utf-8", errors="ignore") as fh:
                    findings += scan_text(fh.read(), f)
            except OSError:
                continue
    for line in findings:
        print(line)
    if findings:
        print(f"secrets-scan: {len(findings)} finding(s). {GUIDANCE}")
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    try:
        if len(sys.argv) > 1 and sys.argv[1] == "--scan":
            scan_main(sys.argv[2:] or ["."])
        else:
            hook_main()
    except SystemExit:
        raise
    except Exception as e:
        sys.stderr.write(f"secrets-scan: internal error ({e}); failing CLOSED\n")
        sys.exit(2)
