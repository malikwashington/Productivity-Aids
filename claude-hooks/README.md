# Claude Code hooks

Two separate sets. `guard.py` and `gate.py`, described first, are small and Python-only. [`kit/`](#the-kit) is larger and written mostly in PowerShell.

Two hooks to drop into a client project: `guard.py` (PreToolUse) blocks or asks before risky tool calls, and `gate.py` (Stop) stops a turn ending while a QA step is pending. Both are stdlib-only Python and read JSON config, because hooks run under whatever bare `python3` the shell finds.

## guard.py

| Check | Fires on | Default |
|---|---|---|
| floor | a tool named like `send_message`/`send_email`/`send_mail`; a `claude-in-chrome` action whose input mentions a submit control | deny, even with no config |
| `confined_agents` | a named subagent calling a tool outside its list | deny |
| `secret_guard` | Read/Write/Edit of, or a Bash command naming, a protected file (`.env`, `*.pem`, `*service-account*.json`, …) | deny |
| `send_guard` | listed send tools (drafts allowed), Bash matching a listed regex | deny |
| `browser_guard` | page-changing browser tools; `touch claude-hooks/.browser-guard-off` silences it for `snooze_minutes` | ask |
| `data_guard` | editing human-authored files (golden sets, hand-curated mappings) | ask |

It fails closed: an unparseable event or an error while evaluating config denies the call. A missing or broken config leaves only the floor running and prints a warning, so a bad config never locks the session.

Bare patterns match at identifier boundaries: `.env` catches `cat ./.env` but not `os.environ`. Glob patterns are matched against each Bash token, so `base64 gcp-service-account.json` is caught.

## gate.py

Scans `records_glob` (relative to the session's cwd) for JSON records whose `status_field` is in `pending_statuses`. If any match, it blocks the stop once and names the `remediation` command. It fails open: on any error, or on the second stop in the same continuation (`stop_hook_active`), it allows the stop, because a Stop hook that blocked on its own bugs would trap the session.

## Set up

```bash
cp -r claude-hooks <project>/hooks
cp <project>/hooks/guard.config.example.json <project>/hooks/guard.config.json
cp <project>/hooks/gate.config.example.json  <project>/hooks/gate.config.json   # only if you use the gate
```

Edit the two configs for the deployment, then add to `<project>/.claude/settings.json`:

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Bash|Read|Write|Edit|MultiEdit|NotebookEdit|mcp__.*",
        "hooks": [{ "type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR/hooks/guard.py\"", "timeout": 5, "onFailure": "block" }] }
    ],
    "Stop": [
      { "hooks": [{ "type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR/hooks/gate.py\"", "timeout": 5 }] }
    ]
  }
}
```

Keep `"onFailure": "block"` on every guard. By default Claude Code lets the call through when a hook times out, crashes or cannot start; this setting blocks it instead. It needs Claude Code 2.1.295 or later, so on an older version a guard that fails still lets calls through. `gate.py` does not need it, and the setting has no effect on `Stop` or `SubagentStop` hooks.

Leave `Read` out of the matcher if spawning Python on every read is too slow. You then lose the secret-read check, but writes and Bash are still covered. `$GUARD_CONFIG` and `$GATE_CONFIG` override where the configs are read from.

`confined_agents` keys on the `agent_type` the harness sends for subagent calls. It is empty on the main thread, so it cannot confine a plain `claude -p` session; run those with `--tools ""`, as `llmkit.runners.claude_cli` does.

## The kit

`kit/` covers more than the two hooks above, and needs PowerShell 5+, bash, Node.js and Python 3.

| Folder | What it does |
|---|---|
| `guards/` | Restricts Bash commands, file writes and SQL tool calls, and stops the main session publishing on its own. `/dev` relaxes the guards for one session |
| `phase-gates/` | Blocks a workflow when a prerequisite is missing, and checks a subagent's output before it may finish |
| `sql-and-write-gates/` | `sql_guardrail.py` checks SQL by parsing it (needs `sqlglot`); `side_effect_gate.py` blocks non-SELECT SQL, sends and tracker deletions |
| `secrets-scan/` | Blocks secrets being written to disk; also a command-line scanner |
| `common/` | Helpers the PowerShell hooks load |

```powershell
powershell -NoProfile -File claude-hooks/kit/install-kit.ps1 -ProjectDir <project>
```

That copies the kit to `<project>/.claude/hooks/kit/` and creates the config files. Fill in their placeholders, then merge what you want from `kit/settings.example.json` into the project's `.claude/settings.json`. Each script's header says what it blocks and how to wire it.

The kit and `guard.py` overlap on secrets and sends. `guards/guard-sql.ps1` has full tests; the other guards are only tested for blocking when they cannot read their input. The PowerShell tests were run with PowerShell 7.7.1 on macOS, not with Windows PowerShell 5.

`guard-sql.ps1` refuses SQL it might read differently from the server, such as `$$` strings, a backslash before a quote (including `ESCAPE '\'`) and nested comments. It only reads the text, so a function with an ordinary name can still write. Give the MCP server a read-only role as well.

## Tests

```bash
python3 -m unittest discover -s claude-hooks/tests
```

21 tests that run the hooks as subprocesses and check that every guard in the examples has `onFailure` set. 9 need PowerShell and are skipped without it; set `PWSH` to its path if it is not on `PATH`.

## Differences from the copies these came from

These merge `skill-generator/shared/hooks` (the declared master) and the later job-search copy.

- The floor no longer denies `curl`/`wget` commands containing `apply`, `application` or `submit`. `\bapplication\b` matched `Content-Type: application/json`, so every JSON API call was blocked. Narrower patterns are in the example `send_guard`, as config. Both source copies still have this bug.
- The confined-agent list moved from a hardcoded constant to config, since agent names differ per project.
- The skill-generator `attestation_guard` is not included; it only makes sense alongside that repo's review gate.
