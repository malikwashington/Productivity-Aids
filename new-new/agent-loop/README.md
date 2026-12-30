# Agent Loop

A tool-using agent loop you own end to end. Tool arguments are schema-checked, approval follows each tool's effect, budgets are hard limits, and every step is audited.

**Technology:** Python 3.9+ standard library only. Uses `../llm-client` and `../llm-audit` when they are present.

## Why

Answers *"can I let a model call tools here, and still say, for every action, who allowed it, what
it cost, and why it stopped?"*.

Frameworks hide the loop, and the loop is exactly what a reviewer in a locked-down environment
wants to read. This one is a single file:

- Every tool declares an **effect**: `read` runs; `write` follows policy (`allow|approve|deny`); `irreversible` **always** needs an approval, whatever the config says. A timeout counts as a reject.
- The model sees only the allowlisted tools, never the effect or the handler.
- Tool outputs are **untrusted data**. They pass through an optional `screen()` hook, are truncated, and are fenced with `llmkit.untrusted.fence`, which rewrites any marker-shaped text inside so the output cannot close the fence early. Each result is followed by `untrusted.fence_spec` for its own markers, which quotes them and states `FENCE_RULE`, so the model can tell this block's close from a forged one. It is said per result, not in the system prompt, so the prompt's cache prefix stays stable.
- Budgets (steps, tokens, cost, wall time) and loop detection stop the run with a partial report instead of letting it run away.
- Every model step and tool step lands in the hash-chained audit log.

## Usage

```bash
python tools/sql_read.py --make-example out/example.db          # demo database
python agent_loop.py tools --config agent-loop.example.json      # what the model can see

# scripted model turns (what the tests use): no network, no key
python agent_loop.py run "list open high-severity tickets" --config agent-loop.example.json \
       --mock mock-script.example.json --approver deny --report out/report.json

# live, via ../llm-client; irreversible steps wait for a file-based approval
python agent_loop.py run "..." --config agent-loop.json
#   -> writes out/approvals/<id>.request.json; an approver creates <id>.approved containing
#      {"by": "change-approver", "ref": "CHG-123"} (or <id>.rejected) before timeout_s.
#      "ref" is required; write the file atomically (see Notes: Approval files)
```

```python
from agent_loop import Agent, Tool, FileApprover
agent = Agent(client, {"lookup": Tool("lookup", "Find a record", schema, "read", handler)},
              model="claude-sonnet-5-5", approver=FileApprover("out/approvals"),
              budgets={"max_steps": 8, "max_cost_usd": 2.0}, audit=audit_log)
report = agent.run("task")      # status, reason, steps, usage, cost_usd, tool_log, final_text
```

### Inputs

| Config key | Meaning |
|---|---|
| `model`, `system`, `max_tokens` | passed to the model on every step |
| `client_config` | an `../llm-client` config, for live runs |
| `tools` | tool declarations JSON: `name, description, input_schema, effect, handler ("file.py:function"), config` |
| `allow` | the per-agent allowlist (default: every declared tool) |
| `policy` | `{"write": "allow|approve|deny", "irreversible": "approve|deny"}`. `allow` for irreversible is treated as `approve`. |
| `approver` | `{"type": "file", "dir", "timeout_s", "poll_s"}` \| `{"type": "interactive", "timeout_s"}` \| `{"type": "deny"}`, or a Python callable `(request) -> (ok, ref)` |
| `budgets` | `max_steps, max_tokens, max_cost_usd, max_wall_s` |
| `loop_detection.max_repeats` | stop when the same tool with the same args repeats more than N times |
| `tool_result_max_chars` | truncation cap for each tool result |
| `screen` | `"file.py:function"` taking the text and returning a str, or a dict with `text` / `blocked` / `reasons` (for example `../injection-pack`) |
| `audit` | `{"path": ...}`. Uses `../llm-audit`, else a built-in writer with the same chain format. |
| `--mock` | `{"turns": [{"text", "tool_calls": [{id, name, input}], "usage", "cost_usd"}]}` |

## Output

- stdout gets the final text; stderr gets a status line.
- `--report` writes `{status, reason, steps, final_text, usage, cost_usd, wall_s, tool_log[], model}`.
- Each `tool_log` entry records `tool, effect, decision (allow|approved|rejected|deny|invalid_args|unavailable|loop_stopped), approval_ref, args_sha256, is_error`.
- The audit gets one record per model step (`kind: model`) and per tool step (`kind: tool`, with `decision`, `approval_ref`, and `approval_error` when the tool log has one).

