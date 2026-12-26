"""The two kinds of exception a lib raises, and why they must stay apart.

A CLI maps ValueError to exit 2 (the caller's input is wrong) and any other failure to exit 1
(the world is not as required). So every input problem is an `InputError`, which is a ValueError,
and every unmet requirement is an `Unsatisfied`, which deliberately is not: a requirement that
failed on a ValueError base would report a FAIL as bad input.
"""
from typing import Iterable, Optional

__all__ = ["InputError", "EmptyInput", "NonFinite", "DuplicateName", "LoneString", "NotCanonical",
           "Unsatisfied"]

# The non-pass verdicts, written out because ground_rules.verdict imports this module.
_UNSATISFIED_VERDICTS = ("inconclusive", "unreadable", "fail")


class InputError(ValueError):
    """The caller's input is wrong. A CLI maps it to exit 2."""


class EmptyInput(InputError):
    """Nothing to judge where at least one item is required."""


class NonFinite(InputError):
    """NaN, +inf or -inf, or a bool or str where a number is required."""


class DuplicateName(InputError):
    """Names that must be unique repeat. `.names` holds every repeated name once, in first-seen order."""

    def __init__(self, message: str, *, names: Iterable[str] = ()) -> None:
        super().__init__(message)
        self.names = tuple(names)


class LoneString(InputError):
    """A str or bytes where a sequence of values is required; iterating it would yield characters."""


class NotCanonical(InputError):
    """A value has no single canonical form, so encoding it would mean making an arbitrary choice."""


class Unsatisfied(Exception):
    """A require_*/assert_* found the world not as required. A CLI maps it to exit 1.

    `verdict` says which non-pass verdict the caller reports; `result` carries whatever the check
    had built, for the caller to show.
    """

    def __init__(self, message: str, *, verdict: str = "fail", result: Optional[object] = None) -> None:
        if verdict not in _UNSATISFIED_VERDICTS:
            raise InputError("Unsatisfied carries one of %s, not %r" % (", ".join(_UNSATISFIED_VERDICTS), verdict))
        super().__init__(message)
        self.verdict = verdict
        self.result = result
