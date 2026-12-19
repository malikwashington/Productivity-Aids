#!/usr/bin/env python3
"""teams_card.py - build a chat-workflow webhook payload carrying an Adaptive Card. Builds only.

Answers "what exactly will we post to the channel?": writes the JSON payload a Workflows-style
incoming webhook expects (a "message" with one Adaptive Card attachment) and prints the notify.py
argv that would deliver it. Nothing is posted by this script.

Usage:
    python teams_card.py --title "Nightly load finished" --text "All checks passed." \
        [--fact Status=ok --fact "Run id=run-001"] [--link "Evidence=https://example.com/run-001"] \
        [--out card.json] [--config ../notify.json] [--channel teams]

Outputs: the payload file (default card.json) and the delivery argv on stdout.
Exit codes: 0 built, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import sys


def pairs(items, what):
    out = []
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"--{what} expects k=v, got {item!r}")
        k, v = item.split("=", 1)
        out.append((k.strip(), v.strip()))
    return out


def build_payload(title: str, text: str, facts=(), links=()) -> dict:
    body = [{"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Medium", "wrap": True},
            {"type": "TextBlock", "text": text, "wrap": True}]
    if facts:
        body.append({"type": "FactSet", "facts": [{"title": k, "value": v} for k, v in facts]})
    card = {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard",
            "version": "1.4", "body": body}
    if links:
        for _, url in links:
            if not url.startswith("https://"):
                raise ValueError(f"link must be https: {url}")
        card["actions"] = [{"type": "Action.OpenUrl", "title": k, "url": v} for k, v in links]
    return {"type": "message", "attachments": [
        {"contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None, "content": card}]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--title", required=True)
    ap.add_argument("--text", required=True)
    ap.add_argument("--fact", action="append", default=[])
    ap.add_argument("--link", action="append", default=[])
    ap.add_argument("--out", default="card.json")
    ap.add_argument("--config", default="../notify.json")
    ap.add_argument("--channel", default="teams")
    a = ap.parse_args(argv)
    try:
        payload = build_payload(a.title, a.text, pairs(a.fact, "fact"), pairs(a.link, "link"))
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