Exit codes: 0 completed; 1 stopped early (`budget_exhausted`, `loop_detected`, `refused`, `error`) with the partial report written; 2 bad config or tool declaration.

## Notes

- **The example SQL tool** (`tools/sql_read.py`) has three independent layers:
  1. A statement check. It uses the repo's parse-tree guardrail (the sql-and-write-gates module's `sql_guardrail.py` `check()`) when sqlglot is installed and the tool config sets `allowed_schemas`. Otherwise it uses a built-in string-aware SELECT-only check.
  2. A read-only connection (`mode=ro`, `query_only`).
  3. A sqlite authorizer that denies everything except SELECT/READ and safe functions.

  The guardrail expects `<catalog>.<schema>.<table>` names, which suits warehouse dialects. For sqlite, the built-in path is the default.
- **Approval files.** Write `<id>.approved` atomically: write a temp file in the same folder (for example `<id>.approved.tmp`), then rename it to `<id>.approved`. The loop counts an approval file only once it is a complete JSON object (UTF-8) with a `ref`. While the file is empty, partial, not UTF-8, not JSON, not an object or unreadable (a folder, no permission), the loop keeps waiting, since the writer may not be done; at `timeout_s` it rejects and writes `<id>.expired` with the last problem it saw. A complete object whose `ref` is missing, null or blank is refused at once, never approved, and `<id>.refused` says why: the ref is what the report and the audit record as the evidence for the approval. Any other `ref` is reported as written. The approval file is read first; while there is none, `<id>.rejected` rejects whatever it holds. If the loop cannot write the request or a marker (a read-only folder), it rejects with `(False, None, "<reason>")` instead of raising. A callable approver answers `(ok, ref)`: a truthy `ok` approves with `ref` as given; `(False, ref, "<reason>")` rejects with the reason; any other answer, or an exception from the approver, is a rejection, with `approval_error` in its `tool_log` entry.
- **Request ids.** The agent names each approval request `s<step>-<tool>-<args hash>`, so the same call (same step, tool and arguments) gets the same id, and a decision file left from an earlier identical call answers it.
- A rejected or denied action is returned to the model as an `is_error` tool_result that says not to retry, so the model can carry on without it.
- If `max_cost_usd` is set and a model call comes back unpriced, the run stops (fail closed). Fill in `../llm-client/pricing.json` first.
- **Usage keys.** A response's `usage` is read with `get()` for these counts: `input_tokens`, `output_tokens`, `cache_read`, `cache_write`, `cache_write_1h`. These are the keys `../llm-client` normalizes every provider's usage to. Every class counts toward `max_tokens`. `cache_write_1h` is part of `cache_write`, so it is counted only when `cache_write` is absent.
  - Each count is read as `int(value or 0)`, so a missing count is 0 and `"6"` counts as 6. A count that `int()` cannot read, or a negative one, stops the run with status `error` and reason `malformed usage: <key>=<value>`, and the response's tool calls are not run.
  - Any other key (`total_tokens`, `cache_creation_input_tokens`, `service_tier`, ...) is ignored. If you drive the loop with your own client, map the provider's fields to these names first.
- A tool exception is reported to the model as `Tool failed: <Type>: <message>`. The stack trace is never sent.
- `anthropic/translate.py` and `openai-compatible/translate.py` convert the tool and message shapes if you drive the loop with your own client instead of `../llm-client`.
- `send_notification` in the example is **simulated**: it appends to an outbox file. Swap in your approved channel; the loop's approval gate stays in front of it.

- The `sql_read` tool's keyword scan uses `sql_text.strip.blank_literals` from the `sql-text` lib (`depends_on`). It now blanks empty quotes and `[ident]` names, which its old local copy did not. A backslash is an ordinary character, as in SQLite, so `'q\'s'` reads as the literal `'q\'`, the word `s`, and an unterminated literal that blanks the rest of the statement.

- Tool arguments are checked by the `structured-output` module (`depends_on`), found by registry name; the loop has no validator of its own. A required argument that is `None`, `""`, `[]` or `{}` counts as missing unless its schema explicitly accepts it (`minLength: 0`, `minItems: 0`, `minProperties: 0`, an `enum`/`const` holding the value, or `null` in `type`). The old local checker let an empty required argument through. A rejected call is reported to the model as `<json-pointer>: <message>` lines.
