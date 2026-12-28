"""data-classes: the client policy. Which classes of data a client has, and what happens to each per destination.

Depends on column-actions, found by name through `_kitpath`. Submodule: policy.
"""
import sys
from pathlib import Path

try:
    from _kitpath import resolve as _resolve
except ImportError:  # imported as a package from outside the lib folder
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("_kitpath", str(Path(__file__).resolve().parent.parent / "_kitpath.py"))
    _mod = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    _resolve = _mod.resolve

_dep = str(_resolve("column-actions", start=Path(__file__)))
if _dep not in sys.path:
    sys.path.insert(0, _dep)

from . import policy  # noqa: E402

__all__ = ["policy"]
