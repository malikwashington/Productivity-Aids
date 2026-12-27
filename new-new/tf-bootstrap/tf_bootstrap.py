#!/usr/bin/env python3
"""tf_bootstrap.py - backend config, version-pinning check and an offline provider mirror for Terraform.

Answers "is this Terraform root safe to run on someone else's machine, and on CI?". Three jobs:

    render  one backend.hcl per tenant x env from one config. Every state key is unique, and prod and
            non-prod can never share a state bucket/container unless the config explicitly says so.
    check   a root module pins `required_version` and every provider exactly or with `~>`;
            .terraform.lock.hcl exists, covers every provider at a version that satisfies the pin,
            and holds hashes for EVERY platform in the config. A lock made on Windows holds only
            the Windows h1: hash, and breaks Linux CI the first time it installs from a mirror.
            With --mirror-dir the per-platform hashes are verified exactly against the packages.
    mirror  a CLI config with provider_installation { filesystem_mirror } (no direct downloads),
            plus mirror.sh / mirror.ps1 that run `terraform providers mirror` and
            `terraform providers lock -fs-mirror` for every platform.

Usage:
    python tf_bootstrap.py render --config tf-bootstrap.json [--out envs]
    python tf_bootstrap.py check  --dir <root-module> [--config tf-bootstrap.json] [--platform linux_amd64 ...]
                                  [--mirror-dir <providers-mirror>]
    python tf_bootstrap.py mirror --config tf-bootstrap.json [--out tools/terraform]

Inputs:
    tf-bootstrap.example.json   project, backend (s3 | azurerm | gcs), tenants, envs, prod_envs,
                                per-env backend settings, key template, lock_platforms, mirror path.

Outputs:
    render  <out>/<tenant>/<env>/backend.hcl
    check   one line per finding; JSON with --format json
    mirror  <out>/terraform.rc, <out>/mirror.sh, <out>/mirror.ps1

Exit codes: 0 ok, 1 check findings, 2 bad config or input.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_PLATFORMS = ["linux_amd64", "windows_amd64", "darwin_arm64"]
BACKEND_KEYS = {
    "s3": ["bucket", "region"],
    "azurerm": ["resource_group_name", "storage_account_name", "container_name"],
    "gcs": ["bucket"],
}
# The attribute that identifies "where state lives" - prod and non-prod must differ on it.
LOCATION_KEY = {"s3": "bucket", "azurerm": "storage_account_name", "gcs": "bucket"}


class InputError(Exception):
    pass


def load_config(path: str) -> Dict[str, Any]:
    try:
        cfg = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise InputError(f"{path}: {exc}")
    for k in ("project", "backend", "tenants", "envs"):
        if not cfg.get(k):
            raise InputError(f"config is missing {k!r}")
    if cfg["backend"] not in BACKEND_KEYS:
        raise InputError(f"backend must be one of {sorted(BACKEND_KEYS)}")
    return cfg


# ---------------------------------------------------------------- render
def hcl_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(str(v))


def backend_settings(cfg: Dict[str, Any], tenant: str, env: str) -> Dict[str, Any]:
    prod_envs = cfg.get("prod_envs", ["prod"])
    by_env = cfg.get("state", {})
    tier = "prod" if env in prod_envs else "nonprod"
    merged: Dict[str, Any] = {}
    for layer in ("default", tier, env, f"{tenant}/{env}"):
        merged.update(by_env.get(layer, {}))
    fmt = {"project": cfg["project"], "tenant": tenant, "env": env, "tier": tier}
    merged = {k: (v.format(**fmt) if isinstance(v, str) else v) for k, v in merged.items()}
    backend = cfg["backend"]
    key_tpl = cfg.get("key_template", "{project}/{tenant}/{env}/terraform.tfstate")
    if backend == "gcs":
        merged.setdefault("prefix", key_tpl.format(**fmt).rsplit("/", 1)[0])
    else:
        merged.setdefault("key", key_tpl.format(**fmt))
    if backend == "s3":
        merged.setdefault("encrypt", True)
        merged.setdefault("use_lockfile", True)
    if backend == "azurerm":
        merged.setdefault("use_azuread_auth", True)
    missing = [k for k in BACKEND_KEYS[backend] if not merged.get(k)]
    if missing:
        raise InputError(f"{tenant}/{env}: backend {backend} is missing {missing}")
    bad = [k for k, v in merged.items() if isinstance(v, str) and re.search(r"<[^>]+>", v) and not cfg.get("allow_placeholders")]
    if bad:
        raise InputError(f"{tenant}/{env}: placeholder values left in {bad}")
    return merged


def render(cfg: Dict[str, Any]) -> Dict[str, str]:
    """Return {relative_path: backend.hcl text}; validates isolation before returning anything."""
    out, keys, locations = {}, {}, {"prod": set(), "nonprod": set()}
    prod_envs = cfg.get("prod_envs", ["prod"])
    for tenant in cfg["tenants"]:
        for env in cfg["envs"]:
            s = backend_settings(cfg, tenant, env)
            ident = (s.get(LOCATION_KEY[cfg["backend"]]), s.get("container_name"), s.get("key") or s.get("prefix"))
            if ident in keys:
                raise InputError(f"{tenant}/{env} and {keys[ident]} would share one state: {ident}")
            keys[ident] = f"{tenant}/{env}"
            locations["prod" if env in prod_envs else "nonprod"].add(s.get(LOCATION_KEY[cfg["backend"]]))
            body = "\n".join(f"{k:<20} = {hcl_value(v)}" for k, v in s.items())
            out[f"{tenant}/{env}/backend.hcl"] = (
                f"# backend for {cfg['project']} tenant={tenant} env={env} - generated by tf_bootstrap.py render\n"
                f"# terraform init -backend-config=backend.hcl\n{body}\n")
    shared = locations["prod"] & locations["nonprod"]
    if shared and not cfg.get("allow_shared_state_location"):
        raise InputError(f"prod and non-prod state share {sorted(shared)}; give prod its own "
                         f"{LOCATION_KEY[cfg['backend']]} (or set allow_shared_state_location, and say why)")
    return out


# ---------------------------------------------------------------- HCL-lite
def strip_comments(text: str) -> str:
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
        elif c == "#" or text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def blocks(text: str, header: str) -> List[Tuple[str, str]]:
    """Return [(label, body)] for every `header [labels] { ... }` at any depth."""
    found = []
    for m in re.finditer(r"(?m)^\s*" + header + r'((?:\s+"[^"]*")*)\s*\{', text):
        depth, i = 1, m.end()
        in_str = False
        while i < len(text) and depth:
            c = text[i]
            if in_str:
                if c == "\\":
                    i += 1
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            i += 1
        found.append((m.group(1).strip().strip('"'), text[m.end():i - 1]))
    return found


def attr(body: str, name: str) -> Optional[str]:
    m = re.search(r"(?m)^\s*" + re.escape(name) + r'\s*=\s*"([^"]*)"', body)
    return m.group(1) if m else None


def parse_required_providers(body: str) -> Dict[str, Dict[str, Optional[str]]]:
    provs: Dict[str, Dict[str, Optional[str]]] = {}
    for m in re.finditer(r"(?m)^\s*([A-Za-z][\w-]*)\s*=\s*\{([^{}]*)\}", body):
        inner = m.group(2)
        src = re.search(r'source\s*=\s*"([^"]*)"', inner)
        ver = re.search(r'version\s*=\s*"([^"]*)"', inner)
        provs[m.group(1)] = {"source": src.group(1) if src else None, "version": ver.group(1) if ver else None}
    legacy = re.sub(r"\{[^{}]*\}", "{}", body)            # drop the object entries' insides
    for m in re.finditer(r'(?m)^\s*([A-Za-z][\w-]*)\s*=\s*"([^"]*)"', legacy):
        provs.setdefault(m.group(1), {"source": None, "version": m.group(2)})
    return provs


def full_source(name: str, source: Optional[str]) -> str:
    src = source or f"hashicorp/{name}"
    return src.lower() if src.count("/") == 2 else f"registry.terraform.io/{src}".lower()


PIN = re.compile(r"^\s*(=\s*)?(\d+\.\d+\.\d+)\s*$|^\s*~>\s*(\d+(?:\.\d+){1,2})\s*$")


def pin_ok(constraint: Optional[str]) -> bool:
    return bool(constraint and PIN.match(constraint))


def _v(s: str) -> Tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", s.split("-")[0]))


def satisfies(version: str, constraint: str) -> bool:
    m = PIN.match(constraint or "")
    if not m:
        return False
    v = _v(version)
    if m.group(2):
        return v == _v(m.group(2))
    base = _v(m.group(3))
    upper = base[:-1]
    return v >= base and v[:len(upper)] == upper


# ---------------------------------------------------------------- lock hashes
def h1_of_zip(path: Path) -> str:
    """Terraform's h1: hash (Go dirhash Hash1) of a provider package zip."""
    lines = []
    with zipfile.ZipFile(path) as z:
        for name in sorted(n for n in z.namelist() if not n.endswith("/")):
            lines.append(f"{hashlib.sha256(z.read(name)).hexdigest()}  {name}\n")
    return "h1:" + base64.b64encode(hashlib.sha256("".join(lines).encode()).digest()).decode()


