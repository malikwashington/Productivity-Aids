#!/usr/bin/env python3
"""mirror_manifest.py - list exactly the artifacts to request for an internal mirror or offline cache.

Answers "what precisely do I ask the platform team to mirror so this project builds with no internet?".
In a locked-down environment every package is requested, reviewed and imported by someone else; a
vague "we need numpy" costs a week, an exact name + version + hash list costs a day.

Usage:
    python mirror_manifest.py --root <repo> [--format text|json|csv] [--out manifest.txt]
                              [--include-dev] [--ecosystem pypi --ecosystem npm ...]

Inputs:
    --root        folder with lockfiles (same discovery as sbom.py)
    --format      text (default, grouped per ecosystem), json, or csv
    --include-dev keep npm dev-only entries (you usually DO need them for the build agent)
    --ecosystem   restrict to pypi | npm | nuget | maven | terraform (repeatable)

Outputs:
    One entry per unique artifact:
      pypi       name==version + every sha256 hash the lockfile allows
      npm        name@version + resolved tarball URL + integrity
      nuget      id version
      maven      group:artifact:version
      terraform  provider address + version + h1/zh hashes (feeds `terraform providers mirror`)
    Unpinned entries (no exact version) are listed under UNPINNED: they cannot be mirrored exactly.

Exit codes: 0 ok, 1 there are unpinned entries (manifest still written), 2 bad input.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lockfiles  # noqa: E402

ECOSYSTEMS = ("pypi", "npm", "nuget", "maven", "terraform")


def collect(root, include_dev=False, ecosystems=None):
    comps, errors = lockfiles.discover(root)
    items, unpinned = {}, []
    for c in comps:
        if ecosystems and c["ecosystem"] not in ecosystems:
            continue
        if c.get("dev") and not include_dev:
            continue
        if not c.get("version") or (c["ecosystem"] in ("nuget", "maven") and
                                    any(ch in c["version"] for ch in "[](),*$")):
            unpinned.append({"ecosystem": c["ecosystem"], "name": c["name"],
                             "spec": c.get("spec") or c.get("version") or "", "source": c["source"]})
            continue
        key = (c["ecosystem"], c["name"].lower() if c["ecosystem"] == "pypi" else c["name"], c["version"])
        it = items.setdefault(key, {"ecosystem": c["ecosystem"], "name": c["name"], "version": c["version"],
                                    "hashes": set(), "sources": set(), "resolved": None, "integrity": None,
                                    "address": c.get("address")})
        it["sources"].add(c["source"])
        for h in c.get("hashes") or []:
            it["hashes"].add("%s:%s" % (h["alg"].lower().replace("-", ""), h["content"]))
        for h in c.get("tf_hashes") or []:
            it["hashes"].add(h)
        it["resolved"] = it["resolved"] or c.get("resolved")
        it["integrity"] = it["integrity"] or c.get("integrity")
    out = []
    for key in sorted(items):
        it = items[key]
        it["hashes"] = sorted(it["hashes"])
        it["sources"] = sorted(it["sources"])
        out.append(it)
    unpinned.sort(key=lambda u: (u["ecosystem"], u["name"], u["source"]))
    return out, unpinned, errors


def coordinate(it):
    e = it["ecosystem"]
    if e == "pypi":
        return "%s==%s" % (it["name"], it["version"])
    if e == "npm":
        return "%s@%s" % (it["name"], it["version"])
    if e == "nuget":
        return "%s %s" % (it["name"], it["version"])
    if e == "maven":
        return "%s:%s" % (it["name"], it["version"])
    return "%s %s" % (it.get("address") or it["name"], it["version"])


def render_text(items, unpinned):
    buf = io.StringIO()
    for eco in ECOSYSTEMS:
        group = [i for i in items if i["ecosystem"] == eco]
        if not group:
            continue
        buf.write("## %s (%d)\n" % (eco, len(group)))
        for it in group:
            buf.write(coordinate(it) + "\n")
            if it.get("resolved"):
                buf.write("    url: %s\n" % it["resolved"])
            if it.get("integrity"):
                buf.write("    integrity: %s\n" % it["integrity"])
            for h in it["hashes"]:
                buf.write("    hash: %s\n" % h)
        buf.write("\n")
    if unpinned:
        buf.write("## UNPINNED (%d) - pin these before requesting a mirror\n" % len(unpinned))
        for u in unpinned:
            buf.write("%s %s %s  (%s)\n" % (u["ecosystem"], u["name"], u["spec"], u["source"]))
    return buf.getvalue()


def render_csv(items, unpinned):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["ecosystem", "coordinate", "name", "version", "url", "integrity", "hashes", "sources", "status"])
    for it in items:
        w.writerow([it["ecosystem"], coordinate(it), it["name"], it["version"], it.get("resolved") or "",
                    it.get("integrity") or "", " ".join(it["hashes"]), " ".join(it["sources"]), "pinned"])
    for u in unpinned:
        w.writerow([u["ecosystem"], "", u["name"], u["spec"], "", "", "", u["source"], "UNPINNED"])
    return buf.getvalue()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Exact artifact list for an internal mirror.")
    ap.add_argument("--root", default=".")
    ap.add_argument("--format", choices=("text", "json", "csv"), default="text")
    ap.add_argument("--out")
    ap.add_argument("--include-dev", action="store_true")
    ap.add_argument("--ecosystem", action="append", choices=ECOSYSTEMS)
    a = ap.parse_args(argv)
    if not os.path.isdir(a.root):
        print("error: --root is not a directory", file=sys.stderr)
        return 2
    items, unpinned, errors = collect(a.root, a.include_dev, set(a.ecosystem or []))
    for e in errors:
        print("warning: " + e, file=sys.stderr)
    if a.format == "json":
        text = json.dumps({"artifacts": items, "unpinned": unpinned}, indent=2) + "\n"
    elif a.format == "csv":
        text = render_csv(items, unpinned)
    else:
        text = render_text(items, unpinned)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        print("wrote %s: %d artifact(s), %d unpinned" % (a.out, len(items), len(unpinned)), file=sys.stderr)
    else:
        sys.stdout.write(text)
    return 1 if unpinned else 0


if __name__ == "__main__":
    sys.exit(main())
