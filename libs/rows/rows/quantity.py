"""Capability: the unit travels with the value, and the converter refuses a conversion it was not told
how to make.

Design problem:
    A number whose unit lives in a variable name, a column header, or a comment is a number that will
    eventually be added to one measured differently. The failure is not exotic -- it is arithmetic
    between two correct values:

    - **A rate as a percentage and a rate as a ratio.** `8` and `0.08`. Both are "the discount rate", and
      a system handling both will silently compute with whichever it got. This is the single most common
      instance and it never raises, because 8 is a perfectly good float.
    - **Money in major and minor units.** Dollars and cents, differing by exactly 100, so the result is
      plausible and off by two orders of magnitude.
    - **Durations.** Seconds, milliseconds and minutes in one pipeline, with field names that do not say
      which -- `timeout`, `duration`, `elapsed`.
    - **Scaled counts.** Thousands, millions, per-mille. A figure labelled "revenue" is one of three
      things depending on which report produced it.

    Attaching the unit to the value fixes the detection half: two quantities with different units cannot
    be added, so the error happens at the operation rather than three steps later in a total. The harder
    half is conversion, and the rule that matters is that the converter must **refuse** a pair it has no
    declared factor for, rather than guessing one. A converter with a fallback -- assume the same
    dimension, assume a ratio of one -- reintroduces the whole problem with a layer of ceremony on top.

    And the conversions have to be declared as a table the caller owns, because what counts as a legal
    conversion is domain knowledge. Percent to ratio is division by a hundred everywhere; basis points to
    ratio is ten thousand; "units" to "cases" depends entirely on the product.

Shape:
    Quantity(value, unit)                        -- a frozen dataclass; not a tuple, so it does not unpack
      + - * /                                    -- arithmetic that refuses mismatched units
      == < <= > >=                               -- same unit only; a mixed unit, or any non-Quantity, raises
      .to(unit, conversions)
    IncompatibleUnits                            -- an InputError; carries .left and .right
    NoConversion                                 -- an InputError; carries .frm and .to
    RATIO_CONVERSIONS / TIME_CONVERSIONS         -- ready-made tables for the usual two

Deliberately not:
    - It does not parse a unit from a string, a column name or a header. Guessing a unit from a name is
      exactly the habit this replaces.
    - It does not carry dimensions or do dimensional analysis. A full unit system is a library; this is
      the part that stops two numbers being added, which is where the money is.
    - It does not supply a universal conversion table. Percent-to-ratio is universal; litres-to-cases is
      not, and a built-in table encourages the belief that one exists.
    - It does not round. Rounding policy is the caller's and differs between display and accounting.

Evidence:
    Failure class 1 (a silent wrong result). Drawn from a survey of a valuation engine whose error
    catalogue carried a dedicated code for a rate that "looks like a percentage" -- the system had to
    guess, at the boundary, which of two units a bare number was in, because nothing carried it.
"""
from __future__ import annotations

import types
from dataclasses import dataclass
from typing import Any, Mapping, Tuple, Union

from ground_rules.errors import InputError, NonFinite
from ground_rules.require import require_finite

__all__ = [
    "Quantity",
    "IncompatibleUnits",
    "NoConversion",
    "RATIO_CONVERSIONS",
    "TIME_CONVERSIONS",
]

Number = Union[int, float]
#: {(from_unit, to_unit): factor}. `to` multiplies by the factor.
Conversions = Mapping[Tuple[str, str], Number]

#: Universal: these three mean the same thing scaled differently, everywhere, always.
RATIO_CONVERSIONS: Conversions = types.MappingProxyType({
    ("percent", "ratio"): 0.01,
    ("ratio", "percent"): 100.0,
    ("bps", "ratio"): 0.0001,
    ("ratio", "bps"): 10000.0,
    ("percent", "bps"): 100.0,
    ("bps", "percent"): 0.01,
})

#: Also universal. Deliberately does not include months or years, which are not fixed durations.
TIME_CONVERSIONS: Conversions = types.MappingProxyType({
    ("ms", "s"): 0.001,
    ("s", "ms"): 1000.0,
    ("s", "min"): 1.0 / 60.0,
    ("min", "s"): 60.0,
    ("min", "h"): 1.0 / 60.0,
    ("h", "min"): 60.0,
    ("s", "h"): 1.0 / 3600.0,
    ("h", "s"): 3600.0,
})


class IncompatibleUnits(InputError):
    """Two quantities with different units were combined or compared, or a quantity met a bare value.

    An InputError: the caller fixes it by converting one side first. It is the same class of mistake
    as adding a string to an integer -- the operation is not defined, and no sensible result exists
    to return -- but it is reported as bad input, not as a TypeError (b2 D28).
    """

    def __init__(self, operation: str, left: str, right: str) -> None:
        self.left = left
        self.right = right
        super().__init__(
            f"cannot {operation} a quantity in {left!r} and one in {right!r}; "
            "convert one of them explicitly first"
        )