def zh_of_zip(path: Path) -> str:
    return "zh:" + hashlib.sha256(Path(path).read_bytes()).hexdigest()


def parse_lock(text: str) -> Dict[str, Dict[str, Any]]:
    out = {}
    for label, body in blocks(strip_comments(text), "provider"):
        hm = re.search(r"hashes\s*=\s*\[(.*?)\]", body, re.S)
        out[label.lower()] = {"version": attr(body, "version"), "constraints": attr(body, "constraints"),
                              "hashes": re.findall(r'"([^"]+)"', hm.group(1)) if hm else []}
    return out


def check_dir(root: Path, platforms: List[str], mirror_dir: Optional[Path] = None) -> List[Dict[str, str]]:
    findings: List[Dict[str, str]] = []

    def add(code, msg):
        findings.append({"code": code, "message": msg})

    tf_files = sorted(root.glob("*.tf"))
    if not tf_files:
        raise InputError(f"{root}: no .tf files")
    text = "\n".join(strip_comments(p.read_text(encoding="utf-8-sig")) for p in tf_files)
    tblocks = blocks(text, "terraform")
    req_version = next((attr(b, "required_version") for _, b in tblocks if attr(b, "required_version")), None)
    if not req_version:
        add("NO_REQUIRED_VERSION", "terraform { required_version } is not set")
    elif not pin_ok(req_version):
        add("LOOSE_REQUIRED_VERSION", f"required_version {req_version!r} is not exact or ~>")
    providers: Dict[str, Dict[str, Optional[str]]] = {}
    for _, b in tblocks:
        for _, rp in blocks(b, "required_providers"):
            providers.update(parse_required_providers(rp))
    declared = {full_source(n, p["source"]): (n, p) for n, p in providers.items()}
    for n, p in sorted(providers.items()):
        if not p["version"]:
            add("UNPINNED_PROVIDER", f"provider {n} has no version constraint")
        elif not pin_ok(p["version"]):
            add("LOOSE_PROVIDER", f"provider {n} version {p['version']!r} is not exact or ~>")
    lock_path = root / ".terraform.lock.hcl"
    if not lock_path.is_file():
        add("NO_LOCK_FILE", ".terraform.lock.hcl is missing; run terraform init and commit it")
        return findings
    lock = parse_lock(lock_path.read_text(encoding="utf-8-sig"))
    fix = "terraform providers lock " + " ".join(f"-platform={p}" for p in platforms)
    for src, (name, p) in sorted(declared.items()):
        entry = lock.get(src)
        if not entry:
            add("NOT_LOCKED", f"provider {name} ({src}) is not in the lock file")
            continue
        if p["version"] and pin_ok(p["version"]) and entry["version"] and not satisfies(entry["version"], p["version"]):
            add("LOCK_OUT_OF_RANGE", f"{name} locked at {entry['version']} does not satisfy {p['version']!r}")
        h1 = [h for h in entry["hashes"] if h.startswith("h1:")]
        if mirror_dir:
            for plat in platforms:
                pkgs = list(mirror_dir.glob(f"{src}/terraform-provider-{src.split('/')[-1]}_{entry['version']}_{plat}.zip"))
                if not pkgs:
                    add("MIRROR_MISSING", f"{name} {entry['version']} {plat} is not in the mirror")
                elif h1_of_zip(pkgs[0]) not in entry["hashes"] and zh_of_zip(pkgs[0]) not in entry["hashes"]:
                    add("PLATFORM_HASH_MISSING", f"{name} {plat}: mirror package hash is not in the lock; {fix}")
        elif len(h1) < len(platforms):
            add("PLATFORM_HASH_MISSING", f"{name}: {len(h1)} h1: hash(es) for {len(platforms)} platform(s) "
                                         f"{platforms}; {fix}")
    for src in sorted(set(lock) - set(declared)):
        add("UNDECLARED_PROVIDER", f"{src} is locked but not in required_providers, so nothing pins it")
    return findings


