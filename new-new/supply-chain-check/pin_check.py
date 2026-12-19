#!/usr/bin/env python3
"""pin_check.py - flag every dependency reference that is not pinned to an immutable identity.

Answers "if I rebuild this tomorrow, do I get exactly the same third-party code?". A tag, a range or
a missing lockfile means the answer is "whatever upstream publishes next", which is how a supply
chain incident reaches you without a single line of your own code changing.

Usage:
    python pin_check.py --root <repo> [--config supply-chain-check.json] [--strict] [--json]

Inputs:
    --root       folder to scan (default: .). node_modules, .git, .terraform, venvs are skipped.
    --config     JSON; uses the "pin_check" section: allowed_registries, ignore_paths (regex on the
                 relative path), ignore_rules, strict.
    --strict     requirements lines must also carry --hash=sha256:...
    --json       machine-readable findings instead of text lines

Checks (rule ids):
    gha-unpinned            GitHub `uses:` not pinned to a 40-hex commit SHA
    docker-from-unpinned    Dockerfile/Containerfile FROM without @sha256:<64 hex>
    req-unpinned            requirements line without ==
    req-no-hash             (strict) requirements line without --hash=sha256:
    npm-no-lockfile         package.json with no lockfile beside it
    npm-no-integrity        package-lock entry without `integrity`
    npm-registry            package-lock `resolved` URL outside the allowed registries
    tf-provider-version     required_providers entry with no version, or not exact / ~>
    tf-no-lockfile          Terraform root with required_providers but no .terraform.lock.hcl
    helm-dep-version        Chart.yaml dependency without a version
    dotnet-no-lockfile      .csproj with no packages.lock.json beside it

Outputs:
    one line per finding:  path:line rule message

Exit codes: 0 clean, 1 findings, 2 bad input or config.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lockfiles  # noqa: E402

SHA40 = re.compile(r"^[0-9a-f]{40}$")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}\b")
USES = re.compile(r"""^\s*-?\s*uses:\s*["']?([^"'\s#]+)""")
DEFAULT_REGISTRIES = ["registry.npmjs.org"]


def finding(path, line, rule, msg):
    return {"path": path, "line": line or 1, "rule": rule, "msg": msg}


# --------------------------------------------------------------------------- GitHub Actions
def check_github(text, rel):
    out = []
    for no, line in enumerate(text.splitlines(), 1):
        m = USES.match(line)
        if not m:
            continue
        ref = m.group(1)
        if ref.startswith("./") or ref.startswith("docker://"):
            if ref.startswith("docker://") and not DIGEST.search(ref):
                out.append(finding(rel, no, "gha-unpinned", "%s: docker action without @sha256" % ref))
            continue
        _, _, version = ref.partition("@")
        if not SHA40.match(version):
            out.append(finding(rel, no, "gha-unpinned",
                               "%s: pin to a full 40-hex commit SHA (add '# vX' comment)" % ref))
    return out


def is_workflow(rel):
    low = rel.lower()
    return ((low.startswith(".github/workflows/") or "/.github/workflows/" in low)
            and low.endswith((".yml", ".yaml"))) or os.path.basename(low) in ("action.yml", "action.yaml")


# --------------------------------------------------------------------------- Dockerfile
def is_dockerfile(name):
    low = name.lower()
    return (low.startswith("dockerfile") or low.startswith("containerfile")
            or low.endswith(".dockerfile") or low.endswith(".containerfile"))


def docker_instructions(text):
    """Yield (line_no, instruction_upper, args) with \\ continuations joined."""
    buf, start = "", 0
    for no, raw in enumerate(text.splitlines(), 1):
        s = raw.strip()
        if not buf and (not s or s.startswith("#")):
            continue
        if not buf:
            start = no
        if s.endswith("\\"):
            buf += s[:-1] + " "
            continue
        buf += s
        parts = buf.split(None, 1)
        yield start, parts[0].upper(), parts[1] if len(parts) > 1 else ""
        buf = ""
    if buf:
        parts = buf.split(None, 1)
        yield start, parts[0].upper(), parts[1] if len(parts) > 1 else ""


def check_dockerfile(text, rel):
    out, stages = [], set()
    for no, ins, args in docker_instructions(text):
        if ins != "FROM":
            continue
        toks = [t for t in args.split() if not t.startswith("--")]
        if not toks:
            continue
        image = toks[0]
        if len(toks) >= 3 and toks[1].lower() == "as":
            stages.add(toks[2].lower())
        if image.lower() == "scratch" or image.lower() in stages:
            continue
        if not DIGEST.search(image):
            out.append(finding(rel, no, "docker-from-unpinned", "%s: pin with @sha256:<digest>" % image))
    return out


# --------------------------------------------------------------------------- requirements
def check_requirements(text, rel, strict):
    out = []
    for no, logical in lockfiles.requirement_lines(text):
        r = lockfiles.parse_requirement(logical)
        if r["kind"] == "url":
            if strict and not r["hashes"]:
                out.append(finding(rel, no, "req-no-hash", "direct URL requirement without --hash"))
            continue
        if r["kind"] == "editable":
            out.append(finding(rel, no, "req-unpinned", "editable install is not a pinned artifact"))
            continue
        if r["kind"] != "req":
            continue
        if not r["pinned_version"]:
            out.append(finding(rel, no, "req-unpinned",
                               "%s %s: pin with ==" % (r["name"], r["spec"] or "(no version)")))
        elif strict and not any(a.lower() == "sha256" for a, _ in r["hashes"]):
            out.append(finding(rel, no, "req-no-hash", "%s: add --hash=sha256:..." % r["name"]))
    return out


# --------------------------------------------------------------------------- npm
def check_package_json(path, rel):
    d = os.path.dirname(path)
    if any(os.path.exists(os.path.join(d, n)) for n in lockfiles.package_json_lock_names()):
        return []
    try:
        data = json.loads(lockfiles.read_text(path))
    except ValueError:
        return [finding(rel, 1, "npm-no-lockfile", "package.json is not valid JSON")]
    if not (data.get("dependencies") or data.get("devDependencies") or data.get("optionalDependencies")):
        return []
    return [finding(rel, 1, "npm-no-lockfile", "no package-lock.json beside package.json; use `npm ci`")]


def check_package_lock(text, rel, registries):
    out = []
    try:
        comps = lockfiles.parse_package_lock(text, rel)
    except ValueError:
        return [finding(rel, 1, "npm-no-integrity", "lockfile is not valid JSON")]
    lines = text.splitlines()

    def line_of(key):
        needle = '"%s"' % key
        for i, l in enumerate(lines, 1):
            if needle in l:
                return i
        return 1

    for c in comps:
        key = c.get("path") or c["name"]
        if c.get("resolved", None) is None and c.get("integrity") is None:
            # bundled / workspace entries carry neither; they are not fetched
            continue
        if not c.get("integrity"):
            out.append(finding(rel, line_of(key), "npm-no-integrity", "%s: no integrity hash" % key))
        res = c.get("resolved")
        if res and res.startswith(("http://", "https://")):
            host = urlparse(res).hostname or ""
            if host not in registries:
                out.append(finding(rel, line_of(key), "npm-registry",
                                   "%s: resolved from %s (allowed: %s)" % (key, host, ", ".join(registries))))
            elif res.startswith("http://"):
                out.append(finding(rel, line_of(key), "npm-registry", "%s: resolved over plain http" % key))
        elif res and not res.startswith("file:"):
            out.append(finding(rel, line_of(key), "npm-registry",
                               "%s: non-registry source (git / tarball URL)" % key))
    return out


# --------------------------------------------------------------------------- Terraform
TF_EXACT = re.compile(r'^\s*(=\s*)?\d+\.\d+\.\d+([-+][\w.]+)?\s*$')
TF_PESS = re.compile(r'^\s*~>\s*\d+\.\d+(\.\d+)?\s*$')


def check_terraform_text(text, rel):
    """-> (findings, has_required_providers). Brace-counting scan of required_providers blocks."""
    out, has_rp = [], False
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if re.match(r"^\s*required_providers\s*\{", lines[i]):
            has_rp = True
            depth = lines[i].count("{") - lines[i].count("}")
            i += 1
            entry, entry_line, version = None, 0, None
            while i < len(lines) and depth > 0:
                l = re.sub(r"(#|//).*$", "", lines[i])
                m = re.match(r"^\s*([A-Za-z0-9_-]+)\s*=\s*\{", l)
                if m and depth == 1:
                    entry, entry_line, version = m.group(1), i + 1, None
                vm = re.search(r'\bversion\s*=\s*"([^"]*)"', l)
                if vm and entry:
                    version = vm.group(1)
                depth += l.count("{") - l.count("}")
                if entry and depth == 1:
                    if version is None:
                        out.append(finding(rel, entry_line, "tf-provider-version", "%s: no version" % entry))
                    elif not (TF_EXACT.match(version) or TF_PESS.match(version)):
                        out.append(finding(rel, entry_line, "tf-provider-version",
                                           '%s: "%s" is a range; use an exact or ~> version' % (entry, version)))
                    entry = None
                i += 1
            continue
        i += 1
    return out, has_rp


# --------------------------------------------------------------------------- Helm
def check_chart(text, rel):
    out, in_deps, cur = [], False, None
    for no, line in enumerate(text.splitlines(), 1):
        if re.match(r"^dependencies:\s*$", line):
            in_deps = True
            continue
        if in_deps and line and not line[0].isspace() and not line.startswith("-"):
            in_deps = False
        if not in_deps:
            continue
        m = re.match(r"^\s*-\s*name:\s*(\S+)", line)
        if m:
            if cur and not cur[2]:
                out.append(finding(rel, cur[0], "helm-dep-version", "%s: dependency without version" % cur[1]))
            cur = [no, m.group(1).strip("\"'"), False]
            continue
        vm = re.match(r"^\s*version:\s*(\S+)", line)
        if vm and cur:
            v = vm.group(1).strip("\"'")
            cur[2] = bool(v) and not re.search(r"[\^~*xX><]", v)
            if v and not cur[2]:
                out.append(finding(rel, no, "helm-dep-version", "%s: version %s is a range" % (cur[1], v)))
                cur[2] = True  # already reported
    if cur and not cur[2]:
        out.append(finding(rel, cur[0], "helm-dep-version", "%s: dependency without version" % cur[1]))
    return out


# --------------------------------------------------------------------------- driver
def scan(root, strict=False, registries=None, ignore_paths=(), ignore_rules=()):
    registries = registries or DEFAULT_REGISTRIES
    ign = [re.compile(p) for p in ignore_paths]
    findings, tf_dirs = [], {}
    for path, rel in lockfiles.walk_files(root):
        if any(p.search(rel) for p in ign):
            continue
        name = os.path.basename(path)
        low = name.lower()
        try:
            if is_workflow(rel):
                findings += check_github(lockfiles.read_text(path), rel)
            elif is_dockerfile(name):
                findings += check_dockerfile(lockfiles.read_text(path), rel)
            elif lockfiles.classify(name) == "requirements":
                findings += check_requirements(lockfiles.read_text(path), rel, strict)
            elif low == "package.json":
                findings += check_package_json(path, rel)
            elif low in ("package-lock.json", "npm-shrinkwrap.json"):
                findings += check_package_lock(lockfiles.read_text(path), rel, registries)
            elif low.endswith(".tf"):
                f, has = check_terraform_text(lockfiles.read_text(path), rel)
                findings += f
                if has:
                    tf_dirs.setdefault(os.path.dirname(path), rel)
            elif low == "chart.yaml":
                findings += check_chart(lockfiles.read_text(path), rel)
            elif low.endswith(".csproj"):
                if not os.path.exists(os.path.join(os.path.dirname(path), "packages.lock.json")):
                    findings.append(finding(rel, 1, "dotnet-no-lockfile",
                                            "no packages.lock.json; set RestorePackagesWithLockFile=true "
                                            "and restore with --locked-mode"))
        except OSError as exc:
            findings.append(finding(rel, 1, "unreadable", str(exc)))
    for d, rel in sorted(tf_dirs.items()):
        if not os.path.exists(os.path.join(d, ".terraform.lock.hcl")):
            findings.append(finding(rel, 1, "tf-no-lockfile",
                                    "required_providers but no .terraform.lock.hcl; run `terraform providers lock`"))
    findings = [f for f in findings if f["rule"] not in ignore_rules]
    findings.sort(key=lambda f: (f["path"], f["line"], f["rule"]))
    return findings


def load_config(path):
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError) as exc:
        raise SystemExit("config error: %s" % exc)
    sect = cfg.get("pin_check", {})
    if not isinstance(sect, dict):
        raise SystemExit("config error: pin_check must be an object")
    return sect


def main(argv=None):
    ap = argparse.ArgumentParser(description="Flag unpinned dependencies.")
    ap.add_argument("--root", default=".")
    ap.add_argument("--config")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not os.path.isdir(a.root):
        print("error: --root %s is not a directory" % a.root, file=sys.stderr)
        return 2
    try:
        cfg = load_config(a.config)
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return 2
    findings = scan(a.root, strict=a.strict or bool(cfg.get("strict")),
                    registries=cfg.get("allowed_registries"),
                    ignore_paths=cfg.get("ignore_paths", []), ignore_rules=cfg.get("ignore_rules", []))
    if a.json:
        print(json.dumps(findings, indent=2))
    else:
        for f in findings:
            print("%s:%d %s %s" % (f["path"], f["line"], f["rule"], f["msg"]))
        print("%d finding(s)" % len(findings), file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
