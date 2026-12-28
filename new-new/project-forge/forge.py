#!/usr/bin/env python3
"""forge.py - one-command project generator that composes the new-new toolkit modules.

Answers "how fast can I stand up a governed, CI-green, smoke-tested repo from nothing, offline, with
nothing installed?". A recipe names the toolkit modules a project needs; forge discovers every
module.json, renders the contributed files strictly ({{var}}; an unknown variable writes nothing),
refuses two modules writing one path, writes project.json (the shared handover-pack manifest), the
project's own registry.json (where each module landed, so tools find siblings by name) and
.forge/manifest.json (sha256 of every generated file), and can then prove the result: git init, the
secrets scan, and the recipe's own verify commands (its CI test stage and a live smoke probe).
Later, `verify` shows what was hand-edited or what the toolkit now generates differently, and
`upgrade` re-renders only the files nobody touched.

Usage:
    python forge.py list
    python forge.py plan    --recipe api-python --name orders-api [--var k=v ...]
    python forge.py new     --recipe api-python --name orders-api --out DIR [--var k=v ...]
                            [--apply] [--force] [--run-post]
    python forge.py add     <module> --project DIR [--var k=v ...] [--apply] [--force]
    python forge.py verify  --project DIR [--recipe R]
    python forge.py upgrade --project DIR [--recipe R] [--apply]
    (add / verify / upgrade use the current built-in recipe, or the copy stored in .forge/recipe.json
     for a custom one; --recipe points at an edited custom recipe instead)
    (global) --registry FILE   registry.json listing the modules (default: the nearest one above this script)

Inputs:
    recipes/<name>.json  or a path to your own recipe (see project-forge.example.json):
        name, version, description, stack, targets (CI / vendor tags such as github, azure-devops),
        vars {name: {default | required, description}}, modules [name | {module, files, stacks,
        exclude, render}], files (forge-owned templates), project (handover manifest block),
        post_steps [[argv]], verify [{name, argv}]. argv tokens: {python}, {{var}}.
    each registered module's module.json   the CONVENTIONS.md manifest. Bad ones are reported, never fatal.

Outputs:
    plan / new (preview)  the file tree, the module each file comes from, conflicts and problems
    new --apply           the project, project.json, .forge/manifest.json (+ .forge/recipe.json)
    new --run-post        PASS/FAIL per step: git init, post_steps, secrets scan, verify; elapsed time
    verify                hand-edited / missing / upstream-changed / new-upstream / orphaned files
    upgrade               update | create | skip (hand-edited) per file; --apply writes

Exit codes: 0 clean, 1 a post step or verify failed / drift found, 2 bad input, unknown variable,
            path conflict, or a refused write (nothing is written).
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import importlib.util
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _template as T  # noqa: E402
from _kitpath import resolve  # noqa: E402

FORGE_VERSION = "0.1.0"
FORGE_NAME = "project-forge"
CATEGORIES = {"foundation", "security", "iac", "deploy", "data-quality", "data-sanitation",
              "data-segregation", "data-platform", "app", "ai", "workflow"}
SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".pytest_cache"}
SKIP_SUFFIX = (".pyc", ".pyo")
NAME_OK = re.compile(r"^[a-z][a-z0-9-]{1,62}$")
RECIPE_KEYS = {"$comment", "name", "version", "description", "stack", "targets", "vars", "modules",
               "files", "project", "post_steps", "verify", "summary"}
MANIFEST_DIR = ".forge"
KITPATH = "_kitpath.py"
IMPORTS_KITPATH = re.compile(rb"^\s*(from\s+_kitpath\s+import|import\s+_kitpath)\b", re.M)
GENERATED = ("project.json", "registry.json")


class ForgeError(Exception):
    """Bad input: exit 2, nothing written."""

    def __init__(self, problems):
        self.problems = problems if isinstance(problems, list) else [problems]
        super().__init__("; ".join(self.problems))


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path, what: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ForgeError(f"{what} not found: {path}")
    except ValueError as e:
        raise ForgeError(f"{what} {path}: invalid JSON ({e})")


def dump_json(obj: Any) -> bytes:
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


# ------------------------------------------------------------------------------------ discovery
class Module:
    def __init__(self, path: Path, manifest: Dict[str, Any]):
        self.path = path
        self.manifest = manifest
        self.name = manifest.get("name", path.name)
        self.version = manifest.get("version", "0.0.0")
        self.entry: Dict[str, Any] = {}   # the kit registry's entry: exports, depends_on, ...


def validate_manifest(folder: Path, d: Any) -> List[str]:
    if not isinstance(d, dict):
        return ["top level must be an object"]
    errs = []
    for key, typ in (("name", str), ("version", str), ("category", str), ("purpose", str),
                     ("stacks", list), ("contributes", list)):
        if not isinstance(d.get(key), typ):
            errs.append(f"{key}: required {typ.__name__}")
    if isinstance(d.get("name"), str) and d["name"] != folder.name:
        errs.append(f"name '{d['name']}' does not match folder '{folder.name}'")
    if isinstance(d.get("version"), str) and not re.match(r"^\d+\.\d+\.\d+", d["version"]):
        errs.append(f"version '{d['version']}' is not semver")
    if isinstance(d.get("category"), str) and d["category"] not in CATEGORIES:
        errs.append(f"category '{d['category']}' not one of {sorted(CATEGORIES)}")
    for i, c in enumerate(d.get("contributes") or []):
        errs += [f"contributes[{i}]: {e}" for e in validate_contrib(folder, c)]
    return errs


def validate_contrib(folder: Path, c: Any) -> List[str]:
    if not isinstance(c, dict):
        return ["must be an object"]
    errs = []
    for key in ("from", "to"):
        if not isinstance(c.get(key), str) or not c[key].strip():
            errs.append(f"'{key}' must be a non-empty string")
    if errs:
        return errs
    to = c["to"].replace("\\", "/")
    if to.startswith("/") or re.match(r"^[A-Za-z]:", to) or ".." in to.split("/"):
        errs.append(f"'to' must be a relative path inside the project: {c['to']}")
    if not (folder / c["from"]).exists():
        errs.append(f"'from' not found: {c['from']}")
    if "stacks" in c and not (isinstance(c["stacks"], list) and all(isinstance(s, str) for s in c["stacks"])):
        errs.append("'stacks' must be a list of strings")
    if "render" in c and not isinstance(c["render"], bool):
        errs.append("'render' must be true or false")
    if c.get("merge") not in (None, "append"):
        errs.append("'merge' must be \"append\" when present")
    return errs


def find_registry(start: Path) -> Optional[Path]:
    """The nearest registry.json at or above `start`."""
    for folder in [start] + list(start.parents):
        if (folder / "registry.json").is_file():
            return folder / "registry.json"
    return None


class ModuleSet(Dict[str, Module]):
    """The forge modules by name, plus the whole registry (`registry`: the parsed registry.json) so the
    dependency closure can reach modules that are not forge recipes' modules (libs, secrets-scan, ...)."""
    registry: Dict[str, Any] = {}
    root: Path = HERE


