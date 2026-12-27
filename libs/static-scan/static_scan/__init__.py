"""static-scan: rules over source text (Python syntax trees, shell command text, SQL). Text that cannot
be read is a finding, never a skip, and scanning nothing is never clean.

Depends on ground-rules, found by name through `_kitpath`. Submodules: experiment_quarantine,
oracle_independence, monolith_pin, unfalsifiable_test, effect_adjudication, gate_command, merge_lint.

Scanners return a report whose `.verdict` is FAIL for a finding, UNREADABLE for a file that did not
parse or read, and INCONCLUSIVE when nothing was scanned (experiment_quarantine, unfalsifiable_test,
gate_command's tree walk). oracle_independence, monolith_pin and merge_lint map their finding kinds in
`VERDICT_OF`: every kind is FAIL, and they raise EmptyInput on an empty input rather than report clean.
effect_adjudication is a decision: `PERMISSIVE` is `allow`.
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

from . import (effect_adjudication, experiment_quarantine, gate_command, merge_lint,  # noqa: E402
               monolith_pin, oracle_independence, unfalsifiable_test)
from ._parse import Unparseable  # noqa: E402

__all__ = ["experiment_quarantine", "oracle_independence", "monolith_pin", "unfalsifiable_test",
           "effect_adjudication", "gate_command", "merge_lint"]

# Read by the contract suite's test_exception_bases.
VERDICT_EXCEPTIONS = (Unsatisfied, experiment_quarantine.Breached, unfalsifiable_test.Unfalsifiable,
                      monolith_pin.Changed, gate_command.GateMayNotRun, merge_lint.StatementDefects)
INPUT_EXCEPTIONS = (InputError, Unparseable, gate_command.Malformed)
