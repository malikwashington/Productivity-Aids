"""Exact arithmetic over decimal strings, and reading printed figures back to them.

A derived figure (a sum, a ratio, a growth rate) that an answer quotes should be
recomputable by anyone from its inputs and come out identical, so nothing here goes
through a float or depends on the ambient `decimal` context:

  - `recompute(item)` evaluates a `sum`, `ratio` or `growth` rule over decimal-string
    inputs. Operands are brought to one common integer scale, the division is integer
    division, and the result is rounded half-even once, on the exact remainder. A ratio
    or growth over a zero or negative denominator is refused (None), not signed.
  - `calc_id(item)` is a content hash of the inputs, so the same calculation gets the
    same id in every run.
  - `merge_fallback` takes a second formula's results only where the main formula's
    gating input is missing, and records which basis was used.
  - `sum_of_parts` builds a total from its parts only when every part is present for
    the same key: never a partial sum.

Reading printed figures:

  - `scale_of(printed, exact)` says whether "2,104", "(56)" or "$1.5" is the exact
    value in units, thousands, millions or billions, by exponent shift and exact
    comparison; None unless provably the same number.
  - `as_percentage("0.12345")` gives "12.3%", half-even.
  - `rounding_consistent(exact, rounded)` and `settle(values)` decide whether figures
    that disagree are one number printed at different precisions ("2,104" million in
    a table, "$2.1 billion" in the text) or a real conflict.

Values are decimal strings throughout ("1234.5", "-0.25"): plain digits with an
optional leading "-" and fractional part, no exponent, no grouping.
"""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Callable

__all__ = ["RULES", "DISPLAY_FIELDS", "SCALES", "recompute", "calc_id", "merge_fallback",
           "sum_of_parts", "parse_printed", "scale_of", "as_percentage",
           "rounding_consistent", "settle"]

# Roles each rule accepts. sum: plus - minus. ratio: (plus - minus) / over.
# growth: (current - prior) / prior, with exactly one of each.
RULES = {
    "sum": ("plus", "minus"),
    "ratio": ("plus", "minus", "over"),
    "growth": ("current", "prior"),
}

# Top-level fields that say how or where an item is shown, not what was computed;
# `calc_id` leaves them out so re-rendering never changes an id.
DISPLAY_FIELDS = ("handle", "kind", "display")

# Exponent shift -> name, tried smallest first.
SCALES = ((0, "units"), (3, "thousands"), (6, "millions"), (9, "billions"))

_DECIMAL = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")
# A guard, not a precision promise: 10**places is computed exactly, and an absurd
# `places` from a malformed item should be refused, not allowed to stall the process.
_MAX_PLACES = 100


def _write_decimal(coefficient: int, places: int) -> str:
    """coefficient * 10**-places as a plain decimal string, never "-0"."""
    digits = str(abs(coefficient)).zfill(places + 1)
    sign = "-" if coefficient < 0 else ""
    if not places:
        return sign + digits
    return sign + digits[:-places] + "." + digits[-places:]


def _scaled(values) -> tuple:
    """([integer coefficient], common number of decimal places) for decimal strings."""
    parts = []
    for value in values:
        whole, _, fraction = value.partition(".")
        parts.append((int(whole + fraction), len(fraction)))
    scale = max((digits for _, digits in parts), default=0)
    return [coefficient * 10 ** (scale - digits) for coefficient, digits in parts], scale


def recompute(item) -> str | None:
    """The result of `item` as a decimal string, or None when the item is malformed or
    the denominator is not positive.

    `item` is {"rule": "sum"|"ratio"|"growth", "inputs": [{"role", "value"}, ...],
    "places": int}. `places` (decimal places of the result) is required for ratio and
    growth; a sum is exact and keeps the finest scale of its inputs, so `places` is
    ignored there. A ratio is a fraction (0.125), not a percentage.
    """
    if not isinstance(item, dict):
        return None
    rule = item.get("rule")
    inputs = item.get("inputs")
    if not isinstance(rule, str) or rule not in RULES or not isinstance(inputs, list) \
            or not inputs:
        return None
    places = item.get("places")
    if rule != "sum" and (type(places) is not int or not 0 <= places <= _MAX_PLACES):
        return None

    roles = RULES[rule]
    terms = []
    for entry in inputs:
        if not isinstance(entry, dict):
            return None
        role, value = entry.get("role"), entry.get("value")
        if role not in roles or not isinstance(value, str) or not _DECIMAL.fullmatch(value):
            return None
        terms.append((role, value))

    coefficients, scale = _scaled(value for _, value in terms)
    totals = dict.fromkeys(roles, 0)
    for (role, _), coefficient in zip(terms, coefficients):
        totals[role] += coefficient

    if rule == "growth":
        if len(terms) != 2 or terms[0][0] == terms[1][0]:
            return None
        denominator = totals["prior"]
        numerator = totals["current"] - denominator
    else:
        numerator = totals["plus"] - totals["minus"]
        if rule == "sum":
            return _write_decimal(numerator, scale)
        denominator = totals["over"]
    if denominator <= 0:
        return None

    # Both totals carry the same scale, so it cancels in the quotient. Rounding on the
    # exact remainder (not on a pre-rounded quotient) avoids double rounding.
    rounded, remainder = divmod(abs(numerator) * 10 ** places, denominator)
    if 2 * remainder > denominator or (2 * remainder == denominator and rounded % 2):
        rounded += 1
    return _write_decimal(-rounded if numerator < 0 else rounded, places)


