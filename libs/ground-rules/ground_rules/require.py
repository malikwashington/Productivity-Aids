"""Input rules that no single capability owned: empty input, NaN, repeated names, lone strings, clocks.

Each call either returns the value in a checked form or raises an `InputError` subclass naming the
argument (`what`). They are the one place these rules live, so a lib calls them rather than
re-deriving them.
"""
import math
import numbers
from collections.abc import Iterable as _Iterable
from collections.abc import Mapping
from typing import Callable, Iterable, Optional, Tuple, TypeVar

from .errors import DuplicateName, EmptyInput, InputError, LoneString, NonFinite

__all__ = ["require_nonempty", "require_finite", "require_finite_or_none", "require_count",
           "require_sequence_not_str", "require_unique_names", "require_names", "time_fault"]

T = TypeVar("T")


def require_sequence_not_str(value: object, *, what: str) -> Tuple[object, ...]:
    """The items of `value` as a tuple, materialised once.

    str, bytes and bytearray raise LoneString (iterating one yields characters). None, a non-iterable,
    and a Mapping (iterating one silently yields its keys) raise InputError.
    """
    if isinstance(value, (str, bytes, bytearray)):
        raise LoneString("%s must be a sequence of values, not a lone %s" % (what, type(value).__name__))
    if value is None or isinstance(value, Mapping) or not isinstance(value, _Iterable):
        raise InputError("%s must be a sequence of values, not %s" % (what, type(value).__name__))
    return tuple(value)


def require_nonempty(items: Iterable[T], *, what: str) -> Tuple[T, ...]:
    """The items as a tuple; EmptyInput when there are none. Lone strings and mappings are refused too."""
    found = require_sequence_not_str(items, what=what)
    if not found:
        raise EmptyInput("%s is empty; at least one is required" % what)
    return found


def _finite(value: object) -> Optional[float]:
    """float(value) for a finite real number that is not a bool, else None."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError, TypeError):
        return None
    return number if math.isfinite(number) else None


def require_finite(value: object, *, what: str) -> float:
    """float(value) for an int or float. bool, str, None, NaN, +inf and -inf raise NonFinite."""
    number = _finite(value)
    if number is None:
        raise NonFinite("%s must be a finite number, not %r" % (what, value))
    return number


def require_finite_or_none(value: object, *, what: str) -> Optional[float]:
    """None stays None; anything else goes through require_finite."""
    return None if value is None else require_finite(value, what=what)


def require_count(value: object, *, what: str, minimum: int = 0) -> int:
    """An int that is not a bool, at least `minimum`. A floor uses minimum=1, so zero cannot pass."""
    if isinstance(value, bool) or value is None or isinstance(value, (str, bytes)):
        raise NonFinite("%s must be a whole number, not %r" % (what, value))
    if isinstance(value, float) and not math.isfinite(value):
        raise NonFinite("%s must be a whole number, not %r" % (what, value))
    if not isinstance(value, int):
        raise InputError("%s must be a whole number, not %r" % (what, value))
    if value < minimum:
        raise InputError("%s must be at least %d, got %d" % (what, minimum, value))
    return value


def require_unique_names(items: Iterable[T], *, what: str, name_of: Callable[[T], str] = str,
                         fold: Callable[[str], str] = lambda s: s) -> Tuple[T, ...]:
    """The items as a tuple, when no two share a name after `fold`.

    DuplicateName lists every repeated folded name once, in first-seen order. A case-insensitive
    guard passes fold=str.casefold. A name_of or fold that breaks on an item is the caller's bad
    input, so it raises InputError.
    """
    found = require_sequence_not_str(items, what=what)
    seen, names = set(), []
    repeated = set()
    for item in found:
        try:
            name = name_of(item)
            if not isinstance(name, str):
                raise TypeError("name is %s" % type(name).__name__)
            name = fold(name)
        except (TypeError, AttributeError, KeyError, IndexError, ValueError) as exc:
            raise InputError("%s: cannot read the name of %r (%s)" % (what, item, exc))
        if name in seen:
            repeated.add(name)
        else:
            seen.add(name)
            names.append(name)
    if repeated:
        ordered = [name for name in names if name in repeated]
        raise DuplicateName("%s repeats: %s" % (what, ", ".join(ordered)), names=ordered)
    return found


def require_names(value: object, *, what: str, allow_empty: bool = False) -> Tuple[str, ...]:
    """A list of names: a sequence (not a lone string) of non-blank, unique strs, non-empty unless allowed."""
    found = require_sequence_not_str(value, what=what)
    for item in found:
        if not isinstance(item, str) or not item.strip():
            raise InputError("%s must hold non-blank names, not %r" % (what, item))
    require_unique_names(found, what=what)
    if not found and not allow_empty:
        raise EmptyInput("%s is empty; at least one name is required" % what)
    return found


def time_fault(at: Optional[float], *, now: float, tolerance: float = 0.0) -> Optional[str]:
    """None when `at` is a usable timestamp; otherwise "missing", "non-finite" or "future".

    The caller maps any fault to UNREADABLE. A bad `now` or `tolerance` is the caller's own input
    error and raises InputError.
    """
    current = require_finite(now, what="now")
    slack = require_finite(tolerance, what="tolerance")
    if slack < 0:
        raise InputError("tolerance must not be negative, got %r" % tolerance)
    if at is None:
        return "missing"
    stamp = _finite(at)
    if stamp is None:
        return "non-finite"
    if stamp > current + slack:
        return "future"
    return None