def discover(registry_path: Path) -> Tuple[Dict[str, Module], List[Tuple[str, List[str]]]]:
    """Load the module.json of every registered module marked `"forge": true` and validate it. A
    manifest with forge keys (`contributes`, `stacks`) but no marker is reported, so the marker cannot
    be dropped silently; registered modules with another kind of manifest are not forge's business."""
    modules = ModuleSet()
    bad: List[Tuple[str, List[str]]] = []
    if not registry_path.is_file():
        raise ForgeError(f"registry not found: {registry_path}")
    try:
        data = json.loads(registry_path.read_text(encoding="utf-8"))
        entries = data["modules"]
    except (ValueError, KeyError, OSError) as e:
        raise ForgeError(f"unreadable registry {registry_path}: {e}")
    modules.registry = data
    modules.root = registry_path.parent
    for reg_name in sorted(entries):
        folder = registry_path.parent / entries[reg_name]["path"]
        mj = folder / "module.json"
        if folder.resolve() == HERE or not mj.is_file():
            continue
        try:
            d = json.loads(mj.read_text(encoding="utf-8"))
        except ValueError as e:
            bad.append((folder.name, [f"invalid JSON: {e}"]))
            continue
        marked = isinstance(d, dict) and d.get("forge") is True
        if isinstance(d, dict) and not marked:
            if "contributes" in d or "stacks" in d:
                bad.append((folder.name, ['has forge keys but no forge marker (add "forge": true)']))
            continue
        errs = validate_manifest(folder, d)
        if errs:
            bad.append((folder.name, errs))
            continue
        mod = Module(folder, d)
        mod.entry = entries[reg_name]
        modules[d["name"]] = mod
    return modules, bad


def closure(registry: Dict[str, Any], names: List[str]) -> List[str]:
    """`names` plus their depends_on and optional_depends_on, transitively, sorted. Cycles are fine (a
    name is visited once); an unknown name raises LookupError."""
    mods = registry["modules"]
    seen: set = set()
    todo = list(names)
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        if n not in mods:
            raise LookupError(f"unknown module '{n}'")
        seen.add(n)
        todo += (mods[n].get("depends_on") or []) + (mods[n].get("optional_depends_on") or [])
    return sorted(seen)


def dependency_modules(modules: Dict[str, Module], names: List[str]) -> Dict[str, Module]:
    """The closure members the recipe does not name, as Modules read from the registry (any registered
    module, forge-marked or not). Edges to names the registry does not hold are dropped here: nothing
    can be copied for them, and build_registry.py is what rejects a real dangling edge."""
    registry = getattr(modules, "registry", None)
    if not registry:
        return {}
    known = registry["modules"]
    pruned = {"modules": {n: {"depends_on": [d for d in e.get("depends_on") or [] if d in known],
                              "optional_depends_on": [d for d in e.get("optional_depends_on") or [] if d in known]}
                          for n, e in known.items()}}
    try:
        wanted = closure(pruned, [n for n in names if n in known])
    except LookupError as e:
        raise ForgeError(str(e))
    out: Dict[str, Module] = {}
    for n in wanted:
        if n in names:
            continue
        mod = Module(modules.root / known[n]["path"], {"name": n})
        mod.name = n
        mod.entry = known[n]
        out[n] = mod
    return out


def named_registered(modules: Dict[str, Module], names: List[str], bad=None) -> Dict[str, Module]:
    """Registered modules a recipe names that are not forge-marked (secrets-scan, libs): a recipe can ship
    chosen files of one (`{"module": ..., "files": [...]}`), since the module has no `contributes` of its own."""
    registry = getattr(modules, "registry", None)
    known = (registry or {}).get("modules", {})
    skip = {n for n, _ in (bad or [])}
    out: Dict[str, Module] = {}
    for n in names:
        if n in modules or n in skip or n not in known:
            continue
        folder = modules.root / known[n]["path"]
        manifest: Dict[str, Any] = {"name": n}
        try:
            d = json.loads((folder / "module.json").read_text(encoding="utf-8"))
            manifest["version"] = d["version"] if isinstance(d.get("version"), str) else "0.0.0"
        except (OSError, ValueError, AttributeError):
            pass
        mod = Module(folder, manifest)
        mod.entry = known[n]
        out[n] = mod
    return out


