#!/usr/bin/env python3
"""ses_draft.py - write an SES v2 send-email request file and print the CLI argv. Never runs it.

Answers "what would we hand to the cloud mail service, and to whom?": SES has no draft folder, so
the draft IS this request file. It is reviewed, then a person runs the printed `aws sesv2` argv.
This script never calls the CLI or the network, and refuses recipients outside --allow-domain.

Usage:
    python ses_draft.py --from notifications@example.com --to data-owner@example.com \
        --subject "Nightly load finished" --body-file body.txt --allow-domain example.com \
        [--region <region>] [--out ses-request.json]

Outputs: the request JSON (default ses-request.json) and the argv on stdout.
Exit codes: 0 built, 2 bad input or recipient outside the allowed domains.
"""
from __future__ import annotations

import argparse
import json
import sys


def build_request(sender: str, to: list, subject: str, body: str, config_set: str = "") -> dict:
    req = {"FromEmailAddress": sender, "Destination": {"ToAddresses": list(to)},
           "Content": {"Simple": {"Subject": {"Data": subject, "Charset": "UTF-8"},
                                  "Body": {"Text": {"Data": body, "Charset": "UTF-8"}}}}}
    if config_set:
        req["ConfigurationSetName"] = config_set
    return req


def cli_argv(path: str, region: str) -> list:
    return ["aws", "sesv2", "send-email", "--cli-input-json", f"file://{path}", "--region", region]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--from", dest="sender", required=True)
    ap.add_argument("--to", action="append", required=True)
    ap.add_argument("--subject", required=True)
    ap.add_argument("--body-file", required=True)
    ap.add_argument("--allow-domain", action="append", required=True)
    ap.add_argument("--configuration-set", default="")
    ap.add_argument("--region", default="<region>")
    ap.add_argument("--out", default="ses-request.json")
    a = ap.parse_args(argv)
    allowed = {d.lower().lstrip("@") for d in a.allow_domain}
    bad = [t for t in a.to if t.rsplit("@", 1)[-1].lower() not in allowed]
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
        json.dump(build_request(a.sender, a.to, a.subject, body, a.configuration_set), fh, indent=2)
    print(f"wrote {a.out}  (draft request - NOT sent)")
    print("a person runs:  " + " ".join(cli_argv(a.out, a.region)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
