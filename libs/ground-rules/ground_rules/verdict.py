"""One verdict vocabulary for every judgement, in ascending severity; the worst one wins.

pass          judged over a non-empty population and nothing failed
inconclusive  not enough was judged: empty, below a floor, skipped, not yet settled
unreadable    an input could not be read or trusted: parse failure, clock fault, unknown outcome
fail          judged, and something failed

FAIL outranks UNREADABLE because a proven failure is the more useful report; both block. Only PASS
exits 0. A lib keeps its own domain states and maps each one to a verdict in `VERDICT_OF`; a
decision keeps its actions and names the permissive ones in `PERMISSIVE`.
"""
from collections.abc import Mapping
from collections.abc import Set as _AbstractSet
from typing import AbstractSet, Iterable, Tuple

from .errors import InputError, LoneString
from .require import require_count, require_nonempty, require_sequence_not_str

__all__ = ["PASS", "INCONCLUSIVE", "UNREADABLE", "FAIL", "VERDICTS", "worst", "from_counts", "exit_code",
           "check_vocabulary", "check_permissive"]

PASS = "pass"
INCONCLUSIVE = "inconclusive"
UNREADABLE = "unreadable"
FAIL = "fail"
VERDICTS: Tuple[str, ...] = (PASS, INCONCLUSIVE, UNREADABLE, FAIL)
# This module's states are the verdicts themselves; declared so property P10 checks them like any lib's.
VERDICT_OF = {verdict: verdict for verdict in VERDICTS}


def _known(value: object, what: str) -> str:
    if not isinstance(value, str) or value not in VERDICTS:
        raise InputError("%s: %r is not a verdict (one of %s)" % (what, value, ", ".join(VERDICTS)))
    return value


def worst(verdicts: Iterable[str]) -> str:
    """The most severe verdict. Nothing to judge is INCONCLUSIVE; an unknown string raises InputError."""
    found = [_known(item, "worst") for item in require_sequence_not_str(verdicts, what="verdicts")]
    if not found:
        return INCONCLUSIVE
    return max(found, key=VERDICTS.index)


def from_counts(*, checked: int, failed: int, unreadable: int = 0) -> str:
    """FAIL if anything failed, else UNREADABLE if anything was unreadable, else INCONCLUSIVE if
    nothing was checked, else PASS."""
    checked = require_count(checked, what="checked")
    failed = require_count(failed, what="failed")
    unreadable = require_count(unreadable, what="unreadable")
    if failed:
        return FAIL
    if unreadable:
        return UNREADABLE
    if not checked:
        return INCONCLUSIVE
    return PASS


def exit_code(verdict: str) -> int:
    """0 for PASS, 1 for any other verdict. Exit 2 is reserved for InputError."""
    return 0 if _known(verdict, "exit_code") == PASS else 1


def check_vocabulary(verdict_of: Mapping, *, states: Iterable[str]) -> None:
    """Every state is mapped and every mapped value is a verdict; else InputError."""
    if not isinstance(verdict_of, Mapping):
        raise InputError("VERDICT_OF must be a mapping of state to verdict, not %s" % type(verdict_of).__name__)
    wanted = require_nonempty(states, what="states")
    unmapped = [state for state in wanted if state not in verdict_of]
    if unmapped:
        raise InputError("states with no verdict in VERDICT_OF: %s" % ", ".join(map(str, unmapped)))
    for state, verdict in verdict_of.items():
        _known(verdict, "VERDICT_OF[%r]" % (state,))


def check_permissive(permissive: AbstractSet[str], *, actions: Iterable[str]) -> None:
    """PERMISSIVE is a set, and every action in it is one of the decision's actions; else InputError."""
    if isinstance(permissive, (str, bytes)):
        raise LoneString("PERMISSIVE must be a set of actions, not a lone %s" % type(permissive).__name__)
    if not isinstance(permissive, _AbstractSet):
        raise InputError("PERMISSIVE must be a set of actions, not %s" % type(permissive).__name__)
    known = require_nonempty(actions, what="actions")
    unknown = sorted(str(action) for action in permissive if action not in known)
    if unknown:
        raise InputError("PERMISSIVE names actions the decision does not have: %s" % ", ".join(unknown))
