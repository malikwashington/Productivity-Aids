"""ground-rules: the rules every kit lib shares.

Submodules: errors (InputError against Unsatisfied), require (input rules), verdict (one verdict
vocabulary), canonical (canonical bytes and digests). `ground_rules.contract`, the property harness
every lib's tests/test_contract.py registers with, is test support and is imported explicitly.
"""
from . import canonical, errors, require, verdict
from .errors import (DuplicateName, EmptyInput, InputError, LoneString, NonFinite, NotCanonical,
                     Unsatisfied)

__all__ = ["errors", "require", "verdict", "canonical"]

# Read by the contract suite's test_exception_bases: a lib's verdict exceptions are Unsatisfied
# subclasses (exit 1) and its input exceptions are InputError subclasses (exit 2).
VERDICT_EXCEPTIONS = (Unsatisfied,)
INPUT_EXCEPTIONS = (InputError, EmptyInput, NonFinite, DuplicateName, LoneString, NotCanonical)