def toolkit_digest(modules: Dict[str, Module]) -> str:
    return sha256("\n".join(f"{n}@{m.version}" for n, m in sorted(modules.items())).encode())[:16]


# -------------------------------------------------------------------------------------- recipes
def recipe_path(ref: str) -> Path:
    p = Path(ref)
    if p.suffix == ".json" or os.sep in ref or "/" in ref:
        return p
    return HERE / "recipes" / f"{ref}.json"


def validate_recipe(r: Any, where: str) -> List[str]:
    if not isinstance(r, dict):
        return [f"{where}: top level must be an object"]
    errs = []
    for k in sorted(set(r) - RECIPE_KEYS):
        errs.append(f"{where}: unknown key '{k}'")
    for key, typ in (("name", str), ("version", str), ("description", str), ("stack", str), ("modules", list)):
        if not isinstance(r.get(key), typ):
            errs.append(f"{where}: '{key}' required ({typ.__name__})")
    for key, typ in (("targets", list), ("vars", dict), ("files", list), ("project", dict),
                     ("post_steps", list), ("verify", list)):
        if key in r and not isinstance(r[key], typ):
            errs.append(f"{where}: '{key}' must be a {typ.__name__}")
    for i, m in enumerate(r.get("modules") or []):
        if isinstance(m, str):
            continue
        if not isinstance(m, dict) or not isinstance(m.get("module"), str):
            errs.append(f"{where}: modules[{i}] must be a name or {{\"module\": name, ...}}")
            continue
        for k in sorted(set(m) - {"module", "files", "stacks", "exclude", "render", "$comment"}):
            errs.append(f"{where}: modules[{i}] unknown key '{k}'")
    for name, spec in (r.get("vars") or {}).items():
        if not isinstance(spec, dict):
            errs.append(f"{where}: vars.{name} must be an object with default or required")
    for i, s in enumerate(r.get("post_steps") or []):
        if not (isinstance(s, list) and s and all(isinstance(a, str) for a in s)):
            errs.append(f"{where}: post_steps[{i}] must be an argv list of strings")
    for i, v in enumerate(r.get("verify") or []):
        if not (isinstance(v, dict) and isinstance(v.get("name"), str) and isinstance(v.get("argv"), list)):
            errs.append(f"{where}: verify[{i}] must be {{\"name\", \"argv\"}}")
    return errs


def load_recipe(ref: str) -> Tuple[Dict[str, Any], Path]:
    p = recipe_path(ref)
    if not p.is_file():
        avail = ", ".join(sorted(x.stem for x in (HERE / "recipes").glob("*.json")))
        raise ForgeError(f"recipe not found: {ref} (built-in: {avail})")
    r = read_json(p, "recipe")
    errs = validate_recipe(r, p.name)
    if errs:
        raise ForgeError(errs)
    return r, p


