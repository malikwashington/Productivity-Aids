"""evidence: weigh independent sources and judges; one failure outranks agreement.

Depends on ground-rules, found by name through `_kitpath`. Submodules: evidence_rollup, witness_quorum,
refutation, provenance_origin, engine_attestation, prefilter_parity, verdict_tripwire.

Every judgement carries a verdict from ground-rules' four: a Verdict, Settlement, Ruling, Report or
audit result maps its states in the submodule's `VERDICT_OF`, and none maps to PASS on empty input.
Whatever raises is an `InputError` (the input is wrong, exit 2) or an `Unsatisfied` (the world is not as
required, exit 1). provenance_origin ranks authority and is not a verdict.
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

from . import (engine_attestation, evidence_rollup, prefilter_parity,  # noqa: E402
               provenance_origin, refutation, verdict_tripwire, witness_quorum)

__all__ = ["evidence_rollup", "witness_quorum", "refutation", "provenance_origin", "engine_attestation",
           "prefilter_parity", "verdict_tripwire"]

# Read by the contract suite's test_exception_bases.
VERDICT_EXCEPTIONS = (Unsatisfied, witness_quorum.NotSettled, provenance_origin.BelowRequired,
                      prefilter_parity.NotProven, verdict_tripwire.Loosened, verdict_tripwire.TooExpensive)
INPUT_EXCEPTIONS = (InputError, provenance_origin.Conflict)
