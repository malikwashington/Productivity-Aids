# Claude Code hooks

Two separate sets. `guard.py` and `gate.py`, described first, are small and Python-only. [`kit/`](#the-kit) is larger and written mostly in PowerShell.

Two hooks to drop into a client project: `guard.py` (PreToolUse) blocks or asks before risky tool calls, and `gate.py` (Stop) stops a turn ending while a QA step is pending. Both are stdlib-only Python and read JSON config, because hooks run under whatever bare `python3` the shell finds.

## guard.py

| Check | Fires on | Default |
|---|---|---|
| floor | a tool with `send` as a segment of its name (`send_email`, `send_chat_message`), a `post_message` tool, or one whose action is exactly `reply` or `forward`; a `claude-in-chrome` action whose input mentions a submit control | deny, even with no config |
| `confined_agents` | a named subagent calling a tool outside its list | deny |
| `secret_guard` | Read/Write/Edit of, a Grep whose `path` or `glob` names, or a Bash command naming, a protected file (`.env`, `*.pem`, `*service-account*.json`, …) | deny |
| `send_guard` | listed send tools (drafts allowed), Bash matching a listed regex | deny |
| `browser_guard` | page-changing browser tools; `touch <project>/hooks/.browser-guard-off` (the file sits beside `guard.py`), run by you in your own terminal, silences it for `snooze_minutes`. The agent touching that file is denied | ask |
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
      { "matcher": "Bash|Read|Grep|Write|Edit|MultiEdit|NotebookEdit|mcp__.*",
        "hooks": [{ "type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR/hooks/guard.py\"", "timeout": 5, "onFailure": "block" }] }
    ],
    "Stop": [
      { "hooks": [{ "type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR/hooks/gate.py\"", "timeout": 5 }] }
    ]
  }
}
```

Keep `"onFailure": "block"` on every guard. By default Claude Code lets the call through when a hook times out, crashes or cannot start; this setting blocks it instead. It needs Claude Code 2.1.295 or later, so on an older version a guard that fails still lets calls through. `gate.py` does not need it, and the setting has no effect on `Stop` or `SubagentStop` hooks.

Leave `Read` and `Grep` out of the matcher if spawning Python on every read is too slow. You then lose the secret-read check, but writes and Bash are still covered. `$GUARD_CONFIG` and `$GATE_CONFIG` override where the configs are read from.

`confined_agents` keys on the `agent_type` the harness sends for subagent calls. It is empty on the main thread, so it cannot confine a plain `claude -p` session; run those with `--tools ""`, as `llmkit.runners.claude_cli` does.

## The kit

`kit/` covers more than the two hooks above, and needs PowerShell 5+, bash, Node.js and Python 3.

| Folder | What it does |
|---|---|
| `guards/` | Restricts Bash commands, file writes and SQL tool calls, and stops the main session publishing on its own. `/dev` relaxes the guards for one session |
| `phase-gates/` | Blocks a workflow when a prerequisite is missing, and checks a subagent's output before it may finish |
| `sql-and-write-gates/` | `sql_guardrail.py` checks SQL by parsing it (needs `sqlglot`); `sql_scope_guard.py` is the third SQL gate: it checks that a read query names its columns, narrows its rows, and pins every tenant-governed table to one tenant (needs `sqlglot`; config `sql-scope-guard.json` or env `SQL_SCOPE_GUARD_CONFIG`); `side_effect_gate.py` blocks non-SELECT SQL, sends and tracker deletions |
| `secrets-scan/` | Blocks secrets being written to disk; also a command-line scanner |
| `common/` | Helpers the PowerShell hooks load |

```powershell
powershell -NoProfile -File claude-hooks/kit/install-kit.ps1 -ProjectDir <project>
```

That copies the kit to `<project>/.claude/hooks/kit/` and creates the config files. Fill in their placeholders, then merge what you want from `kit/settings.example.json` into the project's `.claude/settings.json`. Each script's header says what it blocks and how to wire it.

The kit and `guard.py` overlap on secrets and sends. `guards/guard-sql.ps1` and `guards/guard-bash.sh` have their own tests, and the dev-mode, write and output-validator rules have a few; the other guards are only tested for blocking when they cannot read their input. The PowerShell tests were run with PowerShell 7.7.1 on macOS, not with Windows PowerShell 5.

The text-level WHERE check in `guards/guard-sql.ps1` is needed only on machines without `sqlglot`; where `sql_scope_guard.py` runs it checks the parse tree instead. `guard-sql.ps1` refuses SQL it might read differently from the server, such as `$$` strings, a backslash before a quote (including `ESCAPE '\'`) and nested comments. It only reads the text, so a function with an ordinary name can still write. Give the MCP server a read-only role as well.

