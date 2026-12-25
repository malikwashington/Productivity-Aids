"""Resolve a module by name through the nearest registry.json above a start folder.

This file is copied verbatim into modules that need it, so it stays
self-contained: standard library only, no import of the registry builder.
"""
import json
import sys
from pathlib import Path
from typing import Optional

_NOTED = set()


def _find_registry(start: Path) -> Optional[Path]:
    here = Path(start).resolve()
    if here.is_file():
        here = here.parent
    for folder in [here] + list(here.parents):
        candidate = folder / "registry.json"
        if candidate.is_file():
            return candidate
    return None


def _lookup(name: str, export: Optional[str], start: Path) -> Path:
    registry = _find_registry(start)
    if registry is None:
        raise LookupError("no registry.json at or above %s" % start)
    try:
        data = json.loads(registry.read_text(encoding="utf-8"))
        modules = data["modules"]
        aliases = data.get("aliases", {})
    except (ValueError, KeyError, OSError, AttributeError) as exc:
        raise LookupError("unreadable registry %s: %s" % (registry, exc))
    if name not in modules and name in aliases:
        if name not in _NOTED:
            _NOTED.add(name)
            print("note: '%s' is a deprecated name for '%s'" % (name, aliases[name]), file=sys.stderr)
        name = aliases[name]
    if name not in modules:
        raise LookupError("unknown module '%s'" % name)
    folder = registry.parent / modules[name]["path"]
    if export is None:
        return folder
    exports = modules[name].get("exports", {})
    if export not in exports:
        raise LookupError("module '%s' has no export '%s'" % (name, export))
    target = folder / exports[export]
    if not target.exists():
        raise LookupError("export '%s' of module '%s' is missing: %s" % (export, name, target))
    return target


def resolve(name: str, export: Optional[str] = None, *, start: Path,
            optional: bool = False, fallback: str = "") -> Optional[Path]:
    """Return the module folder, or the export file when `export` is given.

    Raises LookupError when it cannot; with optional=True it prints one
    note to stderr and returns None instead.
    """
    try:
        return _lookup(name, export, Path(start))
    except LookupError:
        if not optional:
            raise
        print("note: optional module '%s' not found; %s" % (name, fallback), file=sys.stderr)
        return None
