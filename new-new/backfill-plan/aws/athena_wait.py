#!/usr/bin/env python3
"""athena_wait.py - start one Athena query with the aws CLI and wait for it to finish.

Answers "did this chunk's query actually succeed?": `aws athena start-query-execution` returns as
soon as the query is accepted, so a backfill ledger driven by it alone would mark chunks done that
later failed. This wraps start + poll and exits 0 only on SUCCEEDED.

NOT EXECUTED in this repo's tests (needs the aws CLI and an AWS account).

Usage:
    python athena_wait.py --sql "<statement>" --work-group <wg> --output s3://<bucket>/<prefix>/
                          [--poll 5] [--timeout 3600] [--profile <p>] [--region <r>]

Exit codes: 0 SUCCEEDED, 1 FAILED/CANCELLED/timed out, 2 bad input or CLI error.
"""
import argparse
import json
import subprocess
import sys
import time


def aws(args, profile, region):
    base = ["aws"] + (["--profile", profile] if profile else []) + (["--region", region] if region else [])
    p = subprocess.run(base + args + ["--output", "json"], capture_output=True, text=True)
    if p.returncode != 0:
        print(p.stderr.strip(), file=sys.stderr)
        sys.exit(2)
    return json.loads(p.stdout or "{}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sql", required=True); ap.add_argument("--work-group", required=True)
    ap.add_argument("--output", required=True); ap.add_argument("--poll", type=float, default=5)
    ap.add_argument("--timeout", type=float, default=3600)
    ap.add_argument("--profile"); ap.add_argument("--region")
    a = ap.parse_args(argv)
    qid = aws(["athena", "start-query-execution", "--query-string", a.sql, "--work-group", a.work_group,
               "--result-configuration", f"OutputLocation={a.output}"], a.profile, a.region)["QueryExecutionId"]
    print(f"started {qid}", flush=True)
    deadline = time.time() + a.timeout
    while time.time() < deadline:
        st = aws(["athena", "get-query-execution", "--query-execution-id", qid], a.profile, a.region)
        state = st["QueryExecution"]["Status"]["State"]
        if state == "SUCCEEDED":
            print(f"SUCCEEDED {qid}")
            return 0
        if state in ("FAILED", "CANCELLED"):
            print(f"{state} {qid}: {st['QueryExecution']['Status'].get('StateChangeReason', '')}", file=sys.stderr)
            return 1
        time.sleep(a.poll)
    print(f"timed out waiting for {qid}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
