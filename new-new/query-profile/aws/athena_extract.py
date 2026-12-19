#!/usr/bin/env python3
"""athena_extract.py - export Athena query history as a query_profile.py input CSV, via the aws CLI.

Answers "what has this Athena workgroup been running, and how much did it scan?". Athena has no
history table, so this lists execution ids, then batch-gets them in chunks of 50 (the API limit).

NOT EXECUTED against AWS by the module's tests. Only the JSON-to-rows conversion is tested, using
fixture_batch_get.json.

Usage:
    python athena_extract.py --work-group primary [--max-items 500] [--profile p] [--region r]   # preview
    python athena_extract.py --work-group primary --out history.csv --apply                       # run
    python athena_extract.py --from-json batch.json --out history.csv                             # offline

Then: python ../query_profile.py profile --in history.csv --cost-per-tb 5

Exit codes: 0 ok, 1 aws CLI call failed, 2 bad input. Needs athena:ListQueryExecutions and
athena:BatchGetQueryExecution on the workgroup. Athena keeps 45 days of history.
"""
import argparse
import csv
import json
import shutil
import subprocess
import sys

FIELDS = ["query_text", "duration_ms", "bytes_scanned", "user", "role", "started_at"]


def to_rows(batch: dict, only_succeeded=True) -> list:
    rows = []
    for q in batch.get("QueryExecutions", []):
        st = q.get("Status", {})
        if only_succeeded and st.get("State") != "SUCCEEDED":
            continue
        s = q.get("Statistics", {})
        rows.append({"query_text": q.get("Query", ""),
                     "duration_ms": s.get("EngineExecutionTimeInMillis", s.get("TotalExecutionTimeInMillis", 0)),
                     "bytes_scanned": s.get("DataScannedInBytes", 0),
                     "user": "",  # not in the API; join CloudTrail StartQueryExecution events if you need it
                     "role": q.get("WorkGroup", ""),
                     "started_at": st.get("SubmissionDateTime", "")})
    return rows


def base_cmd(a):
    cmd = ["aws"]
    if a.profile:
        cmd += ["--profile", a.profile]
    if a.region:
        cmd += ["--region", a.region]
    return cmd


def aws_json(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:500])
    return json.loads(r.stdout or "{}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work-group")
    ap.add_argument("--max-items", type=int, default=500)
    ap.add_argument("--profile")
    ap.add_argument("--region")
    ap.add_argument("--from-json")
    ap.add_argument("--out", default="history.csv")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    if a.from_json:
        with open(a.from_json, encoding="utf-8") as f:
            rows = to_rows(json.load(f))
    else:
        if not a.work_group:
            print("--work-group is required", file=sys.stderr)
            return 2
        list_cmd = base_cmd(a) + ["athena", "list-query-executions", "--work-group", a.work_group,
                                  "--max-items", str(a.max_items), "--output", "json"]
        if not a.apply:
            print("preview (add --apply to run):")
            print("  " + " ".join(list_cmd))
            print("  " + " ".join(base_cmd(a) + ["athena", "batch-get-query-execution",
                                                 "--query-execution-ids", "<up to 50 ids>", "--output", "json"]))
            return 0
        if not shutil.which("aws"):
            print("aws CLI not found on PATH", file=sys.stderr)
            return 1
        try:
            ids = aws_json(list_cmd).get("QueryExecutionIds", [])
            rows = []
            for i in range(0, len(ids), 50):
                rows += to_rows(aws_json(base_cmd(a) + ["athena", "batch-get-query-execution",
                                                        "--query-execution-ids", *ids[i:i + 50], "--output", "json"]))
        except (RuntimeError, ValueError) as e:
            print(f"aws call failed: {e}", file=sys.stderr)
            return 1
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} rows to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
