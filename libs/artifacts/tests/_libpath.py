"""Put this lib, and every lib its module.json depends on, on sys.path. Import it first in a test file.

Copied verbatim into each lib's tests/ folder (drift group `libpath`, canonical
ground-rules:tests/_libpath.py). Dependencies are resolved by name through `_kitpath.resolve`.
`_kitpath.py` is the first copy found walking up from this folder, or, at the folder holding
registry.json, the copy in the `registry` module that registry lists. `resolve` is re-exported
for tests that need another module by name.
"""
import importlib.util
import json
import sys
from pathlib import Path


def _load_kitpath(here: Path):
    for folder in [here] + list(here.parents):
        candidate = folder / "_kitpath.py"
        if not candidate.is_file() and (folder / "registry.json").is_file():
            modules = json.loads((folder / "registry.json").read_text(encoding="utf-8")).get("modules", {})
            if "registry" in modules:
                candidate = folder / modules["registry"]["path"] / "_kitpath.py"
        if candidate.is_file():
            spec = importlib.util.spec_from_file_location("_kitpath", str(candidate))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
        if (folder / "registry.json").is_file():
            break
    raise LookupError("no _kitpath.py at or above %s" % here)


def _put_on_path(folder: Path) -> None:
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))


_HERE = Path(__file__).resolve().parent
_LIB = _HERE.parent
resolve = _load_kitpath(_HERE).resolve
for _dep in json.loads((_LIB / "module.json").read_text(encoding="utf-8")).get("depends_on", []):
    _put_on_path(resolve(_dep, start=_LIB))
_put_on_path(_LIB)
