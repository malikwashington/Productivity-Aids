#!/usr/bin/env python3
"""slack_blocks.py - build a Block Kit incoming-webhook payload. Builds only.

Answers "what exactly will we post to the channel?": writes the JSON an incoming webhook accepts
(fallback `text` plus `blocks`: header, section, optional fields and context) and prints the
notify.py argv that would deliver it. Nothing is posted by this script. User text is escaped
(&, <, >) so it cannot form mentions or links.

Usage:
    python slack_blocks.py --title "Nightly load finished" --text "All checks passed." \
        [--field Status=ok] [--context "rendered by notify"] [--out blocks.json] \
        [--config ../notify.json] [--channel slack]

Outputs: the payload file (default blocks.json) and the delivery argv on stdout.
Exit codes: 0 built, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import sys


def esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_payload(title: str, text: str, fields=(), context: str = "") -> dict:
    if len(title) > 150:
        raise ValueError("header text is limited to 150 characters")
    blocks = [{"type": "header", "text": {"type": "plain_text", "text": title}},
              {"type": "section", "text": {"type": "mrkdwn", "text": esc(text)}}]
    if fields:
        if len(fields) > 10:
            raise ValueError("a section holds at most 10 fields")
        blocks.append({"type": "section", "fields": [
            {"type": "mrkdwn", "text": f"*{esc(k)}*\n{esc(v)}"} for k, v in fields]})
    if context:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": esc(context)}]})
    return {"text": f"{title}: {text}"[:300], "blocks": blocks}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--title", required=True)
    ap.add_argument("--text", required=True)
    ap.add_argument("--field", action="append", default=[])
    ap.add_argument("--context", default="")
    ap.add_argument("--out", default="blocks.json")
    ap.add_argument("--config", default="../notify.json")
    ap.add_argument("--channel", default="slack")
    a = ap.parse_args(argv)
    try:
        fields = []
        for f in a.field:
            if "=" not in f:
                raise ValueError(f"--field expects k=v, got {f!r}")
            k, v = f.split("=", 1)
            fields.append((k.strip(), v.strip()))
        payload = build_payload(a.title, a.text, fields, a.context)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    argv_preview = ["python", "../notify.py", "send", "--config", a.config, "--channel", a.channel,
                    "--payload-file", a.out]
    print(f"wrote {a.out}")
    print("preview (draft):  " + " ".join(argv_preview))
    print("deliver:          " + " ".join(argv_preview + ["--send"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
