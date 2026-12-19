# Notify

Render a notification from a reviewed template, check it against an allowlist, and draft it. It is only transmitted when you pass `--send`.

**Technology:** Python 3.9+ (standard library only: `smtplib`, `email`, `urllib`, `hmac`)

## Why

Answers *"can I tell the right people that something happened, without a script or an agent ever
sending something nobody reviewed?"*

In a locked-down environment a sent message cannot be unsent. A typo can go to a distribution list.
A webhook URL can be pasted into a log. A retry loop can mail the same person 400 times. This tool
puts the controls in one place:

- **Drafts by default.** SMTP writes an `.eml` draft that carries `X-Unsent: 1`, so a mail client
  opens it as a draft. A webhook prints its payload. Only `--send` opens a connection.
- **Strict templates.** Every placeholder must be supplied. An unknown one is exit 2, never a blank
  in a sent message.
- **Allowlist, failing closed.** Recipients must be listed exactly or belong to a listed domain.
  Webhook hosts must be listed. An empty allowlist blocks everything.
- **Rate limit.** A sliding window per channel, kept in a JSON state file. Drafts do not count.
- **Secrets by name.** The config holds env var names (`password_env`, `secret_env`, `url_env`),
  never values. A value that appears inline under `password`, `secret`, `token` or `api_key` is
  rejected. Secret values are never printed.

## Usage

```bash
cp notify.example.json notify.json        # then fill in the <placeholders>
python notify.py check  --config notify.json
python notify.py render --config notify.json --template run-complete.md --vars vars.json

# draft (the default): writes outbox/<stamp>-<subject>-<hash>.eml and connects to nothing
python notify.py send --config notify.json --channel email --template run-complete.md --vars vars.json

# transmit after review
python notify.py send --config notify.json --channel email --template run-complete.md --vars vars.json --send

# chat card: build the payload with a vendor builder, then post it through a webhook channel
python teams/teams_card.py --title "Nightly load finished" --text "All checks passed." --fact Status=ok --out card.json
python notify.py send --config notify.json --channel teams --payload-file card.json          # preview
python notify.py send --config notify.json --channel teams --payload-file card.json --send   # post
```

| Command | Does |
|---|---|
| `render` | prints the rendered subject and body |
| `send` | drafts by default. With `--send`, transmits (smtp / webhook). `outbox` and `stdout` channels never transmit. |
| `check` | validates the config, the allowlist coverage of each channel's `to`, and webhook hosts. Reports which env var names are set (never their values). |

### Inputs

| Flag | Meaning |
|---|---|
| `--config` | notify JSON (copy `notify.example.json`). Relative paths resolve beside it. |
| `--channel` | a key under `channels` |
| `--template` | a file in `templates_dir`. Optional `Subject: ...` header lines, then a blank line, then the body. Placeholders are the variable name wrapped in double braces. A path that escapes `templates_dir` is refused. |
| `--vars` / `--var k=v` | a JSON object, and/or repeatable pairs (pairs win) |
| `--to` | recipients (repeatable). Defaults to the channel's `to`. |
| `--payload-file` | webhook only: post this JSON as it is (used with the `teams/` and `slack/` builders) |
| `--send` | actually transmit |

Channel types:

| Type | Keys | Notes |
|---|---|---|
| `smtp` | `host`, `port`, `tls` (`starttls` default \| `ssl` \| `none`), `username_env`, `password_env`, `from`, `to`, `timeout` | `tls: none` requires `allow_plaintext: true` and no login (a local relay only) |
| `webhook` | `url` or `url_env`, `secret_env`, `signature_header` (default `X-Signature-256`), `timestamp_header`, `headers`, `timeout`, `allow_http` | https is required except on loopback |
| `outbox` | `format` (`eml` \| `md`), `dir`, `to` | always a file |
| `stdout` | none | prints the message |

Webhook signing: `X-Signature-256: sha256=<hex HMAC-SHA256(secret, body)>`. When
`timestamp_header` is set, the header carries the unix time and the signed bytes are
`<timestamp>.<body>`, which lets the receiver enforce a skew window (see `../webhook-intake/`).

## Output

- Drafts: `outbox/<UTC stamp>-<subject slug>-<8-char hash>.eml|.md`.
- Previews and `SENT` lines go to stdout. Diagnostics go to stderr.
- Rate-limit state: `rate_limit.state_file` (default `notify-state.json`), holding unix timestamps per channel.

Exit codes: **0** drafted or sent, **1** blocked by the allowlist or rate limit, a refused
recipient, or a failed transmit, **2** bad input or config (unknown variable, missing template,
missing env var, inline secret).

## Vendor payload builders

Each builder writes a file and prints the argv that would deliver it. None of them posts, sends or
calls a CLI.

| Folder | Builds | Delivery argv it prints |
|---|---|---|
| `teams/teams_card.py` | workflow-webhook `message` with one Adaptive Card (1.4) attachment: title, text, FactSet, OpenUrl actions (https only) | `python ../notify.py send --channel teams --payload-file card.json [--send]` |
| `slack/slack_blocks.py` | Block Kit: fallback `text`, header, section, fields, context. User text is escaped (`& < >`) so it cannot form mentions. | `python ../notify.py send --channel slack --payload-file blocks.json [--send]` |
| `ses/ses_draft.py` | SES v2 `send-email` request JSON. SES has no draft folder, so this file is the draft. | `aws sesv2 send-email --cli-input-json file://ses-request.json --region <region>` |
| `graph-mail/graph_draft.py` | mail-API message JSON | `az rest --method post --url .../v1.0/me/messages ...`. This **creates a draft** and does not send. Sending is a separate `/send` call, which is never emitted. |

`ses/` and `graph-mail/` take `--allow-domain` (required) and refuse other recipients.

## Notes

- The tests cover the outbox, SMTP through a fake `smtplib` object (STARTTLS before login,
  refused recipients, rate limit), and webhooks against a local `127.0.0.1` capture server
  (signature verified, URL from env never printed).
- **Not executed:** a real SMTP server, a real chat webhook, and the `aws` / `az` argv printed by
  `ses/` and `graph-mail/`. The payload shapes follow the public formats. Confirm them against your
  tenant's webhook before you rely on them.
- An `.md` template is sent as plain text. There is no HTML rendering, on purpose: what you
  review is what is sent.
- The rate limit is per channel and per state file. It is not a distributed limiter, so concurrent
  senders that share one file can race.
- The templates in `templates/` are not listed in `contributes`, because their double-brace
  placeholders would collide with project-forge's own strict rendering. Copy them by hand.
- Pair this with `../workflow-runner/`: `templates/approval-needed.txt` carries the approve/reject
  commands for a paused approval step.
