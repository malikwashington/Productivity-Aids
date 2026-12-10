#!/usr/bin/env python3
"""Create or update AWS Glue jobs (and an optional chained workflow) from one JSON config.

    python deploy_glue_jobs.py config.json            # preview the aws CLI commands
    python deploy_glue_jobs.py config.json --apply    # run them (AWS_PROFILE overrides aws_profile)

Steps: verify the profile is in aws_account_id -> upload each job script to script_s3 ->
create the job, or update it if it exists -> if "workflow" is set and does not exist, create it
with an ON_DEMAND trigger for the first job and a CONDITIONAL trigger (previous job SUCCEEDED)
for each following job. An existing workflow is left untouched.

Config (paths are relative to the config file):
{
  "aws_account_id": "111122223333", "aws_profile": "my-profile", "region": "us-east-1",
  "script_s3": "s3://my-bucket/glue/scripts/dev",
  "glue_role_arn": "arn:aws:iam::111122223333:role/my-glue-role",
  "glue_connection_name": "my-redshift-connection",          (optional)
  "glue_version": "4.0", "worker_type": "G.1X", "number_of_workers": 2,
  "execution_class": "FLEX", "max_retries": 0,               (optional, these defaults)
  "tags": {"key": "value"},                                  (optional)
  "jobs": [{"name": "my-raw-job", "script": "my_raw_job.py",
            "params": "job-parameters/raw-dev.json", "timeout": 60}],
  "workflow": {"name": "my-workflow", "description": "..."}  (optional)
}
"params" is a JSON object of Glue DefaultArguments ({"--key": "value", ...}).
Requires the AWS CLI and a profile with Glue + S3 write and iam:PassRole on the role.
"""
import argparse
import json
import os
import shlex
import subprocess
import sys


class Aws:
    def __init__(self, profile, region, apply):
        self.base = ["aws", "--region", region] + (["--profile", profile] if profile else [])
        self.apply = apply

    def __call__(self, *args, check=True, always=False):
        cmd = self.base + list(args)
        if not (self.apply or always):
            print("  " + " ".join(shlex.quote(c) for c in cmd))
            return None
        r = subprocess.run(cmd, capture_output=True, text=True)
        if check and r.returncode:
            sys.exit(f"aws {' '.join(args[:2])} failed:\n{r.stderr}")
        return r

    def exists(self, *args):
        return subprocess.run(self.base + list(args), capture_output=True).returncode == 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    here = os.path.dirname(os.path.abspath(args.config))
    cfg = json.load(open(args.config, encoding="utf-8"))
    profile = os.environ.get("AWS_PROFILE") or cfg.get("aws_profile")
    aws = Aws(profile, cfg["region"], args.apply)
    s3 = cfg["script_s3"].rstrip("/")
    tags = cfg.get("tags") or {}
    tag_arg = ",".join(f"{k}={v}" for k, v in tags.items())

    print(f"Account check ({profile or 'default profile'} must be in {cfg['aws_account_id']})")
    r = aws("sts", "get-caller-identity", "--query", "Account", "--output", "text", always=True, check=False)
    if r.returncode or r.stdout.strip() != str(cfg["aws_account_id"]):
        msg = f"profile is not in account {cfg['aws_account_id']} ({(r.stdout or r.stderr).strip()[:120]})"
        if args.apply:
            sys.exit(msg + " - aborting")
        print("  WARNING: " + msg)

    for job in cfg["jobs"]:
        name = job["name"]
        params = json.load(open(os.path.join(here, job["params"]), encoding="utf-8"))
        location = f"{s3}/{name}.py"
        print(f"Job {name}")
        aws("s3", "cp", os.path.join(here, job["script"]), location)
        spec = {
            "Role": cfg["glue_role_arn"],
            "Command": {"Name": "glueetl", "PythonVersion": "3", "ScriptLocation": location},
            "DefaultArguments": params,
            "GlueVersion": cfg.get("glue_version", "4.0"),
            "WorkerType": cfg.get("worker_type", "G.1X"),
            "NumberOfWorkers": cfg.get("number_of_workers", 2),
            "MaxRetries": cfg.get("max_retries", 0),
            "Timeout": job.get("timeout", 60),
            "ExecutionClass": cfg.get("execution_class", "FLEX"),
            "ExecutionProperty": {"MaxConcurrentRuns": 1},
        }
        if cfg.get("glue_connection_name"):
            spec["Connections"] = {"Connections": [cfg["glue_connection_name"]]}
        if aws.exists("glue", "get-job", "--job-name", name):
            print("  exists - updating")
            aws("glue", "update-job", "--job-name", name, "--job-update", json.dumps(spec))
        else:
            print("  creating")
            create = dict(spec, Name=name, **({"Tags": tags} if tags else {}))
            aws("glue", "create-job", "--cli-input-json", json.dumps(create))

    wf = cfg.get("workflow")
    if wf:
        print(f"Workflow {wf['name']}")
        if aws.exists("glue", "get-workflow", "--name", wf["name"]):
            print("  exists - leaving as is")
        else:
            t = ["--tags", tag_arg] if tag_arg else []
            aws("glue", "create-workflow", "--name", wf["name"], "--max-concurrent-runs", "1",
                "--description", wf.get("description", ""), *t)
            names = [j["name"] for j in cfg["jobs"]]
            aws("glue", "create-trigger", "--name", f"{wf['name']}-start", "--workflow-name", wf["name"],
                "--type", "ON_DEMAND", "--actions", f"JobName={names[0]}", *t)
            for prev, nxt in zip(names, names[1:]):
                aws("glue", "create-trigger", "--name", f"{wf['name']}-{nxt}", "--workflow-name", wf["name"],
                    "--type", "CONDITIONAL", "--start-on-creation", "--actions", f"JobName={nxt}",
                    "--predicate", f"Logical=AND,Conditions=[{{LogicalOperator=EQUALS,JobName={prev},State=SUCCEEDED}}]",
                    *t)
        start = " ".join(shlex.quote(c) for c in aws.base + ["glue", "start-workflow-run", "--name", wf["name"]])
        print(f"\nStart it with:\n  {start}")

    if not args.apply:
        print("\n(preview only; add --apply to run)")


if __name__ == "__main__":
    main()
