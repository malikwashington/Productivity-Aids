"""Put the folder that holds the `devtools` package on sys.path.

The test modules do `from devtools.testkit import ...`. `devtools` is found
by its registry name (the nearest registry.json above this folder), not by
where it sits. Without a registry, or without a `devtools` entry, nothing is
added and the import behaves as it always has.
"""
import json
import sys
from pathlib import Path


def _devtools_parent():
    here = Path(__file__).resolve().parent
    for folder in [here] + list(here.parents):
        registry = folder / "registry.json"
        if registry.is_file():
            try:
                entry = json.loads(registry.read_text(encoding="utf-8"))["modules"]["devtools"]
                return (folder / entry["path"]).parent
            except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                return None
    return None


try:
    _parent = _devtools_parent()
    if _parent is not None and _parent.is_dir():
        sys.path.insert(0, str(_parent))
except (OSError, RuntimeError):
    pass
