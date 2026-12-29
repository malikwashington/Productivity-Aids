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
| `client_config` | an `../llm-client` config, for live runs. Each response's `usage` may carry only the token counts listed under Notes. |
| `tools` | tool declarations JSON: `name, description, input_schema, effect, handler ("file.py:function"), config` |
| `allow` | the per-agent allowlist (default: every declared tool) |
| `policy` | `{"write": "allow|approve|deny", "irreversible": "approve|deny"}`. `allow` for irreversible is treated as `approve`. |
| `approver` | `{"type": "file", "dir", "timeout_s", "poll_s"}` \| `{"type": "interactive", "timeout_s"}` \| `{"type": "deny"}`, or a Python callable `(request) -> (ok, ref)`; only `ok is True` with a valid `ref` (see Notes: Approval files) approves |
| `budgets` | `max_steps, max_tokens, max_cost_usd, max_wall_s` |
| `loop_detection.max_repeats` | stop when the same tool with the same args repeats more than N times |
| `tool_result_max_chars` | truncation cap for each tool result |
| `screen` | `"file.py:function"` taking the text and returning a str, or a dict with `text` / `blocked` / `reasons` (for example `../injection-pack`) |
| `audit` | `{"path": ...}`. Uses `../llm-audit`, else a built-in writer with the same chain format. |
| `--mock` | `{"turns": [{"text", "tool_calls": [{id, name, input}], "usage", "cost_usd"}]}`. `usage` takes the token counts listed under Notes; any other numeric key stops the run. |

## Output

- stdout gets the final text; stderr gets a status line.
- `--report` writes `{status, reason, steps, final_text, usage, cost_usd, wall_s, tool_log[], model}`.
- Each `tool_log` entry records `tool, effect, decision (allow|approved|rejected|deny|invalid_args|unavailable|loop_stopped), approval_ref, args_sha256, is_error`.
- The audit gets one record per model step (`kind: model`) and one per tool step (`kind: tool`: `decision`, `approval_ref`, and `rejection_ref`, `policy_error` and `approval_error` when the tool log has them). Every call except an allowed read also gets a record written before the tool runs: `kind: approval` for an approved call, `kind: dispatch` for one that the policy or `decide()` allowed. See Notes: Audit before dispatch.

Exit codes: 0 completed; 1 stopped early (`budget_exhausted`, `loop_detected`, `refused`, `error`) with the partial report written; 2 bad config or tool declaration.

## Notes

- **The example SQL tool** (`tools/sql_read.py`) has three independent layers:
  1. A statement check. It uses the repo's parse-tree guardrail (the sql-and-write-gates module's `sql_guardrail.py` `check()`) when sqlglot is installed and the tool config sets `allowed_schemas`. Otherwise it uses a built-in string-aware SELECT-only check.
  2. A read-only connection (`mode=ro`, `query_only`).
  3. A sqlite authorizer that denies everything except SELECT/READ and safe functions.

  The guardrail expects `<catalog>.<schema>.<table>` names, which suits warehouse dialects. For sqlite, the built-in path is the default.