def calc_id(item: dict, exclude=DISPLAY_FIELDS) -> str:
    """"C-" + 16 hex of sha256 over the item's canonical JSON, minus the top-level
    `exclude` fields. Values must be JSON-serialisable; keep numbers as strings, since
    1.0 and 1 would otherwise hash differently depending on who wrote them."""
    body = {key: value for key, value in item.items() if key not in exclude}
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "C-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def merge_fallback(main: dict, fallback: dict, gate_present, *, basis: str,
                   label: str | None = None) -> dict:
    """Main-route results, with the fallback route filling only the keys where the
    main route has no result and its gating input is missing.

    `main` and `fallback` map a key (say (entity, period)) to a result dict, or to None
    where that route could not compute. `gate_present` holds the keys for which the
    main route's gating input has a value: there a missing main result is a real gap
    (some other input is missing), and swapping formulas would hide it. A fallback
    result is copied with "basis" (and "label", when given) added, so a reader can tell
    which formula produced it. Main keys come first in their order, then keys only the
    fallback answered. Inputs are not mutated.
    """
    gate_present = set(gate_present)
    merged = {}
    for key, result in main.items():
        alternative = fallback.get(key)
        if result is None and alternative is not None and key not in gate_present:
            result = _tagged(alternative, basis, label)
        merged[key] = result
    for key, alternative in fallback.items():
        if key not in merged and alternative is not None and key not in gate_present:
            merged[key] = _tagged(alternative, basis, label)
    return merged


def _tagged(result, basis, label):
    tagged = dict(result, basis=basis)
    if label is not None:
        tagged["label"] = label
    return tagged


def sum_of_parts(part_maps, *, covered=(), same: Callable | None = None) -> list:
    """Totals built from separately reported parts, one per key every part answers.

    `part_maps` is a list with one {key: {"value": decimal string, ...}} per part;
    a key is typically (source, period). A key gets a total only when it is not in
    `covered` (keys the total was reported for directly), every part has a value for
    it, and `same(first_part, other_part)` holds for each other part (e.g. equal period
    start) when given. A missing part means no total, never a partial sum.

    Returns [{"key", "value", "parts": [part records in part order]}] sorted by key,
    so each addend stays traceable. The sum is exact at the finest input scale.
    """
    part_maps = list(part_maps)
    if not part_maps:
        return []
    covered = set(covered)
    totals = []
    for key in sorted(part_maps[0]):
        if key in covered:
            continue
        found = [parts.get(key) for parts in part_maps]
        if any(part is None or not isinstance(part.get("value"), str)
               or not _DECIMAL.fullmatch(part["value"]) for part in found):
            continue
        if same is not None and not all(same(found[0], other) for other in found[1:]):
            continue
        coefficients, scale = _scaled(part["value"] for part in found)
        totals.append({"key": key, "value": _write_decimal(sum(coefficients), scale),
                       "parts": found})
    return totals


_PRINTED = re.compile(r"[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?|\.[0-9]+")
_CURRENCY = "$€£¥₹"


def parse_printed(printed) -> Decimal | None:
    """The number a table cell or sentence prints, or None if it is not plainly one.

    Accepts "1,234.5", "(56)" and "($56)" (accounting negatives), "-12", "−12" (Unicode
    minus), and a leading currency sign. Rejects what `Decimal()` would let through by
    accident: exponents, underscores, "NaN", badly grouped commas."""
    if not isinstance(printed, str):
        return None
    text = printed.strip()
    negative = currency = False
    # Sign, currency and parentheses come in any order ("-$3", "$-3", "$(56)", "($56)"),
    # each at most once.
    while text:
        if text[0] in _CURRENCY and not currency:
            currency, text = True, text[1:].strip()
        elif text[0] in "-−" and not negative:
            negative, text = True, text[1:].strip()
        elif text[0] == "(" and text.endswith(")") and not negative:
            negative, text = True, text[1:-1].strip()
        else:
            break
    if not _PRINTED.fullmatch(text):
        return None
    value = Decimal(text.replace(",", ""))
    return -value if negative else value


