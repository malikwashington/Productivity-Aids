"""lockfiles.py - stdlib-only parsers for dependency manifests and lockfiles.

Shared by pin_check.py, sbom.py, license_check.py and mirror_manifest.py. Every parser takes file
TEXT (not a path) so it is trivially testable, and returns a list of component dicts:

    {"ecosystem": "pypi|npm|nuget|maven|terraform", "name": str, "version": str | None,
     "purl": str, "source": "<relative file>", "line": int | None,
     "hashes": [{"alg": "SHA-256", "content": hex}], "integrity": str | None,
     "resolved": str | None, "license": str | None}

Supported: requirements*.txt, poetry.lock, package-lock.json / npm-shrinkwrap.json (v1/v2/v3),
*.csproj (PackageReference), pom.xml (<dependencies>, ${property} resolution), .terraform.lock.hcl.
Nothing here touches the network or executes a package manager.
"""
from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote

SKIP_DIRS = {".git", "node_modules", ".terraform", "__pycache__", ".venv", "venv", "bin", "obj",
             "target", "dist", ".tox", ".mypy_cache"}

REQ_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?\s*(.*)$")
REQ_HASH = re.compile(r"--hash[=\s]+(sha256|sha384|sha512):([0-9a-fA-F]+)")


def component(ecosystem, name, version, source, line=None, **extra):
    c = {"ecosystem": ecosystem, "name": name, "version": version,
         "purl": purl(ecosystem, name, version), "source": source, "line": line,
         "hashes": [], "integrity": None, "resolved": None, "license": None}
    c.update(extra)
    return c


def purl(ecosystem, name, version):
    """Package URL (https://github.com/package-url/purl-spec), best effort."""
    ver = "@" + quote(version, safe=".+-_~") if version else ""
    if ecosystem == "pypi":
        return "pkg:pypi/%s%s" % (re.sub(r"[-_.]+", "-", name).lower(), ver)
    if ecosystem == "npm":
        if name.startswith("@") and "/" in name:
            ns, n = name.split("/", 1)
            return "pkg:npm/%s/%s%s" % (quote(ns), n, ver)
        return "pkg:npm/%s%s" % (name, ver)
    if ecosystem == "nuget":
        return "pkg:nuget/%s%s" % (name, ver)
    if ecosystem == "maven":
        group, _, artifact = name.partition(":")
        return "pkg:maven/%s/%s%s" % (group, artifact, ver)
    if ecosystem == "terraform":
        return "pkg:terraform/%s%s" % (name, ver)
    return "pkg:generic/%s%s" % (name, ver)


# --------------------------------------------------------------------------- requirements.txt
def requirement_lines(text):
    """Yield (first_line_number, logical_line) with comments stripped and \\-continuations joined."""
    buf, start = "", None
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw
        if not buf:
            start = no
        # a comment starts at '#' preceded by whitespace or at line start
        line = re.sub(r"(^|\s)#.*$", "", line)
        if line.rstrip().endswith("\\"):
            buf += line.rstrip()[:-1] + " "
            continue
        buf += line
        if buf.strip():
            yield start, buf.strip()
        buf = ""
    if buf.strip():
        yield start, buf.strip()


def parse_requirement(logical):
    """-> dict(name, spec, pinned_version, hashes, kind) for one logical requirement line."""
    if logical.startswith(("-r", "-c", "--requirement", "--constraint")):
        return {"kind": "include", "target": logical.split(None, 1)[-1] if " " in logical else ""}
    if logical.startswith("-e") or logical.startswith("--editable"):
        return {"kind": "editable", "raw": logical}
    if logical.startswith("-"):
        return {"kind": "option", "raw": logical}
    if re.match(r"^(git\+|https?://|file:|\.{0,2}/)", logical) or " @ " in logical:
        return {"kind": "url", "raw": logical, "hashes": REQ_HASH.findall(logical)}
    hashes = REQ_HASH.findall(logical)
    body = REQ_HASH.sub("", logical).split(";")[0].strip()
    m = REQ_NAME.match(body)
    if not m:
        return {"kind": "unknown", "raw": logical}
    name, spec = m.group(1), m.group(3).strip()
    pinned = None
    pm = re.match(r"^===?\s*([^\s,;]+)$", spec)
    if pm and "*" not in pm.group(1):
        pinned = pm.group(1)
    return {"kind": "req", "name": name, "spec": spec, "pinned_version": pinned, "hashes": hashes}


