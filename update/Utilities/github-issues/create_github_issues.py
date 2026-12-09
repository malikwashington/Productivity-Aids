#!/usr/bin/env python3
"""Create one GitHub issue per row of a task-list CSV, creating its labels first.

CSV columns: id, title, labels, body   (labels comma-separated inside the cell; body may be multi-line)
Rows with status=done (optional column) are skipped.

Prints the gh commands by default; pass --apply to run them. Requires the GitHub CLI (`gh auth login`).

    python create_github_issues.py tasks.csv acme-org/acme-repo           # preview
    python create_github_issues.py tasks.csv acme-org/acme-repo --apply   # create
"""
import argparse
import csv
import shlex
import subprocess
import sys


def run(cmd, apply, what):
    print(f"+ gh {cmd[1]} create {what}" if apply else " ".join(shlex.quote(c) for c in cmd))
    if apply:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)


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

    for r in rows:
        cmd = ["gh", "issue", "create", "-R", args.repo,
               "--title", f"{r['id']}: {r['title']}", "--body", r.get("body") or ""]
        if (r.get("labels") or "").strip():
            cmd[5:5] = ["--label", ",".join(l.strip() for l in r["labels"].split(",") if l.strip())]
        run(cmd, args.apply, r["id"])

    print(f"{len(rows)} issue(s), {len(labels)} label(s){'' if args.apply else ' (preview; add --apply)'}")


if __name__ == "__main__":
    main()
