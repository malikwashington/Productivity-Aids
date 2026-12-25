"""Size a secret's alphabet against the strictest comparator that will ever see it.

Capability
    Derive the alphabet a generated secret may safely use from the comparators it
    will pass through -- folding case where any of them folds, removing characters
    any matcher treats specially -- and report the resulting entropy so a caller
    can assert a floor.

Design problem
    A secret is generated from a wide alphabet and then compared by something
    narrower.  The narrowing is invisible at generation time and silently reduces
    the real keyspace:

      * a comparator that folds case turns a 62-character alphabet into 36.  The
        secret still *looks* mixed-case, and half of each character's entropy is
        gone.
      * a matcher that treats some characters as wildcards, separators or escapes
        makes any secret containing them behave unpredictably -- sometimes
        matching more than it should, sometimes failing to match at all.
      * a transport that normalises, trims or re-encodes does the same for its own
        character set.

    None of these fail loudly.  The secret works, the comparison succeeds, and
    the strength is whatever the narrowest link allows -- which nobody computed,
    because the generator's alphabet is the number that gets written down.

    So the alphabet must be derived from the comparators rather than chosen, and
    the resulting entropy reported, so a floor can be asserted at generation time
    instead of discovered at review time.

Shape
    Comparator(name, folds_case, special_characters)
    effective_alphabet(alphabet, comparators) -> str
    entropy_bits(alphabet, length) -> float
    plan(alphabet, comparators, *, length, floor_bits) -> Plan

Deliberately not
    Does not generate a secret -- it sizes the space one may be drawn from, and
    keeping generation elsewhere keeps the randomness source explicit.  Does not
    hash, store, or transport anything.  Does not assume a comparator is
    case-sensitive: an unspecified one is the caller's to declare.

Evidence
    Failure class 5 (asserting more than you know) and class 2.  Observed where a
    secret's alphabet was never sized against the comparator that would see it,
    so the documented strength and the real strength differed by half.
"""

from __future__ import annotations

import math
from typing import NamedTuple, Sequence, Tuple

ASCII_LOWER = "abcdefghijklmnopqrstuvwxyz"
ASCII_UPPER = ASCII_LOWER.upper()
DIGITS = "0123456789"
ALPHANUMERIC = ASCII_LOWER + ASCII_UPPER + DIGITS

# Characters that matchers commonly treat as something other than data.
GLOB_SPECIALS = "*?[]!"
REGEX_SPECIALS = r".^$*+?()[]{}|\\"
SHELL_SPECIALS = "$`\"'\\;&|<>(){}[]*? \t\n"
URL_SPECIALS = "?#&=/%+ "


class Comparator(NamedTuple):
    name: str
    folds_case: bool = False
    special_characters: str = ""


class Plan(NamedTuple):
    alphabet: str
    length: int
    bits: float
    floor_bits: float
    narrowed_by: Tuple[str, ...]
    reason: str

    @property
    def ok(self) -> bool:
        return self.bits >= self.floor_bits


def effective_alphabet(alphabet: str, comparators: Sequence[Comparator]) -> str:
    """Reduce an alphabet to what survives every comparator.

    Case is folded if *any* comparator folds, and a character is removed if *any*
    comparator treats it specially: the weakest link decides, because the secret
    passes through all of them.
    """
    if not alphabet:
        raise ValueError("the alphabet must not be empty")

    survivors = alphabet

    if any(comparator.folds_case for comparator in comparators):
        survivors = "".join(sorted(set(survivors.lower())))

    special = set()
    for comparator in comparators:
        special.update(comparator.special_characters)
    if special:
        survivors = "".join(character for character in survivors if character not in special)

    # Order-independent and duplicate-free, so the result is comparable.
    return "".join(sorted(set(survivors)))


def entropy_bits(alphabet: str, length: int) -> float:
    """Bits of entropy for ``length`` draws from ``alphabet``."""
    distinct = len(set(alphabet))
    if distinct < 2:
        raise ValueError(
            "an alphabet of fewer than two distinct characters carries no entropy"
        )
    if length < 1:
        raise ValueError("the length must be at least 1")
    return length * math.log2(distinct)


def plan(
    alphabet: str,
    comparators: Sequence[Comparator],
    *,
    length: int,
    floor_bits: float,
) -> Plan:
    """Size a secret against its comparators and compare to a declared floor."""
    if floor_bits <= 0:
        raise ValueError("the entropy floor must be positive")

    effective = effective_alphabet(alphabet, comparators)
    narrowed = tuple(
        comparator.name
        for comparator in comparators
        if comparator.folds_case or comparator.special_characters
    )
    bits = entropy_bits(effective, length)

    reason = (
        "%d of %d character(s) survive %d comparator(s): %d draws give %.0f bits "
        "against a floor of %.0f"
        % (
            len(effective),
            len(set(alphabet)),
            len(comparators),
            length,
            bits,
            floor_bits,
        )
    )
    if narrowed:
        reason += " (narrowed by %s)" % ", ".join(narrowed)

    return Plan(effective, length, bits, floor_bits, narrowed, reason)


def require_strength(
    alphabet: str,
    comparators: Sequence[Comparator],
    *,
    length: int,
    floor_bits: float,
) -> Plan:
    """Raise unless the effective alphabet and length clear the declared floor."""
    sized = plan(alphabet, comparators, length=length, floor_bits=floor_bits)
    if not sized.ok:
        raise ValueError(
            "effective strength is below the floor: %s. The generator's alphabet is "
            "not the number that matters; the narrowest comparator's is" % sized.reason
        )
    return sized


def minimum_length(
    alphabet: str, comparators: Sequence[Comparator], *, floor_bits: float
) -> int:
    """The shortest length that clears the floor through these comparators."""
    effective = effective_alphabet(alphabet, comparators)
    per_character = math.log2(len(set(effective)))
    if per_character <= 0:
        raise ValueError("the effective alphabet carries no entropy")
    return max(1, math.ceil(floor_bits / per_character))
