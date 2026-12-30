"""Build registry.json from the module.json manifests under a root.

Usage: python build_registry.py [--root DIR] [--check | --write]

Exit codes: 0 clean, 1 registry.json is stale (--check), 2 bad input
(duplicate name or alias, alias that is also a module name, export to a missing file
or outside its module folder, dependency on an unknown name).
The format is described in FORMAT.md next to this file.
"""
import argparse
import json
import os
import sys
from pathlib import Path

SKIP_DIRS = {".git", "out", "node_modules", "__pycache__"}
IGNORE_MARKER = ".registry-ignore"
MANIFEST = "module.json"
REGISTRY = "registry.json"


class RegistryError(ValueError):
    pass


def _find_manifests(root):
    found = []
    for dirpath, dirnames, filenames in os.walk(str(root)):
        if IGNORE_MARKER in filenames:
            dirnames[:] = []
            continue
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        if MANIFEST in filenames:
            found.append(Path(dirpath))
    return found


def _name_list(manifest_path, data, field):
    value = data.get(field, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise RegistryError("%s: %s must be a list of names" % (manifest_path, field))
    return sorted(set(value))


def _inside(folder, target):
    """True when the relative path `target` stays inside `folder`."""
    if os.path.isabs(target) or Path(target).anchor:
        return False
    base = folder.resolve()
    try:
        (base / target).resolve().relative_to(base)
    except ValueError:
        return False
    return True


def build(root, overrides=None, quiet=False):
    """Registry dict for root. `overrides` maps a module folder (relative,
    POSIX) to the manifest data to use instead of its file, so a change can be
    validated before anything is written. Deprecation notes go to stderr
    unless quiet."""
    root = Path(root)
    overrides = overrides or {}
    modules = {}
    aliases = {}
    for folder in _find_manifests(root):
        manifest_path = folder / MANIFEST
        try:
            override = overrides.get(folder.relative_to(root).as_posix())
            data = override if override is not None else json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RegistryError("%s: unreadable manifest (%s)" % (manifest_path, exc))
        name = data.get("name") if isinstance(data, dict) else None
        if not isinstance(name, str) or not name:
            raise RegistryError("%s: missing 'name'" % manifest_path)
        rel = folder.relative_to(root).as_posix()
        if name in modules:
            raise RegistryError("duplicate module name %r: %s and %s"
                                % (name, modules[name]["path"], rel))
        exports = data.get("exports", {})
        if not isinstance(exports, dict):
            raise RegistryError("%s: exports must be an object" % manifest_path)
        for key, target in exports.items():
            if isinstance(target, str) and not _inside(folder, target):
                raise RegistryError("%s: export %r escapes the module folder: %r"
                                    % (manifest_path, key, target))
            if not isinstance(target, str) or not (folder / target).is_file():
                raise RegistryError("%s: export %r points at missing file %r"
                                    % (manifest_path, key, target))
        for alias in _name_list(manifest_path, data, "aliases"):
            if alias in aliases:
                raise RegistryError("alias %r is claimed by both %r and %r"
                                    % (alias, aliases[alias], name))
            aliases[alias] = name
        modules[name] = {
            "path": rel,
            "exports": dict(exports),
            "depends_on": _name_list(manifest_path, data, "depends_on"),
            "optional_depends_on": _name_list(manifest_path, data, "optional_depends_on"),
        }
    for alias, target in sorted(aliases.items()):
        if alias in modules:
            raise RegistryError("alias %r (for %r) collides with the module of that name at %s"
                                % (alias, target, modules[alias]["path"]))
    for name, entry in modules.items():
        for field in ("depends_on", "optional_depends_on"):
            resolved = set()
            for dep in entry[field]:
                if dep in aliases:
                    if not quiet:
                        print("note: module '%s' depends on deprecated name '%s'; use '%s'"
                              % (name, dep, aliases[dep]), file=sys.stderr)
                    dep = aliases[dep]
                if dep not in modules:
                    raise RegistryError("module %r (%s) %s unknown module %r"
                                        % (name, entry["path"], field, dep))
                resolved.add(dep)
            entry[field] = sorted(resolved)
    registry = {"version": 1, "modules": modules}
    if aliases:
        registry["aliases"] = aliases
    return registry


def render(registry):
    return json.dumps(registry, indent=2, sort_keys=True) + "\n"


def write(root):
    """Write root/registry.json; return True if the content changed."""
    path = Path(root) / REGISTRY
    text = render(build(root))
    if path.is_file() and path.read_bytes() == text.encode("utf-8"):
        return False
    path.write_bytes(text.encode("utf-8"))
    return True


def _diff(root):
    """Return (added, removed, changed) module names versus the committed file."""
    path = Path(root) / REGISTRY
    fresh = build(root)["modules"]
    try:
        old = json.loads(path.read_text(encoding="utf-8")).get("modules", {})
    except (OSError, ValueError):
        old = {}
    added = sorted(set(fresh) - set(old))
    removed = sorted(set(old) - set(fresh))
    changed = sorted(n for n in set(fresh) & set(old) if fresh[n] != old[n])
    return added, removed, changed


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build registry.json from module.json manifests.")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="exit 1 if registry.json is stale (default)")
    mode.add_argument("--write", action="store_true", help="regenerate registry.json")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    root = Path(args.root)
    if not root.is_dir():
        print("not a directory: %s" % root, file=sys.stderr)
        return 2
    try:
        if args.write:
            print("registry.json updated" if write(root) else "registry.json unchanged")
            return 0
        added, removed, changed = _diff(root)
        current = (root / REGISTRY).is_file() and (root / REGISTRY).read_bytes() == render(build(root)).encode("utf-8")
    except RegistryError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if current:
        print("registry.json is current")
        return 0
    for label, names in (("added", added), ("removed", removed), ("changed", changed)):
        for n in names:
            print("%s: %s" % (label, n))
    if not (added or removed or changed):
        print("registry.json differs in formatting; run with --write")
    return 1


if __name__ == "__main__":
    sys.exit(main())
