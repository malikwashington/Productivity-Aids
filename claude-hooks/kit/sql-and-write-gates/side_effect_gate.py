#!/usr/bin/env python3
"""side_effect_gate.py - PreToolUse gate for irreversible external side effects. Safety only.

Blocks four classes, all judgeable from the tool payload alone:
  1. NON-SELECT SQL - through Bash SQL CLIs (psql, sqlcmd, ...) and MCP SQL tools. Schema and data
     changes ship through a migration pipeline, never an agent session.
  2. COMMS SENDS - Teams / mail / Slack send tools (direct or via shell). The agent DRAFTS; a human
     SENDS. Draft-saving tools pass.
  3. TRACKER DELETION - delete-issue class tools. Create/update/comment are left to your own review.
  4. WRITES INTO REGENERATED TREES - file-tool writes into paths a tool regenerates (by default an
     installed plugin cache/marketplace clone), where a write is lost or silently diverges.
Everything else passes instantly (this hook is global, so a non-matching call must cost ~nothing).

Wire (settings.json -> hooks.PreToolUse, matcher ".*" or "Bash|Write|Edit|MultiEdit|NotebookEdit|mcp__.*"):
  python "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/sql-and-write-gates/side_effect_gate.py"   (timeout 10)
Config (optional): side-effect-gate.json beside this file overrides any pattern below
(copy side-effect-gate.example.json). There is no env-var bypass.

Output contract: deny -> permissionDecision JSON on stdout, exit 0; allow -> no output, exit 0.
An unparseable payload and an internal error both fail CLOSED (exit 2).
"""
from __future__ import annotations

import json
import os
import re
import sys

DEFAULTS = {
    "sqlMutation": r"(?is)\b(insert\s+into|update\s+\S+\s+set|delete\s+from|drop\s+(table|index|view|schema|database)|"
                   r"alter\s+(table|index|view|schema|database)|truncate\s+table|truncate\s+\S+|create\s+(table|index|view|schema|database)|"
                   r"merge\s+into|grant\s+|revoke\s+)|"
                   # statement-initial verbs that run or move data: at the start, after ; or after the
                   # quote that opens a CLI's -c/-Q argument
                   r"(?:\A|\n|[;\"'])\s*(?:exec|execute|call|copy|unload|refresh)\b",
    "sqlCli": r"(?i)\b(psql|mysql|sqlplus|sqlcmd|db2|snowsql|bcp|clickhouse-client|sqlite3)\b",
    "sqlMcpTool": r"(?i)(execute_sql|run_sql|sql_exec|_sql_exec|run_query|__query$)",
    "sqlFields": ["sql", "query", "statement", "command_text"],
    "commsSend": r"(?i)(teams_message|teams_reply|teams_edit_message|send_mail|mail_send|send_email|"
                 r"slack_post|chat_postMessage|o365_send)",
    "commsDraftOk": r"(?i)(save_draft|create_draft)",
    "trackerDelete": r"(?i)(delete_issue|issue_delete|alm[_-]?delete)",
    "fileWriteTools": ["Write", "Edit", "MultiEdit", "NotebookEdit"],
    "regeneratedPaths": r"(?i)/plugins/(?:cache|marketplaces)/",
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "side-effect-gate.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            cfg.update({k: v for k, v in json.load(fh).items() if k in DEFAULTS})
    return cfg


def deny(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": f"[side-effect-gate] {reason}",
    }}))
    sys.exit(0)


INTERPRETERS = {"python", "python3", "py", "node", "bash", "sh", "zsh", "pwsh", "powershell", "perl", "ruby",
                "deno", "bun", "npx", "uv", "uvx"}


def command_words(cmd: str) -> list:
    """The program each shell segment runs, plus the script an interpreter is given. Rough on purpose:
    it splits on whitespace and shell operators and only strips quotes at the ends of a word."""
    words = []
    for seg in re.split(r"[;&|\n()]+", cmd):
        toks = [t.strip("'\"") for t in seg.split()]
        while toks and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]) or toks[0] in ("sudo", "env", "time", "nohup", "exec")):
            toks.pop(0)
        if not toks:
            continue
        words.append(toks[0])
        if re.sub(r"\.exe$", "", os.path.basename(toks[0]).lower()) in INTERPRETERS:
            words += [t for t in toks[1:] if not t.startswith("-")][:1]
    return words


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        sys.stderr.write("side-effect-gate: BLOCKED. hook payload is not valid JSON, so the call was not judged.\n")
        sys.exit(2)

    if not isinstance(payload, dict) or not payload.get("tool_name") or not isinstance(payload.get("tool_input"), dict):
        sys.stderr.write("side-effect-gate: BLOCKED. payload has no tool_name or tool_input, so the call was not judged.\n")
        sys.exit(2)

    cfg = load_config()
    sql_mutation = re.compile(cfg["sqlMutation"])
    sql_cli = re.compile(cfg["sqlCli"])
    sql_mcp = re.compile(cfg["sqlMcpTool"])
    comms_send = re.compile(cfg["commsSend"])
    comms_draft = re.compile(cfg["commsDraftOk"])
    tracker_delete = re.compile(cfg["trackerDelete"])
    regenerated = re.compile(cfg["regeneratedPaths"])

    tool = payload.get("tool_name", "") or ""
    ti = payload.get("tool_input", {}) or {}

    if tool in cfg["fileWriteTools"]:
        path = str(ti.get("file_path") or ti.get("notebook_path") or "")
        if regenerated.search(path.replace("\\", "/")):
            deny("this path is inside a tree that is regenerated by its owning tool, so a write there is lost or "
                 f"silently divergent. Change the source checkout instead. Refused path: {path}")
        sys.exit(0)

    if sql_mcp.search(tool):
        for f in cfg["sqlFields"]:
            v = ti.get(f)
            if isinstance(v, str) and sql_mutation.search(v):
                deny("SELECT-only: INSERT/UPDATE/DELETE/DDL are denied. Schema and data changes ship through "
                     f"the migration pipeline, never an agent session (tool {tool}).")
        sys.exit(0)

    if tool == "Bash":
        cmd = str(ti.get("command", "") or "")
        if sql_cli.search(cmd) and sql_mutation.search(cmd):
            deny("SELECT-only: a SQL CLI invocation carrying a mutation verb was refused.")
        # Send patterns name tools, so they are matched against what runs, not the whole text:
        # `grep -rn send_email src/` only mentions one.
        if any(comms_send.search(w) and not comms_draft.search(w) for w in command_words(cmd)):
            deny("comms are DRAFTS-ONLY: write the draft; a human sends it.")
        sys.exit(0)

    if comms_send.search(tool) and not comms_draft.search(tool):
        deny("comms are DRAFTS-ONLY: never send messages or mail. Save a draft or return the text for a human to send.")

    if tracker_delete.search(tool):
        deny("tracker deletion is never an agent action; deleting an issue destroys the audit trail.")

    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        sys.stderr.write(f"side-effect-gate: internal error ({e}); failing CLOSED\n")
        sys.exit(2)
