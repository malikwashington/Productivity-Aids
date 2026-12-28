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

Checks (rule ids). GitHub `uses:` pins are not checked here: pipeline-lint (GHA001) owns them.
Docker and Terraform pins are checked by container-kit and tf-bootstrap; the ids below are kept.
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
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lockfiles  # noqa: E402
from _kitpath import resolve  # noqa: E402

DEFAULT_REGISTRIES = ["registry.npmjs.org"]


_OWNERS = {}


def _load(module, export):
    spec = importlib.util.spec_from_file_location(export, str(resolve(module, export, start=HERE)))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[export] = mod
    spec.loader.exec_module(mod)
    return mod


def owner(export):
    """The exported file of the module that owns a check, loaded once. Missing -> LookupError."""
    if export not in _OWNERS:
        module = {"container_lint": "container-kit", "tf_bootstrap": "tf-bootstrap"}[export]
        _OWNERS[export] = _load(module, export)
    return _OWNERS[export]


def finding(path, line, rule, msg):
    return {"path": path, "line": line or 1, "rule": rule, "msg": msg}


# --------------------------------------------------------------------------- Dockerfile
def is_dockerfile(name):
    low = name.lower()
    return (low.startswith("dockerfile") or low.startswith("containerfile")
            or low.endswith(".dockerfile") or low.endswith(".containerfile"))


def check_dockerfile(text, rel):
    """container-kit's `from-digest` finding, under this tool's rule id.

    A template placeholder digest (`from-placeholder`) is no pin either, so it maps too."""
    return [finding(rel, no, "docker-from-unpinned", msg)
            for no, rule, msg in owner("container_lint").lint_text(text, path=rel) if rule in ("from-digest", "from-placeholder")]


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
def check_terraform_text(text, rel):
    """-> (findings, has_required_providers). Versions are judged by tf-bootstrap's pin_ok."""
    tfb = owner("tf_bootstrap")
    clean = tfb.strip_comments(text)
    lines = clean.splitlines()
    out, has_rp = [], False
    for _, body in tfb.blocks(clean, "required_providers"):
        has_rp = True
        for name, p in tfb.parse_required_providers(body).items():
            line = next((i for i, l in enumerate(lines, 1) if re.match(r"^\s*%s\s*=" % re.escape(name), l)), 1)
            if p["version"] is None:
                out.append(finding(rel, line, "tf-provider-version", "%s: no version" % name))
            elif not tfb.pin_ok(p["version"]):
                out.append(finding(rel, line, "tf-provider-version",
                                   '%s: "%s" is a range; use an exact or ~> version' % (name, p["version"])))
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
            if is_dockerfile(name):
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
        for f in owner("tf_bootstrap").check_dir(Path(d), []):
            if f["code"] == "NO_LOCK_FILE":
                findings.append(finding(rel, 1, "tf-no-lockfile", f["message"]))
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
    try:
        findings = scan(a.root, strict=a.strict or bool(cfg.get("strict")),
                        registries=cfg.get("allowed_registries"),
                        ignore_paths=cfg.get("ignore_paths", []), ignore_rules=cfg.get("ignore_rules", []))
    except LookupError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(findings, indent=2))
    else:
        for f in findings:
            print("%s:%d %s %s" % (f["path"], f["line"], f["rule"], f["msg"]))
        print("%d finding(s)" % len(findings), file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
