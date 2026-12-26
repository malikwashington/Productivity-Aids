"""holder-lock: the one cross-process lock file, broken only when its holder is provably dead.

Submodule: lock (`HolderLock`).
"""
from . import lock

__all__ = ["lock"]
