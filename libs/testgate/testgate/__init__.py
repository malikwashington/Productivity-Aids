"""testgate: judge a test run by what ran, and prove a check can fail.

Depends on ground-rules, found by name through `_kitpath`. Submodules: report_gate (the one judge,
`Gate`, over `Counts`), junit (a parser of JUnit reports into `Counts`), suite_floor, check_executed,
gate_harness, refusal_registry, blind_scanner.

Judgements declare `VERDICT_OF`: report_gate, junit, suite_floor and check_executed map each of their
states. gate_harness reports from its counts (`STATES = ()`), and refusal_registry and blind_scanner
raise `Unsatisfied` instead of returning a state. Zero tests run is never a pass.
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

from . import (blind_scanner, check_executed, gate_harness, junit, refusal_registry,  # noqa: E402
               report_gate, suite_floor)

__all__ = ["report_gate", "junit", "suite_floor", "check_executed", "gate_harness", "refusal_registry",
           "blind_scanner"]

# Read by the contract suite's test_exception_bases.
VERDICT_EXCEPTIONS = (Unsatisfied, blind_scanner.Blind, blind_scanner.Present,
                      refusal_registry.UnconsumedRefusals)
INPUT_EXCEPTIONS = (InputError, junit.Contradictory)
