"""rows: row identity, keys, fingerprints, batches and units for data movement.

Depends on ground-rules, found by name through `_kitpath`. Submodules: rowset_fingerprint,
key_fitness, batch_envelope, keyed_random, quantity.

`key_fitness` is the one judgement here: its `Report.verdict` is PASS, FAIL or INCONCLUSIVE, and
`VERDICT_OF` maps each defect kind. The others are values and generators with no verdict; where an
empty input would make an answer look like a pass, they raise instead.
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

from . import (batch_envelope, key_fitness, keyed_random, quantity,  # noqa: E402
               rowset_fingerprint)

__all__ = ["rowset_fingerprint", "key_fitness", "batch_envelope", "keyed_random", "quantity"]

# Read by the contract suite's test_exception_bases.
VERDICT_EXCEPTIONS = (Unsatisfied,)
INPUT_EXCEPTIONS = (InputError, batch_envelope.TooLargeAlone, quantity.IncompatibleUnits, quantity.NoConversion)