# ---------------------------------------------------------------- mirror
def mirror_files(cfg: Dict[str, Any]) -> Dict[str, str]:
    m = cfg.get("mirror") or {}
    path = m.get("path")
    if not path:
        raise InputError("config has no mirror.path")
    platforms = cfg.get("lock_platforms") or DEFAULT_PLATFORMS
    hosts = m.get("include", ["registry.terraform.io/*/*"])
    inc = ", ".join(json.dumps(h) for h in hosts)
    direct = (f"\n  direct {{\n    exclude = [{inc}]\n  }}\n" if m.get("allow_direct") else "\n")
    rc = ("# Terraform CLI config: install providers ONLY from the local mirror.\n"
          "# Point TF_CLI_CONFIG_FILE at this file (CI and workstations).\n"
          "provider_installation {\n"
          f"  filesystem_mirror {{\n    path    = {json.dumps(path)}\n    include = [{inc}]\n  }}"
          f"{direct}}}\n")
    plat_sh = " ".join(f"-platform={p}" for p in platforms)
    sh = ("#!/usr/bin/env bash\n"
          "# Populate the provider mirror from a connected machine, then refresh the lock from the mirror.\n"
          "# Usage: mirror.sh <root-module-dir> [mirror-path]\n"
          "set -euo pipefail\n"
          f'root="${{1:?root module dir}}"\nmirror="${{2:-{path}}}"\n'
          f'terraform -chdir="$root" providers mirror {plat_sh} "$mirror"\n'
          f'terraform -chdir="$root" providers lock -fs-mirror="$mirror" {plat_sh}\n'
          f'python "$(dirname "$0")/tf_bootstrap.py" check --dir "$root" --mirror-dir "$mirror" '
          + " ".join(f"--platform {p}" for p in platforms) + "\n")
    plat_ps = ", ".join(f"'-platform={p}'" for p in platforms)
    ps = ("# Populate the provider mirror, then refresh the lock from it.\n"
          "# Usage: .\\mirror.ps1 -Root <root-module-dir> [-Mirror <path>]\n"
          f"param([Parameter(Mandatory=$true)][string]$Root, [string]$Mirror = '{path}')\n"
          "$ErrorActionPreference = 'Stop'\n"
          f"$platforms = @({plat_ps})\n"
          "& terraform \"-chdir=$Root\" providers mirror @platforms $Mirror\n"
          "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
          "& terraform \"-chdir=$Root\" providers lock \"-fs-mirror=$Mirror\" @platforms\n"
          "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n")
    return {"terraform.rc": rc, "mirror.sh": sh, "mirror.ps1": ps}