def scale_of(printed, exact) -> str | None:
    """"units", "thousands", "millions" or "billions" when `printed` is `exact` at that
    scale, else None.

    Each scale shifts the printed number's exponent and compares exactly, so no
    rounding is involved: "2,104" against "2104000000" is millions, "2.1" against the
    same is None (a rounded figure is not the same number; see `rounding_consistent`).
    A printed zero matches an exact zero as "units"."""
    value = parse_printed(printed)
    try:
        target = Decimal(exact) if isinstance(exact, (str, int, Decimal)) else None
    except InvalidOperation:
        return None
    if value is None or target is None or not target.is_finite():
        return None
    sign, digits, exponent = value.as_tuple()
    for shift, name in SCALES:
        if Decimal((sign, digits, exponent + shift)) == target:
            return name
    return None


def as_percentage(ratio, places: int = 1) -> str | None:
    """A fraction as a percentage string, "0.12345" -> "12.3%", rounded half-even.

    The x100 is an exponent shift and the rounding is computed on exact integers, so
    the result does not depend on the decimal context. None for a non-number."""
    try:
        value = Decimal(ratio) if isinstance(ratio, (str, int, Decimal)) else None
    except InvalidOperation:
        return None
    if value is None or not value.is_finite() or type(places) is not int or places < 0:
        return None
    sign, digits, exponent = value.as_tuple()
    # x100 and x10**places in one shift; the integer part is then the rounded result.
    shifted = Fraction(Decimal((0, digits, exponent + 2 + places)))
    rounded, remainder = divmod(shifted.numerator, shifted.denominator)
    if 2 * remainder > shifted.denominator or (2 * remainder == shifted.denominator
                                                and rounded % 2):
        rounded += 1
    return _write_decimal(-rounded if sign else rounded, places) + "%"


def _last_digit_exponent(value: Decimal) -> int | None:
    """Exponent of the last non-zero digit: 2 for 2100, -1 for 2.10. None for zero.

    Computed from the digit tuple because `Decimal.normalize()` rounds to the context
    precision (28 digits by default) and would misplace it on long values."""
    _, digits, exponent = value.as_tuple()
    if not any(digits):
        return None
    trailing = len(digits) - len("".join(map(str, digits)).rstrip("0"))
    return exponent + trailing


def _decimal(value) -> Decimal | None:
    try:
        number = Decimal(value) if isinstance(value, (str, int, Decimal)) else None
    except InvalidOperation:
        return None
    return number if number is not None and number.is_finite() else None


def rounding_consistent(exact, rounded, exponent: int | None = None) -> bool:
    """True when `rounded` could be `exact` printed at a coarser precision.

    The precision of `rounded` is the exponent of its last non-zero digit unless
    `exponent` is given: "2100000000" is read as rounded to the hundred million.
    Trailing zeros are treated as padding, not as significant, because a value scaled
    to units ("$2.0 billion" -> "2000000000") has lost what was printed; that figure
    is then read as rounded to the billion and accepts anything from 1.5 to 2.5
    billion. Pass `exponent=8` when you know it was printed as "2.0 billion".

    `rounded` must be strictly coarser than `exact` and within half a unit of its last
    digit (a tie is accepted, whichever way it was broken). A figure as precise as
    `exact` must equal it. A rounded zero with no `exponent` matches only an exact
    zero, since it has no digit to read a precision from.
    """
    exact, rounded = _decimal(exact), _decimal(rounded)
    if exact is None or rounded is None:
        return False
    if rounded == exact:
        return True
    if exponent is None:
        exponent = _last_digit_exponent(rounded)
        if exponent is None:
            return False
    finest = _last_digit_exponent(exact)
    if finest is not None and exponent <= finest:
        return False
    return 2 * abs(Fraction(exact) - Fraction(rounded)) <= Fraction(10) ** exponent


def settle(values):
    """The one value a group of figures for the same quantity agrees on, or None.

    `values` holds (value, precise) or (value, precise, exponent) tuples: `precise`
    marks figures printed in full (a table cell), the others may be rounded (prose),
    and `exponent` is passed to `rounding_consistent` for that figure. When all values
    are numerically equal, the first value is returned. Otherwise every precise figure
    must be equal and every other figure must round from it; the first precise value
    is returned as given. Two precise figures that differ, a group with no precise
    figure, or a figure that is not a number is a real conflict: None.
    """
    rows = []
    for row in values:
        value, precise = row[0], bool(row[1])
        number = _decimal(value)
        if number is None:
            return None
        rows.append((value, number, precise, row[2] if len(row) > 2 else None))
    if not rows:
        return None
    if all(number == rows[0][1] for _, number, _, _ in rows):
        return rows[0][0]
    exact = [row for row in rows if row[2]]
    if not exact or any(number != exact[0][1] for _, number, _, _ in exact):
        return None
    anchor = exact[0][1]
    for _, number, precise, exponent in rows:
        if not precise and not rounding_consistent(anchor, number, exponent):
            return None
    return exact[0][0]
