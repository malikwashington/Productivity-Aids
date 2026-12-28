"""budgets: limits on time and quantity, where an outer bound must exceed its children.

Depends on ground-rules, found by name through `_kitpath`. Submodules: sub_deadline, nested_budget,
deadline_read, headroom, threshold_margin, capacity_preflight, run_budget, usage_meter.

Each submodule that exports state constants declares how they read: `VERDICT_OF` for a judgement
(headroom, nested_budget, threshold_margin) and `PERMISSIVE` for a decision (run_budget).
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
    sys.path.insert(0, _dep)

from ground_rules.errors import InputError, Unsatisfied  # noqa: E402

from . import (capacity_preflight, deadline_read, headroom, nested_budget, run_budget,  # noqa: E402
               sub_deadline, threshold_margin, usage_meter)

__all__ = ["sub_deadline", "nested_budget", "deadline_read", "headroom", "threshold_margin",
           "capacity_preflight", "run_budget", "usage_meter"]

# Read by the contract suite's test_exception_bases.
VERDICT_EXCEPTIONS = (Unsatisfied, deadline_read.ReadDeadlineExceeded, capacity_preflight.OverCapacity,
                      nested_budget.NotNested, run_budget.UnreadableLedger)
INPUT_EXCEPTIONS = (InputError,)