def parse_requirements(text, source="requirements.txt"):
    out = []
    for no, logical in requirement_lines(text):
        r = parse_requirement(logical)
        if r["kind"] != "req":
            continue
        c = component("pypi", r["name"], r["pinned_version"], source, no)
        c["hashes"] = [{"alg": _alg(a), "content": h.lower()} for a, h in r["hashes"]]
        c["spec"] = r["spec"]
        out.append(c)
    return out


def _alg(a):
    return {"sha256": "SHA-256", "sha384": "SHA-384", "sha512": "SHA-512"}.get(a.lower(), a.upper())


# --------------------------------------------------------------------------- poetry.lock
def parse_poetry_lock(text, source="poetry.lock"):
    """Minimal TOML reader for poetry.lock: [[package]] tables with name/version, plus file hashes."""
    out, cur, in_files, in_sub = [], None, False, False
    for no, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if s == "[[package]]":
            cur = component("pypi", "", None, source, no)
            out.append(cur)
            in_files = in_sub = False
            continue
        if s.startswith("[") and not in_files:
            # [package.dependencies] etc. belong to the current package; anything else ends it
            if s.startswith("[package."):
                in_sub = True
            else:
                cur = None
            continue
        if cur is None:
            continue
        m = re.match(r'^(name|version)\s*=\s*"([^"]*)"', s)
        if m and not in_sub:
            cur[m.group(1)] = m.group(2)
            continue
        if s.startswith("files = ["):
            in_files = True
        if in_files or s.startswith("{file"):
            for h in re.findall(r'hash\s*=\s*"sha256:([0-9a-f]{64})"', s):
                cur["hashes"].append({"alg": "SHA-256", "content": h})
            if s.endswith("]"):
                in_files = False
    out = [c for c in out if c["name"]]
    for c in out:
        c["purl"] = purl("pypi", c["name"], c["version"])
    return out


# --------------------------------------------------------------------------- package-lock.json
def parse_package_lock(text, source="package-lock.json"):
    data = json.loads(text)
    out = []
    packages = data.get("packages")
    if isinstance(packages, dict):  # lockfileVersion 2 / 3
        for key in sorted(packages):
            if not key:  # "" is the root project itself
                continue
            meta = packages[key] or {}
            if meta.get("link"):
                continue
            name = meta.get("name") or key.rsplit("node_modules/", 1)[-1]
            c = component("npm", name, meta.get("version"), source, None,
                          integrity=meta.get("integrity"), resolved=meta.get("resolved"),
                          license=_npm_license(meta.get("license")), path=key,
                          dev=bool(meta.get("dev")))
            out.append(c)
        return out
    deps = data.get("dependencies") or {}  # lockfileVersion 1

    def walk(tree, prefix):
        for name in sorted(tree):
            meta = tree[name] or {}
            out.append(component("npm", name, meta.get("version"), source, None,
                                 integrity=meta.get("integrity"), resolved=meta.get("resolved"),
                                 license=None, path=prefix + "node_modules/" + name,
                                 dev=bool(meta.get("dev"))))
            walk(meta.get("dependencies") or {}, prefix + "node_modules/" + name + "/")
    walk(deps, "")
    return out


def _npm_license(v):
    if isinstance(v, dict):
        return v.get("type")
    if isinstance(v, list):
        return " OR ".join(_npm_license(x) or "" for x in v)
    return v


def package_json_lock_names():
    return ("package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml")


# --------------------------------------------------------------------------- .csproj
def _strip_ns(tag):
    return tag.rsplit("}", 1)[-1]


def parse_csproj(text, source="project.csproj"):
    root = ET.fromstring(text)
    out = []
    for el in root.iter():
        if _strip_ns(el.tag) != "PackageReference":
            continue
        name = el.get("Include") or el.get("Update")
        version = el.get("Version")
        if version is None:
            for ch in el:
                if _strip_ns(ch.tag) == "Version":
                    version = (ch.text or "").strip()
        if name:
            out.append(component("nuget", name, version, source))
    return out


