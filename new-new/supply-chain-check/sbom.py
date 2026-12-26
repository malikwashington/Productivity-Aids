#!/usr/bin/env python3
"""sbom.py - build a CycloneDX 1.5 JSON SBOM from lockfiles with stdlib parsers, and diff two SBOMs.

Answers "exactly which third-party components ship in this build, and what changed since the last
one?". Generated from the lockfiles in the repo, not by installing anything, so it runs on a
locked-down build agent with no package manager and no network.

Usage:
    python sbom.py generate --root <repo> [--out sbom.cdx.json] [--name app] [--version 1.2.3]
                            [--include-dev]
    python sbom.py diff <old.cdx.json> <new.cdx.json> [--json] [--fail-on-change]

Inputs:
    --root          folder holding requirements*.txt, poetry.lock, package-lock.json, *.csproj,
                    pom.xml, .terraform.lock.hcl (searched recursively; vendored dirs skipped)
    --name/--version  metadata.component (default: folder name / 0.0.0)
    --include-dev   keep npm entries marked "dev": true (default: dropped - they do not ship)
    SOURCE_DATE_EPOCH  if set, used for metadata.timestamp; otherwise no timestamp is written, so
                    the same inputs always produce byte-identical output

Outputs:
    generate  CycloneDX 1.5 JSON (stdout, or --out). serialNumber is a uuid5 over the component
              list, so it is stable for identical content.
    diff      added / removed / changed (version) components, keyed by ecosystem + name.

Exit codes: 0 ok (diff: also when changes exist, unless --fail-on-change), 1 changes found with
--fail-on-change, 2 bad input.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import datetime as dt
import json
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lockfiles  # noqa: E402

TOOL = {"vendor": "stay-ready", "name": "supply-chain-check/sbom.py", "version": "0.1.0"}
NS = uuid.UUID("6f6c6b2a-3d1e-4c55-9a51-000000000001")


def to_cdx_component(c):
    out = {"type": "library", "bom-ref": c["purl"], "name": c["name"], "purl": c["purl"]}
    if c["ecosystem"] == "maven":
        g, _, a = c["name"].partition(":")
        out["group"], out["name"] = g, a
    if c["ecosystem"] == "npm" and c["name"].startswith("@") and "/" in c["name"]:
        g, n = c["name"].split("/", 1)
        out["group"], out["name"] = g, n
    if c.get("version"):
        out["version"] = c["version"]
    hashes = sorted({(h["alg"], h["content"]) for h in c.get("hashes") or []})
    if c.get("integrity", None):
        alg, _, b64 = c["integrity"].split()[0].partition("-")
        try:
            hx = base64.b64decode(b64, validate=True).hex()
            hashes.append(({"sha512": "SHA-512", "sha384": "SHA-384", "sha256": "SHA-256",
                            "sha1": "SHA-1"}.get(alg, alg.upper()), hx))
        except (ValueError, TypeError, binascii.Error):
            pass
    if hashes:
        out["hashes"] = [{"alg": a, "content": h} for a, h in sorted(set(hashes))]
    if c.get("license"):
        out["licenses"] = [{"expression": c["license"]}] if (" OR " in c["license"] or " AND " in c["license"]) \
            else [{"license": {"id": c["license"]}}]
    props = [{"name": "stay-ready:source", "value": c["source"]}]
    if c.get("scope"):
        props.append({"name": "maven:scope", "value": c["scope"]})
    out["properties"] = props
    if c["ecosystem"] == "terraform":
        out["type"] = "application"
    return out


def build(root, name=None, version=None, include_dev=False, only=None, epoch=None):
    """CycloneDX document and parse errors for the lockfiles under root. `only` limits it to lockfiles
    whose relative path is in that set; `epoch` (else SOURCE_DATE_EPOCH) stamps metadata.timestamp."""
    comps, errors = lockfiles.discover(root)
    if only is not None:
        comps = [c for c in comps if c["source"] in only]
        errors = [e for e in errors if e.split(": cannot parse", 1)[0] in only]
    seen, cdx = set(), []
    for c in comps:
        if c.get("dev") and not include_dev:
            continue
        if c["ecosystem"] == "pypi" and not c.get("version"):
            # unpinned requirement: record it, but it is not a concrete component
            c = dict(c, purl=lockfiles.purl("pypi", c["name"], None))
        key = (c["purl"], c["source"])
        if key in seen:
            continue
        seen.add(key)
        cdx.append(to_cdx_component(c))
    cdx.sort(key=lambda x: (x["purl"], x["properties"][0]["value"]))
    # identical purls from several sources: keep unique bom-refs
    counts = {}
    for x in cdx:
        n = counts.get(x["bom-ref"], 0)
        counts[x["bom-ref"]] = n + 1
        if n:
            x["bom-ref"] = "%s#%d" % (x["bom-ref"], n)
    name = name or os.path.basename(os.path.abspath(root)) or "project"
    serial = uuid.uuid5(NS, json.dumps([x["bom-ref"] for x in cdx]) + name + (version or ""))
    meta = {"tools": [TOOL], "component": {"type": "application", "bom-ref": "root",
                                             "name": name, "version": version or "0.0.0"}}
    sde = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch is None and sde and sde.isdigit():
        epoch = int(sde)
    if epoch is not None:
        meta["timestamp"] = dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    bom = {"bomFormat": "CycloneDX", "specVersion": "1.5", "serialNumber": "urn:uuid:%s" % serial,
           "version": 1, "metadata": meta, "components": cdx,
           "dependencies": [{"ref": "root", "dependsOn": [x["bom-ref"] for x in cdx]}]}
    return bom, errors


def index(bom):
    out = {}
    for c in bom.get("components", []):
        purl = c.get("purl", "")
        key = purl.split("@", 1)[0] if purl else "%s/%s" % (c.get("group", ""), c.get("name"))
        out.setdefault(key, set()).add(c.get("version") or "unpinned")
    return out


def diff(old, new):
    a, b = index(old), index(new)
    added = sorted("%s@%s" % (k, ",".join(sorted(b[k]))) for k in b.keys() - a.keys())
    removed = sorted("%s@%s" % (k, ",".join(sorted(a[k]))) for k in a.keys() - b.keys())
    changed = sorted((k, ",".join(sorted(a[k])), ",".join(sorted(b[k])))
                     for k in a.keys() & b.keys() if a[k] != b[k])
    return {"added": added, "removed": removed,
            "changed": [{"name": k, "from": f, "to": t} for k, f, t in changed]}


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ValueError("%s: %s" % (path, exc))
    if data.get("bomFormat") != "CycloneDX":
        raise ValueError("%s: not a CycloneDX document" % path)
    return data


def main(argv=None):
    ap = argparse.ArgumentParser(description="CycloneDX SBOM from lockfiles.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--root", default=".")
    g.add_argument("--out")
    g.add_argument("--name")
    g.add_argument("--version")
    g.add_argument("--include-dev", action="store_true")
    d = sub.add_parser("diff")
    d.add_argument("old")
    d.add_argument("new")
    d.add_argument("--json", action="store_true")
    d.add_argument("--fail-on-change", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "generate":
        if not os.path.isdir(a.root):
            print("error: --root is not a directory", file=sys.stderr)
            return 2
        bom, errors = build(a.root, a.name, a.version, a.include_dev)
        for e in errors:
            print("warning: " + e, file=sys.stderr)
        text = json.dumps(bom, indent=2, sort_keys=False) + "\n"
        if a.out:
            with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            print("wrote %s (%d components)" % (a.out, len(bom["components"])), file=sys.stderr)
        else:
            sys.stdout.write(text)
        return 0

    try:
        res = diff(_load(a.old), _load(a.new))
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        for x in res["added"]:
            print("ADDED    " + x)
        for x in res["removed"]:
            print("REMOVED  " + x)
        for x in res["changed"]:
            print("CHANGED  %s  %s -> %s" % (x["name"], x["from"], x["to"]))
        n = len(res["added"]) + len(res["removed"]) + len(res["changed"])
        print("%d change(s)" % n, file=sys.stderr)
    n = len(res["added"]) + len(res["removed"]) + len(res["changed"])
    return 1 if (n and a.fail_on_change) else 0


if __name__ == "__main__":
    sys.exit(main())
