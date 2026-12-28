"""content-pins: a digest that binds an approval, lock or record to its content.

Depends on ground-rules, found by name through `_kitpath`. Submodules: approval, config_cache_key,
descriptor_identity, intent_pin, version_lock, chain_verify.

Each submodule that exports state constants declares how they read: `VERDICT_OF` for a judgement
(approval, descriptor_identity, intent_pin, version_lock, chain_verify). `config_cache_key` exports
`MASK`, which is not a state, and declares `STATES = ()`.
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

_dep = str(_resolve("ground-rules", start=Path(__file__)))
if _dep not in sys.path:
    # Appended, not first: ground-rules has a `tests` package, and a module with its own `tests`
    # (deploy-evidence, llm-audit) must keep finding its own.
    sys.path.append(_dep)

from ground_rules.errors import InputError, Unsatisfied  # noqa: E402

from . import (approval, chain_verify, config_cache_key, descriptor_identity,  # noqa: E402
               intent_pin, version_lock)

__all__ = ["approval", "config_cache_key", "descriptor_identity", "intent_pin", "version_lock",
           "chain_verify"]

# Read by the contract suite's test_exception_bases.
VERDICT_EXCEPTIONS = (Unsatisfied, chain_verify.ChainBroken)
INPUT_EXCEPTIONS = (InputError,)
