#!/usr/bin/env python3
"""Create one GitHub issue per row of a task-list CSV, creating its labels first.

CSV columns: id, title, labels, body   (labels comma-separated inside the cell; body may be multi-line)
Rows with status=done (optional column) are skipped. With --apply, so are rows whose issue
already exists: an issue (open or closed) whose title starts with "<id>: ". A re-run after a
partial failure therefore creates only what is missing.

Prints the gh commands by default; pass --apply to run them. Requires the GitHub CLI (`gh auth login`).

    python create_github_issues.py tasks.csv acme-org/acme-repo           # preview
    python create_github_issues.py tasks.csv acme-org/acme-repo --apply   # create
"""
import argparse
import csv
import json
import shlex
import subprocess
import sys


def run(cmd, apply, what):
    print(f"+ gh {cmd[1]} create {what}" if apply else " ".join(shlex.quote(c) for c in cmd))
    if apply:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)


# gh issue list pages internally; this is the most it will return.
ISSUE_LIST_LIMIT = 100000


def existing_titles(repo):
    """Titles of every issue in the repo, open or closed."""
    out = subprocess.run(["gh", "issue", "list", "-R", repo, "--state", "all",
                          "--limit", str(ISSUE_LIST_LIMIT), "--json", "title"],
                         check=True, capture_output=True, text=True).stdout
    return [i["title"] for i in json.loads(out or "[]")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tasks_csv")
    ap.add_argument("repo", help="<org>/<repo>")
    ap.add_argument("--apply", action="store_true", help="actually create labels and issues")
    args = ap.parse_args()

    with open(args.tasks_csv, newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("status") or "").strip().lower() != "done"]
    missing = {"id", "title"} - set(rows[0].keys() if rows else [])
    if missing:
        sys.exit(f"tasks CSV is empty or missing column(s): {', '.join(sorted(missing))}")

    labels = sorted({l.strip() for r in rows for l in (r.get("labels") or "").split(",") if l.strip()})
    for label in labels:
        run(["gh", "label", "create", label, "-R", args.repo, "--force"], args.apply, label)

    titles = existing_titles(args.repo) if args.apply else []
    skipped = 0
    for r in rows:
        if any(t.startswith(f"{r['id']}: ") for t in titles):
            print(f"= {r['id']} already exists, skipped")
            skipped += 1
            continue
        cmd = ["gh", "issue", "create", "-R", args.repo,
               "--title", f"{r['id']}: {r['title']}", "--body", r.get("body") or ""]
        if (r.get("labels") or "").strip():
            cmd[5:5] = ["--label", ",".join(l.strip() for l in r["labels"].split(",") if l.strip())]
        run(cmd, args.apply, r["id"])

    print(f"{len(rows) - skipped} issue(s), {len(labels)} label(s)"
          f"{f', {skipped} already existed' if skipped else ''}"
          f"{'' if args.apply else ' (preview; add --apply)'}")


if __name__ == "__main__":
    main()
