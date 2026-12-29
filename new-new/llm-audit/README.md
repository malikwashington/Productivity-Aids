# LLM Audit

An append-only, hash-chained JSONL log of every model call. `verify` exits 1 if a line is edited, removed or reordered.

**Technology:** Python 3.9+ standard library only

## Why

Answers *"who asked which model what, for which purpose, at what cost, and can you prove nobody has
touched the log since?"*.

When someone asks to see the AI usage trail, a plain application log is not evidence. Anyone with
write access can delete the embarrassing line. Here every record carries the sha256 of the record
before it. Editing a line breaks its own hash. Recomputing that hash breaks the link from the next
record. Deleting or reordering lines breaks the sequence. By default the log holds **no prompt
content at all**, only hashes, so the log does not become a second copy of sensitive data.

## Usage

```bash
# llm-client writes here automatically when its config has "audit": {"path": "out/llm-audit.jsonl"}
python llm_audit.py append --log out/llm-audit.jsonl --event @event.json      # manual / other tools

python llm_audit.py verify --log out/llm-audit.jsonl          # CI or a scheduled check; exit 1 on a break
python llm_audit.py report --log out/llm-audit.jsonl --out AUDIT.md
python llm_audit.py export --log out/llm-audit.jsonl --csv audit.csv
python siem/cef.py --log out/llm-audit.jsonl --syslog --host <hostname> | <your approved shipper>
```

```python
from llm_audit import AuditLog, verify
log = AuditLog("out/llm-audit.jsonl", content="hash", rotate="daily")
log.append({"actor": "svc-report", "purpose": "summary", "model": "claude-sonnet-5-5",
            "tokens": {"input_tokens": 10, "output_tokens": 5}, "cost": None,
            "prompt": "...", "response": "..."})       # prompt/response are hashed, not stored
problems = verify("out/llm-audit.jsonl")             # [] when clean
```

### Inputs

| Option | Meaning |
|---|---|
| `--log` / `path` | the log. With daily rotation, pass the base path; `<stem>-YYYY-MM-DD.jsonl` siblings are found automatically. |
| `content` | `hash` (default) \| `redacted` \| `full` (see below) |
| `rotate` | `daily`, or omit for one file |
| `redact` | a `str -> str` function for `redacted` mode. The default is a basic built-in (emails, key-like strings, bearer tokens, long digit runs). |
| `--allow-truncated-head` | verify a log whose old files were archived, so it no longer starts at seq 1 |

Event keys: `actor, purpose, provider, model, params, prompt_sha256, response_sha256, redaction_profile, tokens, cost, tool_calls, approval_ref`, plus optional `prompt` / `response` text. Any other key is kept under `extra`.

## Output

One JSON object per line:
`seq, ts, actor, purpose, provider, model, params, prompt_sha256, response_sha256, redaction_profile, tokens, cost, tool_calls, approval_ref, content_mode, [content | content_ref], [extra], prev_sha256, sha256`.

`verify` reports `edited`, `gap`, `reordered or duplicated`, `does not link`, and `head truncated`. It also checks that every `content_ref` in `full` mode matches a line in the content file.

Exit codes: 0 ok, 1 verify found a problem, 2 bad input.

## Notes

- **Content modes.** `hash` keeps the log safe to share with auditors. `redacted` stores what the redaction hook left. Pair it with `../redact` and record the profile name. `full` writes content to a separate `<log>.content.jsonl`, created owner-only (0600) where POSIX modes apply. On Windows, put the log folder under a restrictive ACL instead.
- The hash chain proves *integrity*, not *authenticity*: someone with write access could rewrite the whole chain. For that threat, ship the lines to a SIEM or write-once store as they are written (`siem/cef.py`), or periodically anchor the latest `sha256` somewhere the writer cannot change, such as a ticket, a signed commit or WORM storage.
- Appends take a lock file (`<log>.lock`, from the `holder-lock` lib), so concurrent writers do not interleave. A lock is broken only when it names this host and a process that is no longer running; age alone never breaks it. llm-client and deploy-evidence use the same lib, so there is one copy of the lock. `_kitpath.py` is the registry bootstrap that finds it (drift group `kitpath`).
- `verify` finds edited records and broken links with the `content-pins` lib's `chain_verify` (`depends_on`): row position is its index, the recomputed record hash its payload digest, and each run of rows after an unreadable row or one with no `sha256` is checked from its own first index (`from_checkpoint`). The seq, gap, reorder and genesis checks stay here, so messages and on-disk hashes are unchanged. An empty log still reports `no records found`.
- CEF severity is 3 for a normal call, 6 when tools were called, and 8 when an `approval_ref` is present. agent-loop's pre-dispatch records (`kind: approval` or `dispatch`) are severity 5 with the event `tool.cleared` ("Tool cleared to run", syslog notice), so an approved call is one severity-8 event, its `kind: tool` record. A record's `kind` (top level, or under `extra`) is sent as `cat=`.
- **Record kinds.** agent-loop writes `kind: model`, `kind: tool`, and, just before a tool runs, `kind: approval` or `kind: dispatch`. `report` does not count the `approval` and `dispatch` records as calls: they stay in the chain, are verified, and are listed under "Not counted as calls", but they do not add to the call, tool or approval_ref counts, so an approved call is not counted twice. Every other record, with no kind or any other kind, is counted as a call. `export` adds a `kind` column at the end. Upgrade this reader together with agent-loop: a reader older than this change counts the pre-dispatch records as calls, and so overcounts logs written after it. "Records with an approval_ref" no longer includes rejections, because agent-loop records a rejection's ref as `rejection_ref`.
