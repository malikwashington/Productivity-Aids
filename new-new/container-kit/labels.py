#!/usr/bin/env python3
"""labels.py - print OCI image labels for the current git checkout, ready for `docker build`.

Answers "which commit is this running image?" before anyone needs to ask. Emits
org.opencontainers.image.{revision,source,version,created} from git so every image is traceable to
its commit and repo. Credentials embedded in a remote URL are stripped, never printed.

Usage:
    docker build $(python labels.py) -t app:1.2.3 .            # sh / bash
    python labels.py --format build-args                       # --build-arg REVISION=... (templates)
    python labels.py --format json | --format env
    python labels.py --repo <dir> --version 1.2.3 --source https://git.example.com/team/app

Inputs:
    --repo      git working tree (default: .)
    --version   override; default `git describe --tags --always --dirty`, else 0.0.0+<shortsha>
    --source    override the repo URL; default `git remote get-url origin` (sanitized)
    SOURCE_DATE_EPOCH  used for `created` (default: commit time of HEAD) - keeps builds reproducible

Outputs:
    args        --label k=v ... (default)
    build-args  --build-arg REVISION=... --build-arg SOURCE=... --build-arg VERSION=... --build-arg CREATED=...
    json / env  the same values as a JSON object / KEY=VALUE lines

Exit codes: 0 ok, 2 not a git repository and no overrides given.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shlex
import subprocess
import sys

PREFIX = "org.opencontainers.image."


def git(repo, *args):
    try:
        r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def sanitize_url(url):
    """Drop credentials; turn scp-style git@host:org/repo(.git) into https://host/org/repo."""
    if not url:
        return url
    m = re.match(r"^[\w.-]+@([\w.-]+):(.+?)(\.git)?$", url)
    if m and "://" not in url:
        return "https://%s/%s" % (m.group(1), m.group(2))
    url = re.sub(r"^(\w+)://[^/@]*@", r"\1://", url)
    url = re.sub(r"^ssh://([\w.-]+)(:\d+)?/", r"https://\1/", url)
    return re.sub(r"\.git$", "", url)


def collect(repo=".", version=None, source=None):
    rev = git(repo, "rev-parse", "HEAD")
    if not rev and not (version and source):
        raise ValueError("%s is not a git repository (pass --version and --source)" % repo)
    if not version:
        desc = git(repo, "describe", "--tags", "--always", "--dirty")
        if desc and re.match(r"^v?\d+\.\d+\.\d+", desc):
            version = desc[1:] if desc.startswith("v") else desc
        else:
            version = "0.0.0+%s" % ((rev or "unknown")[:12])
    sde = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
    epoch = int(sde) if sde.isdigit() else int(git(repo, "log", "-1", "--format=%ct") or 0)
    created = dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"revision": rev or "unknown", "source": sanitize_url(source or git(repo, "remote", "get-url", "origin")
                                                                 or "unknown"),
            "version": version, "created": created}


def render(values, fmt):
    if fmt == "json":
        return json.dumps({PREFIX + k: v for k, v in values.items()}, indent=2)
    if fmt == "env":
        return "\n".join("%s=%s" % (k.upper(), v) for k, v in values.items())
    if fmt == "build-args":
        return " ".join("--build-arg %s" % shlex.quote("%s=%s" % (k.upper(), v)) for k, v in values.items())
    return " ".join("--label %s" % shlex.quote("%s%s=%s" % (PREFIX, k, v)) for k, v in values.items())


def main(argv=None):
    ap = argparse.ArgumentParser(description="OCI labels from git.")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--version")
    ap.add_argument("--source")
    ap.add_argument("--format", choices=("args", "build-args", "json", "env"), default="args")
    a = ap.parse_args(argv)
    try:
        print(render(collect(a.repo, a.version, a.source), a.format))
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
