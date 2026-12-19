#!/usr/bin/env python3
"""graph_draft.py - build a mail-API message and print the argv that CREATES A DRAFT. Never sends.

Answers "how do I put a reviewed message in someone's Drafts folder instead of sending it?":
POST /me/messages creates a draft and does not send it (sending is a separate /send call this
script never emits). Writes the message JSON and prints the `az rest` argv; nothing is executed.

Usage:
    python graph_draft.py --to data-owner@example.com --subject "Nightly load finished" \
        --body-file body.txt --allow-domain example.com [--html] [--out graph-draft.json]

Outputs: the message JSON (default graph-draft.json) and the argv on stdout.
Exit codes: 0 built, 2 bad input or recipient outside the allowed domains.
"""
from __future__ import annotations

import argparse
import json
import sys

DRAFT_URL = "https://graph.microsoft.com/v1.0/me/messages"


def build_message(to: list, subject: str, body: str, html: bool = False, cc=()) -> dict:
    msg = {"subject": subject, "body": {"contentType": "HTML" if html else "Text", "content": body},
           "toRecipients": [{"emailAddress": {"address": t}} for t in to]}
    if cc:
        msg["ccRecipients"] = [{"emailAddress": {"address": c}} for c in cc]
    return msg


def cli_argv(path: str) -> list:
    return ["az", "rest", "--method", "post", "--url", DRAFT_URL,
            "--headers", "Content-Type=application/json", "--body", f"@{path}"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--to", action="append", required=True)
    ap.add_argument("--cc", action="append", default=[])
    ap.add_argument("--subject", required=True)
    ap.add_argument("--body-file", required=True)
    ap.add_argument("--allow-domain", action="append", required=True)
    ap.add_argument("--html", action="store_true")
    ap.add_argument("--out", default="graph-draft.json")
    a = ap.parse_args(argv)
    allowed = {d.lower().lstrip("@") for d in a.allow_domain}
    bad = [t for t in a.to + a.cc if t.rsplit("@", 1)[-1].lower() not in allowed]
    if bad:
        print(f"error: recipient(s) outside allowed domains: {', '.join(bad)}", file=sys.stderr)
        return 2
    try:
        with open(a.body_file, encoding="utf-8") as fh:
            body = fh.read()
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(build_message(a.to, a.subject, body, a.html, a.cc), fh, indent=2)
    print(f"wrote {a.out}")
    print("create draft (does not send):  " + " ".join(cli_argv(a.out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
