"""temporaries: things meant to expire (flags, waivers, deferrals, plan items, temp dirs).

Depends on ground-rules, found by name through `_kitpath`. Submodules: temporary_lifecycle,
suppression_hygiene, exception_register, deferral_markers, plan_status, owner_sweep.

A submodule that exports state constants declares how they read: `VERDICT_OF` maps each finding kind
(or retention reason) to a verdict. Every judgement also carries a `.verdict` (or a `verdict()`
function), and nothing judged over an empty population is PASS.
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
    # Appended, not first: ground-rules has a `tests` package, and a consumer with its own must keep it.
    sys.path.append(_dep)

from ground_rules.errors import InputError, Unsatisfied  # noqa: E402

from . import (deferral_markers, exception_register, owner_sweep, plan_status,  # noqa: E402
               suppression_hygiene, temporary_lifecycle)

__all__ = ["temporary_lifecycle", "suppression_hygiene", "exception_register", "deferral_markers",
           "plan_status", "owner_sweep"]

# Read by the contract suite's test_exception_bases.
VERDICT_EXCEPTIONS = (Unsatisfied, deferral_markers.ParseTooThin)
INPUT_EXCEPTIONS = (InputError,)
