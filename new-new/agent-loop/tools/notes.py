"""tools/notes.py - example WRITE and IRREVERSIBLE tools for agent_loop.

write_note(args, ctx)          effect "write": writes <notes_dir>/<slug>.md inside the configured folder only
send_notification(args, ctx)   effect "irreversible": SIMULATED - appends to <outbox>.jsonl. Replace the
                               body with your approved channel; the agent loop will still demand approval.
"""
import datetime as dt
import json
import re
from pathlib import Path


def _base(ctx, key, default):
    p = Path(ctx.get(key, default))
    return p if p.is_absolute() else Path(ctx.get("_base", ".")) / p


def write_note(args, ctx):
    slug = re.sub(r"[^a-z0-9-]+", "-", args["title"].lower()).strip("-")[:60] or "note"
    folder = _base(ctx, "notes_dir", "out/notes").resolve()
    target = (folder / f"{slug}.md").resolve()
    if folder not in target.parents:
        raise ValueError("path escapes the notes folder")
    folder.mkdir(parents=True, exist_ok=True)
    target.write_text(f"# {args['title']}\n\n{args['body']}\n", encoding="utf-8")
    return f"wrote {target.name} ({len(args['body'])} chars)"


def send_notification(args, ctx):
    outbox = _base(ctx, "outbox", "out/outbox.jsonl")
    outbox.parent.mkdir(parents=True, exist_ok=True)
    rec = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(), "channel": args["channel"], "message": args["message"]}
    with outbox.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    return f"queued to {args['channel']} (simulated)"