# --------------------------------------------------------------------------- pom.xml
def parse_pom(text, source="pom.xml"):
    root = ET.fromstring(text)
    props = {}

    def child(el, name):
        for ch in el:
            if _strip_ns(ch.tag) == name:
                return ch
        return None

    def text_of(el, name):
        ch = child(el, name)
        return (ch.text or "").strip() if ch is not None and ch.text else None

    for top in root:
        if _strip_ns(top.tag) == "properties":
            for p in top:
                props[_strip_ns(p.tag)] = (p.text or "").strip()
    props.setdefault("project.version", text_of(root, "version") or "")

    def resolve(v):
        if not v:
            return v
        return re.sub(r"\$\{([^}]+)\}", lambda m: props.get(m.group(1), m.group(0)), v)

    out = []
    containers = [root]
    dm = child(root, "dependencyManagement")
    if dm is not None:
        containers.append(dm)
    for cont in containers:
        deps = child(cont, "dependencies")
        if deps is None:
            continue
        for d in deps:
            if _strip_ns(d.tag) != "dependency":
                continue
            g, a = text_of(d, "groupId"), text_of(d, "artifactId")
            if not g or not a:
                continue
            c = component("maven", "%s:%s" % (g, a), resolve(text_of(d, "version")), source,
                          scope=text_of(d, "scope") or "compile")
            out.append(c)
    return out


# --------------------------------------------------------------------------- .terraform.lock.hcl
TF_PROVIDER = re.compile(r'^\s*provider\s+"([^"]+)"\s*\{')


def parse_terraform_lock(text, source=".terraform.lock.hcl"):
    out, cur, in_hashes = [], None, False
    for no, line in enumerate(text.splitlines(), 1):
        m = TF_PROVIDER.match(line)
        if m:
            addr = m.group(1)
            name = addr.split("/", 1)[1] if addr.count("/") >= 2 else addr
            cur = component("terraform", name, None, source, no, address=addr, constraints=None)
            out.append(cur)
            continue
        if cur is None:
            continue
        s = line.strip()
        vm = re.match(r'^(version|constraints)\s*=\s*"([^"]*)"', s)
        if vm:
            if vm.group(1) == "version":
                cur["version"] = vm.group(2)
                cur["purl"] = purl("terraform", cur["name"], cur["version"])
            else:
                cur["constraints"] = vm.group(2)
            continue
        if s.startswith("hashes"):
            in_hashes = True
        if in_hashes:
            for h in re.findall(r'"((?:h1|zh):[^"]+)"', s):
                cur.setdefault("tf_hashes", []).append(h)
                if h.startswith("zh:"):
                    cur["hashes"].append({"alg": "SHA-256", "content": h[3:]})
            if "]" in s:
                in_hashes = False
        if s == "}" and not in_hashes:
            cur = None
    return out


# --------------------------------------------------------------------------- discovery
def classify(filename):
    """-> parser key for a file name, or None."""
    low = filename.lower()
    if re.match(r"^requirements.*\.txt$", low) or low.endswith(".requirements.txt"):
        return "requirements"
    if low == "poetry.lock":
        return "poetry"
    if low in ("package-lock.json", "npm-shrinkwrap.json"):
        return "npm"
    if low.endswith(".csproj"):
        return "csproj"
    if low == "pom.xml":
        return "pom"
    if low == ".terraform.lock.hcl":
        return "terraform"
    return None


PARSERS = {"requirements": parse_requirements, "poetry": parse_poetry_lock,
           "npm": parse_package_lock, "csproj": parse_csproj, "pom": parse_pom,
           "terraform": parse_terraform_lock}


def walk_files(root, skip=SKIP_DIRS):
    """Sorted, deterministic walk yielding (abs_path, rel_path_posix)."""
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in skip)
        for f in sorted(files):
            p = os.path.join(d, f)
            yield p, os.path.relpath(p, root).replace(os.sep, "/")


def read_text(path):
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        return fh.read()


def discover(root, kinds=None):
    """Parse every recognised manifest under root. -> (components, errors)."""
    comps, errors = [], []
    for path, rel in walk_files(root):
        kind = classify(os.path.basename(path))
        if not kind or (kinds and kind not in kinds):
            continue
        try:
            comps.extend(PARSERS[kind](read_text(path), rel))
        except (ValueError, ET.ParseError) as exc:
            errors.append("%s: cannot parse (%s)" % (rel, exc.__class__.__name__))
    return comps, errors