def write_all(files: Dict[str, str], out: Path) -> None:
    for rel, text in files.items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as fh:  # write_text(newline=) is 3.10+
            fh.write(text)
        print(f"wrote {p}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Terraform bootstrap helpers.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render")
    r.add_argument("--config", required=True)
    r.add_argument("--out", default="envs")
    c = sub.add_parser("check")
    c.add_argument("--dir", required=True)
    c.add_argument("--config")
    c.add_argument("--platform", action="append")
    c.add_argument("--mirror-dir")
    c.add_argument("--format", choices=["text", "json"], default="text")
    m = sub.add_parser("mirror")
    m.add_argument("--config", required=True)
    m.add_argument("--out", default="tools/terraform")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "render":
            write_all(render(load_config(a.config)), Path(a.out))
            return 0
        if a.cmd == "mirror":
            write_all(mirror_files(load_config(a.config)), Path(a.out))
            return 0
        platforms = a.platform or (load_config(a.config).get("lock_platforms") if a.config else None) or DEFAULT_PLATFORMS
        findings = check_dir(Path(a.dir), platforms, Path(a.mirror_dir) if a.mirror_dir else None)
    except (InputError, OSError, zipfile.BadZipFile) as exc:
        print(f"tf_bootstrap: {exc}", file=sys.stderr)
        return 2
    if a.format == "json":
        print(json.dumps({"dir": a.dir, "platforms": platforms, "findings": findings}, indent=2))
    else:
        for f in findings:
            print(f"{f['code']:<22} {f['message']}")
        print(f"{len(findings)} finding(s) in {a.dir} (platforms: {', '.join(platforms)})")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
