"""spend: reserve a call's cost before it is made and settle it after, under one lock.

Depends on budgets, holder-lock and pricing, found by name through `_kitpath`. Submodules:
memory (`Bounds`, `Spend`: one task's threads) and ledger (`LedgerSpend`: processes sharing a
JSONL ledger under the holder lock).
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

for _name in ("budgets", "holder-lock", "pricing"):
    _dep = str(_resolve(_name, start=Path(__file__)))
    if _dep not in sys.path:
        sys.path.insert(0, _dep)

from . import ledger, memory  # noqa: E402

__all__ = ["memory", "ledger"]
