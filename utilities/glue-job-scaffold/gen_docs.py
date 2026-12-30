#!/usr/bin/env python3
"""Render a deployment parameter sheet for the jobs in a deploy_glue_jobs.py config.

    python gen_docs.py config.json > DEPLOYMENT.md

Output: a settings table, a table of DefaultArguments shared by every job, and one table per job
with its own arguments. Tables come from the mdtable folder inside the registered module "utilities" (found through the nearest
registry.json above this script; ../mdtable beside it when there is none), so they read as tables in plain text too.
Optional per-key notes: add "notes": {"--key": "why it is set this way"} to the config.
"""
import json
import os
import sys



def _mdtable_dir():
    """The mdtable folder: through the nearest registry.json above this script, else ../mdtable."""
    here = os.path.dirname(os.path.realpath(__file__))
    try:
        folder = here
        while True:
            reg = os.path.join(folder, "registry.json")
            if os.path.isfile(reg):
                with open(reg, encoding="utf-8") as fh:
                    path = json.load(fh)["modules"]["utilities"]["path"]
                found = os.path.join(folder, path, "mdtable")
                if os.path.isdir(found):
                    return found
                break
            parent = os.path.dirname(folder)
            if parent == folder:
                break
            folder = parent
    except Exception:
        pass
    return os.path.join(here, "..", "mdtable")


sys.path.insert(0, _mdtable_dir())
from mdtable import table  # noqa: E402

SKIP = ("--enable-", "--TempDir", "--spark-event-logs-path", "--job-language", "--conf")


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    path = sys.argv[1]
    here = os.path.dirname(os.path.abspath(path))
    with open(path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    if not cfg.get("jobs"):
        sys.exit(f"{path} lists no jobs")
    notes = cfg.get("notes", {})
    params = {}
    for j in cfg["jobs"]:
        with open(os.path.join(here, j["params"]), encoding="utf-8") as fh:
            params[j["name"]] = json.load(fh)

    def keep(k):
        return not k.startswith(SKIP)

    names = list(params)
    common = {k: v for k, v in params[names[0]].items()
              if keep(k) and all(params[n].get(k) == v for n in names)}

    settings = [
        ["Account / region", f"{cfg['aws_account_id']} / {cfg['region']}", ""],
        ["Glue version / workers", f"{cfg.get('glue_version', '4.0')} / {cfg.get('worker_type', 'G.1X')}"
                                   f" x {cfg.get('number_of_workers', 2)}", ""],
        ["IAM role", cfg["glue_role_arn"], ""],
        ["Connection", cfg.get("glue_connection_name", "-"), ""],
        ["Scripts", cfg["script_s3"], ""],
        ["Timeouts (min)", ", ".join(f"{j['name']}={j.get('timeout', 60)}" for j in cfg["jobs"]), ""],
    ]
    if cfg.get("tags"):
        settings.append(["Tags", ", ".join(f"{k}={v}" for k, v in cfg["tags"].items()), ""])
    if cfg.get("workflow"):
        settings.append(["Workflow", cfg["workflow"]["name"], "jobs chained in config order"])

    out = ["# Glue job deployment", "", "## Settings", "",
           table(["Setting", "Value", "Notes"], settings, [22, 32, 16]), ""]
    if common:
        out += ["## Arguments on every job", "",
                table(["Key", "Value", "Notes"], [[k, v, notes.get(k, "")] for k, v in common.items()],
                      [24, 30, 16]), ""]
    for n in names:
        own = [[k, v, notes.get(k, "")] for k, v in params[n].items() if keep(k) and k not in common]
        if own:
            out += [f"## {n}", "", table(["Key", "Value", "Notes"], own, [24, 30, 16]), ""]
    out.append("Console-default arguments (--enable-*, --TempDir, --conf, ...) are omitted.")
    print("\n".join(out))


if __name__ == "__main__":
    main()
