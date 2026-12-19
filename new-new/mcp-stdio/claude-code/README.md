# Claude Code wiring

Merge `.mcp.json` into the project root's `.mcp.json` (project scope; checked in, so reviewers see
exactly which server and config the agent gets). `${VAR}` in `env` is expanded by Claude Code from the
launching environment, so the token value never lands in the file.

Pair it with a PreToolUse hook (see the gates-and-hooks kit) matching `mcp__<server-name>__.*` if a
tool needs a second gate, and pre-approve only the read-only tools in `.claude/settings.json`:

```json
{"permissions": {"allow": ["mcp__<server-name>__find_items", "mcp__<server-name>__count_items"]}}
```

Contract-test it in CI with `mcp_probe.py` using the same argv as `args` above.