### Tenant scope guard

`kit/sql-and-write-gates/sql_scope_guard.py` absorbed the tenant copy (`sql-scope-guard-tenant`). Rules 1-3 say what a read query names and narrows; rule 4, `tenant_key`, requires every reference to a governed table to be pinned to one tenant by an `=` or `IN` predicate on that reference's tenant column. The full rule text is in the script's header.

```bash
python sql_scope_guard.py --sql "SELECT a FROM sales.orders WHERE tenant_id = :t" --governed sales.orders=tenant_id
python sql_scope_guard.py --file query.sql --config sql-scope-guard.json --dialect postgres
```

| Flag | Effect |
|---|---|
| `--config` | load a config file. The flags below override it |
| `--governed TABLE=COL` | add a governed table (repeatable) |
| `--tenant-value` | `bind` \| `session` \| `bind_or_session` \| `any` |
| `--dialect` | sqlglot read dialect (default `databricks`) |
| `--allow-select-star` | skip rule 1 |
| `--no-count-star` | reject `COUNT(*)` too |
| `--allow-row-list` | skip rule 2 |
| `--allow-always-true` | skip rule 3 |

There is no flag to skip rule 4. To turn it off, leave `governedTables` empty.

| Config key | Meaning |
|---|---|
| `governedTables` | `{"[catalog.][schema.]table": "tenant_column"}`, or a list of `{"table", "tenant_column"}`. `governed_tables` is accepted as an alias (not both) |
| `tenantValue` | `bind` (`:p`, `?`, `%(p)s`, `%s`, `$1`, `@p`), `session` (a call to one of `sessionFunctions`), `bind_or_session` (default) or `any` (literals too) |
| `sessionFunctions` | function names that count as a session value, e.g. `current_setting` |
| `dialect`, `sqlFields`, `allowSelectStar`, `allowCountStar`, `requireNarrowingWhere`, `rejectAlwaysTrue` | rules 1-3 and the hook payload fields |

The config is `sql-scope-guard.json` beside the script, or the path in env `SQL_SCOPE_GUARD_CONFIG`. The CLI prints `OK    <shape>; narrowing predicates: ...` and one `tenant pin  <table> AS <alias>: <how>` line per governed reference, or `FAIL  <reason>` naming the table, alias and column. Exit codes: 0 every rule passes, 1 a rule failed, 2 bad input or config (missing sqlglot included).

Known limits:

- Rule 2 accepts a narrowing predicate **anywhere** in the statement. In a `UNION` where only one branch is filtered, the statement passes rule 2. Rule 4 is per branch, so a governed table in the unfiltered branch still fails.
- Always-true detection is literal-level. It catches the shapes people write to defeat a `WHERE` check, not every tautology (`WHERE a > 0 OR a <= 0` passes).
- A predicate on a column with one distinct value narrows nothing in practice, but the guard never reads data, so it cannot tell.
- Rule 4 is strict about placement. A filter applied outside a derived table or CTE (`SELECT ... FROM (SELECT ... FROM orders) s WHERE s.tenant_id = :t`) is rejected even though the database would push it down. Put the predicate in the SELECT that reads the table.
- Rule 4 sees **table names, not views**. A view over a governed table has to be listed itself, or enforced inside the view (tenant-isolation generates such views).
- A bind value is trusted to be the caller's own tenant. The guard proves the query is *pinned*, not that it is pinned to the *right* tenant; that half is row-level security plus access-policy-test.
- `USING (tenant_id)` and `NATURAL` joins do not count as a pin or as propagation. Write an explicit `ON`.

## Tests

```bash
python3 -m unittest discover -s claude-hooks/tests
```

46 tests that run the hooks as subprocesses and check that every guard in the examples has `onFailure` set. 13 need PowerShell and are skipped without it; set `PWSH` to its path if it is not on `PATH`. The `guard-bash.sh` tests need bash 4.4+ and node; set `BASH_FOR_TESTS` if the first bash on `PATH` is older.

## Differences from the copies these came from

These merge `skill-generator/shared/hooks` (the declared master) and the later job-search copy.

- The floor no longer denies `curl`/`wget` commands containing `apply`, `application` or `submit`. `\bapplication\b` matched `Content-Type: application/json`, so every JSON API call was blocked. Narrower patterns are in the example `send_guard`, as config. Both source copies still have this bug.
- The confined-agent list moved from a hardcoded constant to config, since agent names differ per project.
- The skill-generator `attestation_guard` is not included; it only makes sense alongside that repo's review gate.