- **Approval files.** Write `<id>.approved` atomically: write a temp file in the same folder (for example `<id>.approved.tmp`), then rename it to `<id>.approved`. The loop treats an approval file as a decision only once it is a valid approval document. That means a regular file of at most 64 KiB of strict UTF-8 JSON: no `NaN`/`Infinity`, no duplicate key in any object, nesting at most 32 deep, every number at most 100 characters and every float finite (so a 4301-digit integer or `1e400` is refused on every Python version), and a top level that is an object. A symlink, named pipe or device is not read: the file is opened without blocking or following links, and checked and read on that open file. The one exception is a window: if the open finds no file and one appears just after, it is read by path. That read follows a link, blocks on a pipe with no writer, accepts a pipe's written content and has no size bound until it has read everything. Only a writer of the approvals folder can use it; it is a known gap, parked for a later fix. The object's `ref` must be a valid reference: 1 to 200 characters, each printable ASCII (U+0021 to U+007E) or a space, at least one a letter or digit, and no leading or trailing space. Every URL fits (`https://changes.example/view?id=743`), because a non-ASCII URL is percent-encoded. A reference is an identifier a person must be able to read back from the audit, so the set is closed: an invisible filler (a variation selector, U+3164 and the other Hangul fillers, U+2800), a control character, an accented or non-Latin letter, a homoglyph or any other character outside it is refused, and the refusal names the character. Known gap: a reference written with non-ASCII letters (a ticket title in another script) is refused too; percent-encode it or use an ASCII id. The interactive approver builds its ref from the request id and the user name with every other character replaced by `_`. The same reference rule applies to a callable approver's ref. While the file is empty, partial, not UTF-8, not an object or unreadable (a directory, no permission), the loop keeps waiting, and at `timeout_s` it rejects and writes `<id>.expired` with the last problem it saw. A document that is not valid is waited on like a partial file. A complete object whose `ref` is missing or not valid is refused at once, never approved, and `<id>.refused` says why: the ref is what the report and the audit record as the evidence for the approval. `<id>.rejected` rejects whatever it holds, and wins if both files exist. It is checked before and after the approval is read; if the loop cannot tell whether it exists (a permission or I/O error), that poll is not an approval and the loop keeps waiting. The folder, clock and poll interval are read once per request, so changing them during the wait changes nothing. Nothing read at or after `timeout_s` approves, even a file completed a moment late. The loop reads every `poll_s` up to the deadline: a read counts if it started before the deadline and the clock is still before it when the read ends, and the sleeps are clamped so that the last read starts close to the deadline: at most about two reads' durations plus 0.5 ms before it. So an approval written closer to the deadline than that can miss; nothing written earlier is ignored. If the loop cannot write the request or a marker (a read-only folder), it rejects with `(False, None, "<reason>")` instead of raising. The same rule covers a callable approver: only `(True, "<valid ref>")` approves; `(False, ref)` or `(False, ref, "<reason>")` rejects; any other answer, or an exception from the approver, is a rejection, with `approval_error` in its `tool_log` entry. `Agent.decide(tool)` is the policy hook. The loop always asks `self.decide(tool)`, so an instance attribute, a subclass method or property, a replaced `Agent.decide`, `__getattribute__`, and an override of `_decide` all decide. Only an exact `allow`, `approve` or `deny` from it is used; anything else, or an exception, denies. The policy is checked again at each call: a `policy.write`/`policy.irreversible` value or a tool effect that is not one of the known strings (for example one changed after the agent was built) denies the call, with `policy_error` naming the value.
- **Request ids.** The agent names each approval request `<run>-s<step>-c<n>-<tool>-<args hash>`. `<run>` is 12 random hex characters, new for every `run()`, and `n` counts the agent's requests, so two calls never share an id: the same call twice in one step needs two approvals, and a decision file left from another call or run never answers a new request. Answer each request by its own id. (A caller that drives `FileApprover` itself must not reuse ids; the approver does not check a decision file's age.)
- **Audit before dispatch.** No call except an allowed read runs without its audit record already written. An approved call (any effect) gets `kind: approval`; a `write`, or an `irreversible` tool that an overridden `decide()` allowed, gets `kind: dispatch`. If that write fails, the tool does not run: an approved call becomes `rejected` (`approval_error`), an allowed one `deny` (`policy_error`). With an audit configured, an allowed `write` call now costs two records instead of one (dispatch and tool); read calls and approved calls are as before. The tool's effect, handler and config, and the audit sink, are read once at the start of the call. Effects are compared by exact type, so a `str` subclass cannot pass as `read`. The base policy decides on that effect. The handler gets `dict(tool.config)`, a shallow copy, so nested values are shared and state a handler keeps there (a duplicate-send list, a rate limiter, a client) carries to the next call. The config is not compared before dispatch: the approver sees the tool, the effect and the arguments, never the config. Just before the handler runs, the effect, the handler and the arguments' hash are checked again. If any changed (an approver that edits the arguments, a tool whose `effect` is a property), the call is denied with `policy_error`. So a `kind: approval` or `kind: dispatch` record means "cleared to run", and the `kind: tool` record says what happened. In the audit, `approval_ref` is set only when the call ran under the approval. An approver's ref on a rejection is `rejection_ref`. When the approval's audit write fails, the ref is dropped and named in `approval_error`. When the re-check denies a call whose approval record is already written, the tool record has `approval_ref: null` and `superseded_approval_ref` with that ref, plus the reason in `policy_error`. Every tool record whose call had a pre-dispatch record names its kind in `pre_dispatch`, so a reader pairs the two by step, tool and `args_sha256`. The `tool_log` keeps a plain rejection's ref in `approval_ref`, as before. llm-audit's `report` does not count the `approval` and `dispatch` records as calls, so an approved call counts as it did before the approval record existed; `export` and `siem/cef.py` show the kind (`kind` column, `cat=`). In CEF the pre-dispatch records are severity 5, event `tool.cleared`, so an approved call is one severity-8 event. Upgrade llm-audit with agent-loop: an older report counts a pre-dispatch record as a call, so it overcounts logs written after this change. "Records with an approval_ref" no longer counts rejections, because a rejected record no longer has one.
- A rejected or denied action is returned to the model as an `is_error` tool_result that says not to retry, so the model can carry on without it.
- If `max_cost_usd` is set and a model call comes back unpriced, the run stops (fail closed). Fill in `../llm-client/pricing.json` first.
- **Usage keys.** A response's `usage` (any mapping: a dict, a read-only mapping, a `UserDict`; it is read once through its keys) may hold these counts: `input_tokens`, `output_tokens`, `cache_read`, `cache_write`, `cache_write_1h`. These are the keys `../llm-client` normalizes every provider's usage to. Every class counts toward `max_tokens`. `cache_write_1h` is part of `cache_write`, so it is counted only when `cache_write` is absent.
  - A missing count is 0.
  - A string of decimal digits, such as `"6"`, counts as its number. Any other count that is not a non-negative whole number stops the run with status `error` and reason `malformed usage: <key>=<value>`.
  - A numeric key the loop does not know also stops the run as malformed usage, for example `malformed usage: unknown field cache_creation_input_tokens=10`. The exception is `total_tokens` (OpenAI's aggregate): it is ignored when it is no more than the tokens the known counts add up to, and stops the run when it is more.
  - In every such stop, the response's tool calls are not run.
  - A non-numeric key, such as `service_tier`, is ignored.
  - If you drive the loop with your own client, map the provider's fields to these names first.
- A tool exception is reported to the model as `Tool failed: <Type>: <message>`. The stack trace is never sent.
- `anthropic/translate.py` and `openai-compatible/translate.py` convert the tool and message shapes if you drive the loop with your own client instead of `../llm-client`.
- `send_notification` in the example is **simulated**: it appends to an outbox file. Swap in your approved channel; the loop's approval gate stays in front of it.

- The `sql_read` tool's keyword scan uses `sql_text.strip.blank_literals` from the `sql-text` lib (`depends_on`). It now blanks empty quotes and `[ident]` names, which its old local copy did not. A backslash is an ordinary character, as in SQLite, so `'q\'s'` reads as the literal `'q\'`, the word `s`, and an unterminated literal that blanks the rest of the statement.

- Tool arguments are checked by the `structured-output` module (`depends_on`), found by registry name; the loop has no validator of its own. A required argument that is `None`, `""`, `[]` or `{}` counts as missing unless its schema explicitly accepts it (`minLength: 0`, `minItems: 0`, `minProperties: 0`, an `enum`/`const` holding the value, or `null` in `type`). The old local checker let an empty required argument through. A rejected call is reported to the model as `<json-pointer>: <message>` lines.