def list_recipes() -> List[Dict[str, Any]]:
    out = []
    for p in sorted((HERE / "recipes").glob("*.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except ValueError:
            out.append({"name": p.stem, "description": "INVALID JSON"})
    return out


# ------------------------------------------------------------------------------------ variables
def parse_cli_vars(pairs: List[str]) -> Dict[str, str]:
    out = {}
    for p in pairs or []:
        if "=" not in p:
            raise ForgeError(f"--var expects key=value, got '{p}'")
        k, v = p.split("=", 1)
        out[k.strip()] = v
    return out


def build_vars(recipe: Dict[str, Any], name: str, cli: Dict[str, str], modules: Dict[str, Module]) -> Dict[str, Any]:
    if not NAME_OK.match(name or ""):
        raise ForgeError(f"--name '{name}': lowercase letters, digits and '-', starting with a letter")
    v: Dict[str, Any] = {"name": name, "project_name": name, "stack": recipe["stack"],
                         "recipe": recipe["name"], "recipe_version": recipe["version"],
                         "forge_version": FORGE_VERSION}
    problems = []
    declared = recipe.get("vars") or {}
    for k in cli:
        if k not in declared and k not in ("name", "project_name"):
            problems.append(f"--var {k}: not declared by recipe '{recipe['name']}' "
                            f"(declared: {', '.join(sorted(declared)) or 'none'})")
    for k, spec in declared.items():
        if k in cli:
            v[k] = cli[k]
        elif "default" in spec:
            try:
                v[k] = T.render_value(spec["default"], v, where=f"vars.{k}")
            except T.TemplateError as e:
                problems.append(str(e))
        elif spec.get("required"):
            problems.append(f"variable '{k}' is required: pass --var {k}=<value>"
                            + (f" ({spec['description']})" if spec.get("description") else ""))
    v["modules"] = [{"name": n, "version": modules[n].version} for n in module_names(recipe) if n in modules]
    if problems:
        raise ForgeError(problems)
    return v


def module_names(recipe: Dict[str, Any], extra: Optional[List[str]] = None) -> List[str]:
    names = [m if isinstance(m, str) else m["module"] for m in recipe.get("modules", [])]
    for e in extra or []:
        if e not in names:
            names.append(e)
    return names


# ------------------------------------------------------------------------------------ resolving
def selected(c: Dict[str, Any], sel: set) -> bool:
    stacks = c.get("stacks") or ["any"]
    vendor = c.get("vendor")
    return any(s in sel for s in stacks) and (vendor is None or vendor in sel)


def expand(src_root: Path, rel_from: str) -> List[Tuple[Path, str]]:
    """(absolute source, path suffix) for a file, or every file under a folder."""
    src = src_root / rel_from
    if src.is_file():
        return [(src, "")]
    out = []
    for p in sorted(src.rglob("*")):
        if p.is_file() and not (set(p.relative_to(src).parts) & SKIP_DIRS) and not p.name.endswith(SKIP_SUFFIX):
            out.append((p, p.relative_to(src).as_posix()))
    return out


def collect(recipe: Dict[str, Any], modules: Dict[str, Module], extra: Optional[List[str]] = None,
            bad: Optional[List[Tuple[str, List[str]]]] = None, deps: Optional[Dict[str, Module]] = None) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Every file spec the recipe implies: {module, src, from, to, render, merge}."""
    specs: List[Dict[str, Any]] = []
    problems: List[str] = []
    bad_names = {n for n, _ in (bad or [])}
    sel = {"any", recipe["stack"]} | set(recipe.get("targets") or [])
    entries = list(recipe.get("modules") or []) + [e for e in (extra or []) if e not in module_names(recipe)]
    for entry in entries:
        e = {"module": entry} if isinstance(entry, str) else entry
        name = e["module"]
        if name not in modules:
            why = "its module.json is invalid (see `forge.py list`)" if name in bad_names else "not found in the toolkit"
            problems.append(f"module '{name}': {why}")
            continue
        mod = modules[name]
        if "files" in e:
            contribs = e["files"]
            for i, c in enumerate(contribs):
                problems += [f"recipe modules[{name}].files[{i}]: {x}" for x in validate_contrib(mod.path, c)]
        else:
            msel = set(e["stacks"]) | {"any"} if e.get("stacks") else sel
            contribs = [c for c in mod.manifest.get("contributes", []) if selected(c, msel)]
            if not contribs:
                problems.append(f"module '{name}': contributes nothing for stacks {sorted(msel)}; "
                                f"list its files in the recipe")
        excludes = e.get("exclude") or []
        for c in contribs:
            if not isinstance(c, dict) or "from" not in c or "to" not in c:
                continue
            if any(fnmatch.fnmatch(c["to"], x) or fnmatch.fnmatch(c["from"], x) for x in excludes):
                continue
            for src, suffix in expand(mod.path, c["from"]):
                to = c["to"].rstrip("/") + ("/" + suffix if suffix else "")
                specs.append({"module": name, "src": src, "from": (c["from"].rstrip("/") + ("/" + suffix if suffix else "")),
                              "to": to, "render": c.get("render", e.get("render", True)), "merge": c.get("merge")})
    for name, mod in (deps or {}).items():
        if not mod.path.is_dir():
            problems.append(f"module '{name}' (a dependency): folder missing: {mod.path}")
            continue
        for src, suffix in expand(mod.path, "."):
            if suffix.split("/")[0] == "tests":
                continue
            specs.append({"module": name, "src": src, "from": suffix, "to": f"tools/{name}/{suffix}",
                          "render": False, "merge": None})
    for i, c in enumerate(recipe.get("files") or []):
        errs = validate_contrib(HERE, c)
        if errs:
            problems += [f"recipe files[{i}]: {x}" for x in errs]
            continue
        for src, suffix in expand(HERE, c["from"]):
            to = c["to"].rstrip("/") + ("/" + suffix if suffix else "")
            specs.append({"module": FORGE_NAME, "src": src, "from": c["from"] + ("/" + suffix if suffix else ""),
                          "to": to, "render": c.get("render", True), "merge": c.get("merge")})
    return specs, problems


def project_manifest(recipe: Dict[str, Any], v: Dict[str, Any], names: List[str],
                     modules: Dict[str, Module]) -> Dict[str, Any]:
    """project.json: handover-pack's manifest fields plus stack and module versions."""
    block = T.render_value(recipe.get("project") or {}, v, where="recipe.project")
    proj: Dict[str, Any] = {"name": v["name"], "purpose": v.get("purpose", recipe["description"]),
                            "stack": recipe["stack"]}
    proj.update(block)
    proj["modules"] = [{"name": n, "version": modules[n].version} for n in names if n in modules]
    proj["forge"] = {"recipe": recipe["name"], "recipe_version": recipe["version"], "forge_version": FORGE_VERSION}
    return proj


def add_kitpath(files: Dict[str, Dict[str, Any]], names: List[str], modules: Dict[str, Module]) -> List[str]:
    """Copy _kitpath.py next to every generated .py file that imports it, unless one is there already.
    The copy is attributed to the earliest module (recipe order) with an importer in that folder."""
    order = {n: i for i, n in enumerate(names)}
    importers = []
    for dest, f in files.items():
        if dest.endswith(".py") and posixpath.basename(dest) != KITPATH and IMPORTS_KITPATH.search(f["data"]):
            mod = f["sources"][0].split(":", 1)[0]
            importers.append((order.get(mod, len(order)), dest, mod))
    problems = []
    for _, dest, mod in sorted(importers):
        target = posixpath.join(posixpath.dirname(dest), KITPATH)
        if target in files:
            continue
        candidates = ([modules[mod].path / KITPATH] if mod in modules else []) + \
                     [modules[n].path / KITPATH for n in sorted(modules)]
        src = next((c for c in candidates if c.is_file()), None)
        if src is None:
            problems.append(f"{dest} imports _kitpath but no module in the toolkit has a {KITPATH}")
            continue
        files[target] = {"data": src.read_bytes(), "sources": [f"{mod}:{KITPATH}"],
                         "mode": src.stat().st_mode & 0o777}
    return problems


def project_registry(files: Dict[str, Dict[str, Any]], names: List[str], modules: Dict[str, Module],
                     whole: Optional[Dict[str, str]] = None) -> bytes:
    """registry.json for the generated project, in build_registry.py's format: each module's path is the
    folder its code landed in (exported .py files first, then its top-level .py files, then any exported
    file, then any file; the most common folder wins), exports are kept when the exported file landed inside that folder, and
    dependencies are kept only on modules the project has. A module in `whole` was copied entire into
    that folder, so the folder is given, not guessed."""
    whole = whole or {}
    landed: Dict[str, List[Tuple[str, str]]] = {}
    for dest, f in files.items():
        for label in f["sources"]:
            mod, _, src = label.partition(":")
            landed.setdefault(mod, []).append((src, dest))
    present = [n for n in names if n in modules and landed.get(n)]
    out: Dict[str, Any] = {}
    for name in present:
        pairs = landed[name]
        exports = modules[name].entry.get("exports") or {}
        folder = whole.get(name)
        for pick in () if folder else (lambda src: src in exports.values() and src.endswith(".py"),
                     lambda src: "/" not in src and src.endswith(".py"),
                     lambda src: src in exports.values(),
                     lambda src: True):
            dirs = [posixpath.dirname(dest) or "." for src, dest in pairs if pick(src)]
            if dirs:
                folder = sorted(set(dirs), key=lambda d: (-dirs.count(d), d))[0]
                break
        kept = {}
        for key, target in exports.items():
            for src, dest in pairs:
                rel = posixpath.relpath(dest, folder)
                if src == target and rel.split("/")[0] != "..":
                    kept[key] = rel
                    break
        entry = modules[name].entry
        out[name] = {"path": folder, "exports": kept,
                     "depends_on": sorted(d for d in entry.get("depends_on") or [] if d in present),
                     "optional_depends_on": sorted(d for d in entry.get("optional_depends_on") or [] if d in present)}
    return (json.dumps({"version": 1, "modules": out}, indent=2, sort_keys=True) + "\n").encode("utf-8")


def render_all(recipe: Dict[str, Any], v: Dict[str, Any], modules: Dict[str, Module],
               extra: Optional[List[str]] = None, bad=None) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """dest -> {data, sources, mode}. Raises ForgeError listing every render problem and conflict."""
    names = module_names(recipe, extra)
    deps = dependency_modules(modules, names)
    named = named_registered(modules, names, bad)
    specs, problems = collect(recipe, {**modules, **named}, extra, bad, deps)
    allmods = dict(modules)
    allmods.update(deps)
    allmods.update(named)
    v = dict(v, modules=[{"name": n, "version": modules[n].version} for n in names if n in modules])
    files: Dict[str, Dict[str, Any]] = {}
    conflicts: Dict[str, List[str]] = {}
    for s in specs:
        label = f"{s['module']}:{s['from']}"
        try:
            dest = T.render_path(s["to"], v)
        except T.TemplateError as e:
            problems.append(f"{label}: file name: {e}")
            continue
        data = s["src"].read_bytes()
        if s["render"]:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = None
            if text is not None and T.has_tags(text):
                try:
                    data = T.render(text, v).encode("utf-8")
                except T.TemplateError as e:
                    problems += [f"{label}: {p}" for p in e.problems]
                    continue
        mode = s["src"].stat().st_mode & 0o777
        if dest in files:
            if s["merge"] == "append":
                prev = files[dest]["data"]
                sep = b"" if prev.endswith(b"\n") or not prev else b"\n"
                files[dest]["data"] = prev + sep + data
                files[dest]["sources"].append(label)
            else:
                conflicts.setdefault(dest, list(files[dest]["sources"])).append(label)
            continue
        files[dest] = {"data": data, "sources": [label], "mode": mode}
    problems += add_kitpath(files, names, allmods)
    for gen in GENERATED:
        if gen in files:
            conflicts.setdefault(gen, list(files[gen]["sources"])).append(f"{FORGE_NAME}:{gen}")
    if "registry.json" not in files:
        files["registry.json"] = {"data": project_registry(files, names + sorted(deps), allmods,
                                                           {n: f"tools/{n}" for n in deps}),
                                  "sources": [f"{FORGE_NAME}:registry.json"], "mode": 0o644}
    if "project.json" not in files:
        files["project.json"] = {"data": dump_json(project_manifest(recipe, v, names, modules)),
                                 "sources": [f"{FORGE_NAME}:project.json"], "mode": 0o644}
    for dest, srcs in sorted(conflicts.items()):
        problems.append(f"conflict: {dest} is written by {' and '.join(srcs)} "
                        f"(use a recipe 'files'/'exclude' override, or \"merge\": \"append\")")
    if problems:
        raise ForgeError(problems)
    return dict(sorted(files.items())), names


# -------------------------------------------------------------------------------------- writing
def is_empty_dir(p: Path) -> bool:
    return not p.exists() or (p.is_dir() and not any(p.iterdir()))


def write_files(out: Path, files: Dict[str, Dict[str, Any]], only: Optional[List[str]] = None) -> None:
    for dest, f in files.items():
        if only is not None and dest not in only:
            continue
        p = out / dest
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(f["data"])  # bytes: no newline translation, so hashes match on every OS
        if os.name != "nt" and f["mode"] & 0o111:
            os.chmod(p, 0o755)


def write_manifest(out: Path, recipe: Dict[str, Any], recipe_ref: str, v: Dict[str, Any],
                   modules: Dict[str, Module], names: List[str], added: List[str],
                   file_shas: Dict[str, Dict[str, str]]) -> None:
    d = out / MANIFEST_DIR
    d.mkdir(parents=True, exist_ok=True)
    stored_vars = {k: val for k, val in v.items() if k != "modules"}
    m = {"forge_version": FORGE_VERSION,
         "recipe": {"name": recipe["name"], "version": recipe["version"], "ref": recipe_ref},
         "toolkit": {"digest": toolkit_digest(modules),
                     "modules": {n: modules[n].version for n in names if n in modules}},
         "vars": stored_vars, "added_modules": added,
         "files": dict(sorted(file_shas.items()))}
    (d / "manifest.json").write_bytes(dump_json(m))
    (d / "recipe.json").write_bytes(dump_json(recipe))


def load_project(project: Path) -> Dict[str, Any]:
    mp = project / MANIFEST_DIR / "manifest.json"
    if not mp.is_file():
        raise ForgeError(f"{project} was not generated by forge ({MANIFEST_DIR}/manifest.json missing)")
    return read_json(mp, "forge manifest")


def recipe_for_project(project: Path, m: Dict[str, Any], override: Optional[str] = None) -> Tuple[Dict[str, Any], str]:
    """--recipe if given; else the current built-in recipe (that is the point of upgrade); else the stored copy."""
    ref = m["recipe"]["ref"]
    if override:
        r, p = load_recipe(override)
        return r, (f"builtin:{p.stem}" if p.parent.resolve() == (HERE / "recipes").resolve() else f"file:{p.name}")
    if ref.startswith("builtin:"):
        return load_recipe(ref.split(":", 1)[1])[0], ref
    r = read_json(project / MANIFEST_DIR / "recipe.json", "stored recipe")
    errs = validate_recipe(r, "recipe.json")
    if errs:
        raise ForgeError(errs)
    return r, ref


# ---------------------------------------------------------------------------------- post steps
def expand_argv(argv: List[str], v: Dict[str, Any]) -> List[str]:
    out = []
    for a in argv:
        a = a.replace("{python}", sys.executable)
        out.append(T.render(a, v) if T.has_tags(a) else a)
    return out


def run_step(name: str, argv: List[str], cwd: Path, timeout: int = 300) -> bool:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    t0 = time.monotonic()
    try:
        p = subprocess.run(argv, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout)
        ok, out = p.returncode == 0, p.stdout.decode("utf-8", "replace")
        detail = f"exit {p.returncode}"
    except FileNotFoundError:
        ok, out, detail = False, "", f"command not found: {argv[0]}"
    except subprocess.TimeoutExpired:
        ok, out, detail = False, "", f"timed out after {timeout}s"
    ms = int((time.monotonic() - t0) * 1000)
    print(f"  {'PASS' if ok else 'FAIL'}  {name:<34} {ms:>6} ms  {'' if ok else detail}")
    if not ok:
        for line in out.strip().splitlines()[-40:]:
            print(f"        | {line}")
    return ok


def builtin_secrets_scan(out: Path) -> List[str]:
    """Fallback when the project has no git-hooks module: secrets-scan's own scan_text over every file.
    A missing or unloadable secrets-scan is a ForgeError (exit 2), not a pass."""
    try:
        path = resolve("secrets-scan", "secrets_scan", start=HERE)
        spec = importlib.util.spec_from_file_location("toolkit_secrets_scan", str(path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        scan_text = mod.scan_text
    except (LookupError, OSError, SyntaxError, AttributeError, ImportError) as e:
        raise ForgeError(f"secrets-scan unavailable, so the post-run secrets scan cannot run: {e}")
    hits = []
    for p in sorted(out.rglob("*")):
        if p.is_file() and ".git" not in p.relative_to(out).parts:
            rel = p.relative_to(out).as_posix()
            hits += scan_text(p.read_bytes().decode("utf-8", "replace"), rel)
    return hits


def git_init(out: Path) -> bool:
    if (out / ".git").exists():
        print("  SKIP  git init (already a repository)")
        return True
    if run_step("git init", ["git", "init", "-q", "-b", "main"], out):
        return True
    return (run_step("git init (older git)", ["git", "init", "-q"], out)
            and run_step("git branch main", ["git", "symbolic-ref", "HEAD", "refs/heads/main"], out))


def run_post(out: Path, recipe: Dict[str, Any], v: Dict[str, Any]) -> bool:
    t0 = time.monotonic()
    print(f"post: {out}")
    ok = git_init(out)
    for i, step in enumerate(recipe.get("post_steps") or []):
        ok = run_step(f"post_steps[{i}] {Path(step[1] if len(step) > 1 else step[0]).name}",
                      expand_argv(step, v), out) and ok
    ok = run_step("git add (index for the scan)", ["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false",
                                                    "add", "-A"], out) and ok
    runner = out / ".githooks" / "hook_runner.py"
    if runner.is_file():
        ok = run_step("secrets scan (git-hooks --all-files)",
                      [sys.executable, ".githooks/hook_runner.py", "--all-files", "--branch", "main"], out) and ok
    else:
        hits = builtin_secrets_scan(out)
        print(f"  {'PASS' if not hits else 'FAIL'}  secrets scan (built-in)")
        for h in hits:
            print(f"        | {h}")
        ok = ok and not hits
    for check in recipe.get("verify") or []:
        ok = run_step(check["name"], expand_argv(check["argv"], v), out, int(check.get("timeout", 300))) and ok
    print(f"post: {'PASSED' if ok else 'FAILED'} in {time.monotonic() - t0:.1f}s")
    return ok


# ------------------------------------------------------------------------------------- commands
def print_plan(files: Dict[str, Dict[str, Any]], v: Dict[str, Any], recipe: Dict[str, Any]) -> None:
    print(f"recipe: {recipe['name']} {recipe['version']} (stack {recipe['stack']}"
          + (f", targets {', '.join(recipe.get('targets') or [])}" if recipe.get("targets") else "") + ")")
    shown = {k: val for k, val in v.items() if k not in ("modules",) and not isinstance(val, (list, dict))}
    print("vars:   " + ", ".join(f"{k}={val}" for k, val in sorted(shown.items())))
    width = max([len(d) for d in files] + [10])
    for dest, f in files.items():
        print(f"  {dest:<{width}}  <- {' + '.join(f['sources'])}")
    mods = sorted({s.split(':')[0] for f in files.values() for s in f["sources"]})
    print(f"{len(files)} files from {len(mods)} sources ({', '.join(mods)}); conflicts: 0")


def cmd_list(args, modules, bad) -> int:
    print(f"modules ({len(modules)}) in {args.registry}")
    for n, m in sorted(modules.items()):
        d = m.manifest
        print(f"  {n:<26} {m.version:<7} {d['category']:<16} {len(d['contributes']):>3} files  {d['purpose'][:70]}")
    if bad:
        print(f"invalid module.json ({len(bad)}): fix these before a recipe can use them")
        for n, errs in bad:
            for e in errs:
                print(f"  {n}: {e}")
    print(f"recipes ({len(list_recipes())}) in {HERE / 'recipes'}")
    for r in list_recipes():
        print(f"  {r.get('name', '?'):<18} {r.get('stack', '?'):<8} {r.get('description', '')[:90]}")
    return 0


def cmd_plan(args, modules, bad) -> int:
    recipe, _ = load_recipe(args.recipe)
    v = build_vars(recipe, args.name, parse_cli_vars(args.var), modules)
    files, _ = render_all(recipe, v, modules, bad=bad)
    print_plan(files, v, recipe)
    return 0


def cmd_new(args, modules, bad) -> int:
    recipe, rpath = load_recipe(args.recipe)
    ref = f"builtin:{recipe_path(args.recipe).stem}" if rpath.parent.resolve() == (HERE / "recipes").resolve() \
        else f"file:{rpath.name}"
    v = build_vars(recipe, args.name, parse_cli_vars(args.var), modules)
    files, names = render_all(recipe, v, modules, bad=bad)
    out = Path(args.out)
    print_plan(files, v, recipe)
    if not is_empty_dir(out) and not args.force:
        raise ForgeError(f"--out {out} is not empty; pass --force to write into it")
    if not args.apply:
        print(f"preview only: nothing written. Re-run with --apply to write {len(files)} files to {out}")
        return 0
    t0 = time.monotonic()
    write_files(out, files)
    shas = {d: {"sha256": sha256(f["data"]), "source": f["sources"][0]} for d, f in files.items()}
    write_manifest(out, recipe, ref, v, modules, names, [], shas)
    print(f"wrote {len(files)} files + {MANIFEST_DIR}/manifest.json to {out} in {time.monotonic() - t0:.2f}s")
    if args.run_post:
        return 0 if run_post(out, recipe, v) else 1
    print("next: python forge.py new ... --run-post (git init, secrets scan, verify), or run them yourself")
    return 0


def project_state(project: Path, modules, bad, override: Optional[str] = None):
    m = load_project(project)
    recipe, ref = recipe_for_project(project, m, override)
    v = dict(m["vars"])
    files, names = render_all(recipe, v, modules, extra=m.get("added_modules") or [], bad=bad)
    return m, recipe, ref, v, files, names


def file_sha(p: Path) -> Optional[str]:
    return sha256(p.read_bytes()) if p.is_file() else None


def cmd_verify(args, modules, bad) -> int:
    project = Path(args.project)
    m, recipe, _, v, files, _ = project_state(project, modules, bad, args.recipe)
    rows: List[Tuple[str, str, str]] = []
    for dest, info in m["files"].items():
        disk = file_sha(project / dest)
        if disk is None:
            rows.append(("missing", dest, info["source"]))
        elif disk != info["sha256"]:
            rows.append(("hand-edited", dest, info["source"]))
        if dest in files and sha256(files[dest]["data"]) != info["sha256"]:
            rows.append(("upstream-changed", dest, files[dest]["sources"][0]))
        if dest not in files:
            rows.append(("orphaned", dest, "no longer generated by the recipe"))
    for dest, f in files.items():
        if dest not in m["files"]:
            rows.append(("new-upstream", dest, f["sources"][0]))
    print(f"verify: {project} (recipe {m['recipe']['name']} {m['recipe']['version']} -> now {recipe['version']}, "
          f"toolkit {m['toolkit']['digest']} -> now {toolkit_digest(modules)})")
    for kind, dest, src in sorted(rows):
        print(f"  {kind:<17} {dest}  ({src})")
    print(f"verify: {'clean' if not rows else str(len(rows)) + ' finding(s)'}; {len(m['files'])} files tracked")
    return 0 if not rows else 1


def cmd_upgrade(args, modules, bad) -> int:
    project = Path(args.project)
    m, recipe, ref, v, files, names = project_state(project, modules, bad, args.recipe)
    tracked = dict(m["files"])
    to_write: List[str] = []
    report: List[Tuple[str, str]] = []
    for dest, f in files.items():
        new = sha256(f["data"])
        disk = file_sha(project / dest)
        old = tracked.get(dest, {}).get("sha256")
        if old is None:
            if disk is None:
                report.append(("create", dest))
                to_write.append(dest)
            elif disk == new:
                report.append(("adopt", dest))
                tracked[dest] = {"sha256": new, "source": f["sources"][0]}
            else:
                report.append(("skip (exists, not generated)", dest))
        elif disk is None:
            report.append(("create (was missing)", dest))
            to_write.append(dest)
        elif disk == new:
            if old != new:
                report.append(("in step", dest))
                tracked[dest] = {"sha256": new, "source": f["sources"][0]}
        elif disk == old:
            report.append(("update", dest))
            to_write.append(dest)
        else:
            report.append(("skip (hand-edited)" if old == new else "skip (hand-edited; toolkit also changed)", dest))
    for dest in sorted(set(tracked) - set(files)):
        report.append(("orphaned (left in place)", dest))
    for kind, dest in report:
        print(f"  {kind:<40} {dest}")
    print(f"upgrade: {len(to_write)} to write, "
          f"{sum(1 for k, _ in report if k.startswith('skip'))} skipped")
    if not args.apply:
        print("preview only: re-run with --apply")
        return 0
    write_files(project, files, only=to_write)
    for dest in to_write:
        tracked[dest] = {"sha256": sha256(files[dest]["data"]), "source": files[dest]["sources"][0]}
    for dest in set(tracked) - set(files):
        tracked.pop(dest)
    v_full = dict(v)
    write_manifest(project, recipe, ref, v_full, modules, names, m.get("added_modules") or [], tracked)
    print(f"upgrade: applied; manifest updated (toolkit {toolkit_digest(modules)})")
    return 0


def cmd_add(args, modules, bad) -> int:
    project = Path(args.project)
    m = load_project(project)
    recipe, ref = recipe_for_project(project, m, args.recipe)
    if args.module in module_names(recipe, m.get("added_modules")):
        raise ForgeError(f"module '{args.module}' is already part of this project")
    if args.module not in modules:
        raise ForgeError(f"module '{args.module}' not found or invalid in the toolkit")
    v = dict(m["vars"])
    v.update(parse_cli_vars(args.var))
    added = (m.get("added_modules") or []) + [args.module]
    files, names = render_all(recipe, v, modules, extra=added, bad=bad)
    # the module's own files plus any dependency copies it pulls in: everything the project does not track
    new_files = [d for d in files if d not in m["files"] and d not in GENERATED]
    existing = [d for d in new_files if (project / d).exists()]
    if existing and not args.force:
        raise ForgeError([f"{d} already exists in the project (pass --force to overwrite)" for d in existing])
    tracked = dict(m["files"])
    writes = list(new_files)
    for d in new_files:
        print(f"  add     {d}  <- {files[d]['sources'][0]}")
    for gen in GENERATED:
        edited = gen in tracked and file_sha(project / gen) != tracked[gen]["sha256"]
        if not edited:
            writes.append(gen)
        print(f"  {'skip' if edited else 'update'}  {gen}"
              + (f"  (hand-edited: add the module to it yourself)" if edited else ""))
    if not args.apply:
        print(f"preview only: re-run with --apply to add {len(new_files)} files from {args.module}")
        return 0
    write_files(project, files, only=writes)
    for d in writes:
        tracked[d] = {"sha256": sha256(files[d]["data"]), "source": files[d]["sources"][0]}
    write_manifest(project, recipe, ref, v, modules, names, added, tracked)
    print(f"added {args.module} {modules[args.module].version}: {len(new_files)} files")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="forge.py", description=__doc__.splitlines()[0])
    ap.add_argument("--registry", default=None, help="registry.json listing the modules "
                    "(default: the nearest one above this script)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for name in ("plan", "new"):
        p = sub.add_parser(name)
        p.add_argument("--recipe", required=True)
        p.add_argument("--name", required=True)
        p.add_argument("--var", action="append", default=[], metavar="K=V")
        if name == "new":
            p.add_argument("--out", required=True)
            p.add_argument("--apply", action="store_true")
            p.add_argument("--force", action="store_true")
            p.add_argument("--run-post", action="store_true")
    p = sub.add_parser("add")
    p.add_argument("module")
    p.add_argument("--project", required=True)
    p.add_argument("--var", action="append", default=[], metavar="K=V")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--recipe", help="use this recipe instead of the one the project was made from")
    for name in ("verify", "upgrade"):
        p = sub.add_parser(name)
        p.add_argument("--project", required=True)
        p.add_argument("--recipe", help="use this recipe instead of the one the project was made from")
        if name == "upgrade":
            p.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "new" and args.run_post and not args.apply:
        print("forge: --run-post needs --apply", file=sys.stderr)
        return 2
    try:
        registry = Path(args.registry) if args.registry else find_registry(HERE)
        if registry is None:
            raise ForgeError(f"no registry.json at or above {HERE}; pass --registry")
        args.registry = str(registry)
        modules, bad = discover(registry)
        return {"list": cmd_list, "plan": cmd_plan, "new": cmd_new, "add": cmd_add,
                "verify": cmd_verify, "upgrade": cmd_upgrade}[args.cmd](args, modules, bad)
    except ForgeError as e:
        for p in e.problems:
            print(f"forge: {p}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