class NoConversion(InputError):
    """No declared factor between two units.

    Raised rather than assumed. A converter with a fallback -- same dimension, factor of one -- puts the
    original bug back with ceremony on top. An InputError: the caller adds the entry to the table.
    """

    def __init__(self, frm: str, to: str) -> None:
        self.frm = frm
        self.to = to
        super().__init__(
            f"no declared conversion from {frm!r} to {to!r}; add it to the table rather than "
            "letting the converter guess"
        )


def _number(value: Any, what: str) -> Number:
    """A finite int or float, as given (an int stays an int). A bool, a str, NaN and infinity raise."""
    require_finite(value, what=what)
    return value


@dataclass(frozen=True, eq=False)
class Quantity:
    """A number that knows what it measures.

    Comparison and arithmetic refuse a different unit, so the mistake surfaces at the operation instead
    of three steps later inside a total that looks plausible. It is not a tuple: it does not unpack,
    and it is never equal to one (b2 D20). The value is a finite int or float and the unit a
    non-blank str; anything else raises on construction, and so does a result that overflows.
    """

    value: Number
    unit: str

    def __post_init__(self) -> None:
        _number(self.value, "value")
        if not isinstance(self.unit, str) or not self.unit.strip():
            raise InputError("unit must be a non-blank str, not %.40r" % (self.unit,))

    def __str__(self) -> str:
        return f"{self.value:g} {self.unit}"

    def __hash__(self) -> int:
        return hash((self.value, self.unit))

    # ---------------------------------------------------------------- comparison

    def _same(self, operation: str, other: Any) -> None:
        if not isinstance(other, Quantity):
            raise IncompatibleUnits(operation, self.unit, type(other).__name__)
        if other.unit != self.unit:
            raise IncompatibleUnits(operation, self.unit, other.unit)

    def __eq__(self, other: object) -> bool:
        self._same("compare", other)
        return self.value == other.value  # type: ignore[union-attr]

    def __lt__(self, other: Any) -> bool:
        self._same("compare", other)
        return self.value < other.value

    def __le__(self, other: Any) -> bool:
        self._same("compare", other)
        return self.value <= other.value

    def __gt__(self, other: Any) -> bool:
        self._same("compare", other)
        return self.value > other.value

    def __ge__(self, other: Any) -> bool:
        self._same("compare", other)
        return self.value >= other.value

    # ---------------------------------------------------------------- arithmetic

    def _make(self, compute) -> "Quantity":
        try:
            return Quantity(compute(), self.unit)
        except OverflowError:
            raise NonFinite("the result of the arithmetic is too large to represent")

    def __add__(self, other: Any) -> "Quantity":
        self._same("add", other)
        return self._make(lambda: self.value + other.value)

    def __radd__(self, other: Any) -> "Quantity":
        raise IncompatibleUnits("add", type(other).__name__, self.unit)

    def __sub__(self, other: Any) -> "Quantity":
        self._same("subtract", other)
        return self._make(lambda: self.value - other.value)

    def __rsub__(self, other: Any) -> "Quantity":
        raise IncompatibleUnits("subtract", type(other).__name__, self.unit)

    def __mul__(self, other: Any) -> "Quantity":
        """Multiplication by a plain number only.

        Multiplying two quantities produces a new unit -- metres by metres is square metres -- and
        inventing that name is dimensional analysis, which this deliberately does not do.
        """
        if isinstance(other, Quantity):
            raise IncompatibleUnits("multiply", self.unit, other.unit)
        factor = _number(other, "factor")
        return self._make(lambda: self.value * factor)

    __rmul__ = __mul__

    def __truediv__(self, other: Any) -> Union["Quantity", float]:
        """By a plain number, giving a quantity; by the same unit, giving a plain ratio."""
        if isinstance(other, Quantity):
            self._same("divide", other)
            if other.value == 0:
                raise InputError("cannot divide by a quantity of zero")
            try:
                ratio = self.value / other.value
            except OverflowError:
                raise NonFinite("the ratio is too large to represent")
            return _number(ratio, "ratio")
        divisor = _number(other, "divisor")
        if divisor == 0:
            raise InputError("cannot divide a quantity by zero")
        return self._make(lambda: self.value / divisor)

    # ---------------------------------------------------------------- conversion

    def to(self, unit: str, conversions: Conversions) -> "Quantity":
        """This quantity in `unit`, using a declared factor. Raises NoConversion when there is none.

        Converting to the same unit is a no-op and needs no table entry -- that one is not a guess.
        """
        if not isinstance(unit, str) or not unit.strip():
            raise InputError("unit must be a non-blank str, not %.40r" % (unit,))
        if unit == self.unit:
            return self
        if not isinstance(conversions, Mapping):
            raise InputError("conversions must be a mapping of (from, to) to factor, not a %s"
                             % type(conversions).__name__)
        try:
            factor = conversions[(self.unit, unit)]
        except KeyError:
            raise NoConversion(self.unit, unit) from None
        factor = _number(factor, "conversion factor")
        try:
            return Quantity(self.value * factor, unit)
        except OverflowError:
            raise NonFinite("the converted value is too large to represent")
